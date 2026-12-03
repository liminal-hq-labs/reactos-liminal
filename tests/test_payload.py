# Tests for the payload manifest: what `rl image` records on a synthetic disk, how the reader checks it and how it splits into cabinet files.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import copy
import json

import pytest

from reactos_liminal import image, patchers, payload, trim
from reactos_liminal import recipe as recipe_module
from reactos_liminal.image import ImageError, build_image
from reactos_liminal.install import golden_path
from reactos_liminal.mtools import FatImage
from reactos_liminal.patchers import PatchedFile
from reactos_liminal.payload import PayloadError, check_changes, load, parse, to_cabinet_payload

SHORTCUT = {
	"name": "Quill",
	"target": "C:\\Quill\\Q.EXE",
	"arguments": "",
	"working_dir": "",
	"description": "",
	"icon": "",
	"icon_index": 0,
	"show": 1,
}


@pytest.fixture
def golden(fake_iso_recipe, fat, tmp_path):
	"""A small FAT disk standing in for the golden disk, placed where `rl image` looks for it."""
	recipe, _, _ = fake_iso_recipe
	work = tmp_path / "work"
	path = golden_path(recipe, work)
	path.parent.mkdir(parents=True)
	fat.image.replace(path)
	disk = FatImage(path)
	for folder in (
		"ReactOS",
		"ReactOS/system32",
		"Documents and Settings",
		"Documents and Settings/Administrator",
		"Documents and Settings/Administrator/Desktop",
	):
		disk.make_directory(folder)
	for name, content in (("ReactOS/system32/user32.dll", b"stock"), ("ReactOS/system32/sol.exe", b"cards"), ("ReactOS/keep.txt", b"keep")):
		source = tmp_path / "f"
		source.write_bytes(content)
		disk.copy_in(source, name)
	for name in ("Applications Manager", "Command Prompt"):
		source = tmp_path / "f"
		source.write_bytes(b"lnk")
		disk.copy_in(source, f"Documents and Settings/Administrator/Desktop/{name}.lnk")
	return recipe, work, path


@pytest.fixture
def dressed(golden, tmp_path, monkeypatch):
	"""The golden recipe with a patcher, a trim, an added file, a shortcut and a removed shortcut."""
	recipe, work, _ = golden
	patched_file = tmp_path / "patched.bin"
	patched_file.write_bytes(b"patched")
	monkeypatch.setattr(recipe_module, "PATCHERS", ("test.patch",))
	monkeypatch.setattr(patchers, "PATCHERS", {"test.patch": lambda *args: [PatchedFile("ReactOS/system32/user32.dll", patched_file)]})
	monkeypatch.setattr(image, "run_patchers", lambda names, *args: patchers.PATCHERS[names[0]](*args))
	profiles = tmp_path / "profiles"
	profiles.mkdir()
	(profiles / "tiny.txt").write_text("f ReactOS/system32/sol.exe\n")
	monkeypatch.setattr(trim, "PROFILES_DIR", profiles)
	recipe.data["trim"]["profile"] = "tiny"
	recipe.data["patchers"]["list"] = ["test.patch"]
	recipe.data["settings"]["remove_desktop_shortcuts"] = ["Applications Manager"]
	(recipe.chain[0].parent / "payload.txt").write_bytes(b"payload")
	recipe.data["files"] = [{"source": "payload.txt", "destination": "Quill/PAYLOAD.TXT"}]
	recipe.data["shortcuts"] = [SHORTCUT]
	return recipe, work


def built(recipe, work, name="one"):
	out = build_image(recipe, work, out=work / "images" / f"{name}.img", with_settings=False)
	return out, out.with_name(out.name + payload.SUFFIX)


def test_the_manifest_describes_what_the_build_wrote_and_removed(dressed):
	recipe, work = dressed
	out, sidecar = built(recipe, work)
	manifest = load(sidecar)
	disk = FatImage(out)
	by_path = {entry.path: entry for entry in manifest.files}
	user32 = by_path["ReactOS/system32/user32.dll"]
	assert user32.kind == "patched" and user32.source == {"kind": "patcher", "name": "test.patch"}
	assert user32.sha256 == payload.sha256_bytes(b"patched") and user32.size == 7 and user32.stock_sha256 == payload.sha256_bytes(b"stock")
	added = by_path["Quill/PAYLOAD.TXT"]
	assert added.kind == "added" and added.stock_sha256 is None and added.source["name"] == "files[Quill/PAYLOAD.TXT]"
	assert by_path["Documents and Settings/Administrator/Desktop/Quill.lnk"].kind == "shortcut"
	for name in ("NOTICE.txt", "CHANGES.txt", "LICENSES/GPL-2.0.txt"):
		assert by_path[name].kind == "generated"
	for entry in manifest.files:
		assert entry.sha256 == payload.sha256_bytes(disk.read(entry.path))
	assert [(item.path, item.kind, item.by) for item in manifest.removals] == [
		("Documents and Settings/Administrator/Desktop/Applications Manager.lnk", "file", "shortcut-removal"),
		("ReactOS/system32/sol.exe", "file", "trim"),
	]
	assert manifest.registry == {"applied": False, "files": [], "values": []}
	assert manifest.recipe["name"] == "test" and len(manifest.lock_sha256) == 64
	assert [entry.path for entry in manifest.files] == sorted((entry.path for entry in manifest.files), key=str.casefold)


def test_the_entries_hold_the_final_bytes_when_a_later_write_replaces_a_patched_file(dressed):
	recipe, work = dressed
	(recipe.chain[0].parent / "later.bin").write_bytes(b"later")
	recipe.data["files"].append({"source": "later.bin", "destination": "ReactOS/system32/user32.dll"})
	out, sidecar = built(recipe, work)
	entry = load(sidecar).entry("ReactOS/system32/user32.dll")
	assert FatImage(out).read("ReactOS/system32/user32.dll") == b"later"
	assert entry.sha256 == payload.sha256_bytes(b"later") and entry.kind == "patched"
	assert entry.stock_sha256 == payload.sha256_bytes(b"stock")
	assert entry.source["name"] == "files[ReactOS/system32/user32.dll]"
	assert entry.superseded[0]["sha256"] == payload.sha256_bytes(b"patched") and entry.superseded[0]["source"]["name"] == "test.patch"


def test_a_removed_file_that_the_build_wrote_again_is_not_a_removal(dressed):
	recipe, work = dressed
	(recipe.chain[0].parent / "again.bin").write_bytes(b"again")
	recipe.data["files"].append({"source": "again.bin", "destination": "ReactOS/system32/sol.exe"})
	_, sidecar = built(recipe, work)
	manifest = load(sidecar)
	assert [item.path for item in manifest.removals if item.by == "trim"] == []
	assert manifest.entry("ReactOS/system32/sol.exe").kind == "patched"


def test_repeat_builds_give_the_same_bytes(dressed):
	recipe, work = dressed
	_, first = built(recipe, work, "one")
	_, second = built(recipe, work, "two")
	assert first.read_bytes() == second.read_bytes()
	assert first.read_bytes().endswith(b"}\n") and json.loads(first.read_bytes())["schema"] == 1


def test_a_build_without_settings_still_writes_the_manifest_and_changes_agrees(dressed):
	recipe, work = dressed
	out, sidecar = built(recipe, work)
	assert check_changes(load(sidecar), FatImage(out).read("CHANGES.txt")) == []


def test_promotion_carries_the_manifest_and_drops_a_stale_one(dressed, monkeypatch):
	recipe, work = dressed
	out = work / "elsewhere" / "built.img"
	build_image(recipe, work, out=out, with_settings=False)
	sidecar = out.with_name("built.img" + payload.SUFFIX)
	assert sidecar.is_file() and [path.name for path in out.parent.iterdir() if path.name.startswith(".built.img.rl-stage")] == []
	real = image._write_payload_manifest
	monkeypatch.setattr(image, "_write_payload_manifest", lambda *args: None)
	build_image(recipe, work, out=out, with_settings=False)
	assert not sidecar.exists()  # the old manifest described the old image
	monkeypatch.setattr(image, "_write_payload_manifest", real)


def test_changes_txt_and_the_manifest_must_agree(dressed):
	recipe, work = dressed
	out, sidecar = built(recipe, work)
	changes = FatImage(out).read("CHANGES.txt")
	document = json.loads(sidecar.read_text())
	assert check_changes(parse(document), changes) == []
	missing = copy.deepcopy(document)
	missing["files"] = [entry for entry in missing["files"] if entry["path"] != "Quill/PAYLOAD.TXT"]
	assert any("Quill/PAYLOAD.TXT" in problem for problem in check_changes(parse(missing), changes))
	extra = copy.deepcopy(document)
	extra["files"].append({**extra["files"][0], "path": "ReactOS/extra.bin", "kind": "added", "stock_sha256": None})
	del extra["files"][-1]["stock_sha256"]
	assert any("ReactOS/extra.bin" in problem for problem in check_changes(parse(extra), changes))
	wrong = copy.deepcopy(document)
	for entry in wrong["files"]:
		if entry["path"] == "ReactOS/system32/user32.dll":
			entry["sha256"] = "0" * 64
	assert any("user32.dll" in problem for problem in check_changes(parse(wrong), changes))
	unremoved = copy.deepcopy(document)
	unremoved["removals"] = [item for item in unremoved["removals"] if item["by"] != "trim"]
	assert any("sol.exe" in problem for problem in check_changes(parse(unremoved), changes))
	applied = copy.deepcopy(document)
	applied["registry"]["applied"] = True
	assert any("settings" in problem for problem in check_changes(parse(applied), changes))


def test_a_build_fails_when_changes_txt_would_disagree(dressed, monkeypatch):
	recipe, work = dressed
	monkeypatch.setattr(image, "check_changes", lambda *args: ["CHANGES.txt lists a thing the manifest lacks"])
	with pytest.raises(ImageError, match="disagrees with the payload manifest"):
		built(recipe, work)


def test_the_registry_record_lists_the_files_in_order_and_the_values_read_back(golden):
	recipe, _, _ = golden
	record = image._registry_record(recipe, None, True)
	assert record["applied"] is True
	assert [item["name"] for item in record["files"]][:2] == ["display", "appearance"]
	assert record["files"][0]["cd_name"] == "01_DISPL.REG" and len(record["files"][0]["sha256"]) == 64
	assert any(item["name"] == "PagingFiles" and item["source"] == "pagefile" for item in record["values"])
	assert all(set(item) == {"key", "name", "type", "data", "source"} for item in record["values"])
	assert image._registry_record(recipe, None, False) == {"applied": False, "files": [], "values": []}


def test_the_manifest_with_settings_records_the_registry(dressed, monkeypatch):
	recipe, work = dressed
	settings = image.settings_module
	monkeypatch.setattr(settings, "make_settings_iso", lambda tree, iso: None)
	monkeypatch.setattr(settings, "build_vm_spec", lambda *args: None)
	monkeypatch.setattr(settings, "apply_in_guest", lambda *args: None)
	monkeypatch.setattr(settings, "verify_settings", lambda *args: 7)
	monkeypatch.setattr(image, "PrivateVm", lambda directory: None)
	monkeypatch.setattr(image, "_gate_audit", lambda *args: 0)
	out = build_image(recipe, work, out=work / "images" / "applied.img", with_settings=True)
	sidecar = out.with_name(out.name + payload.SUFFIX)
	manifest = load(sidecar)
	assert manifest.registry["applied"] is True and manifest.registry["files"][0]["name"] == "display"
	assert manifest.registry["values"]
	assert check_changes(manifest, FatImage(out).read("CHANGES.txt")) == []
	assert manifest.entry("CHANGES.txt").sha256 == payload.sha256_bytes(FatImage(out).read("CHANGES.txt"))


@pytest.fixture
def document(dressed):
	recipe, work = dressed
	_, sidecar = built(recipe, work)
	return json.loads(sidecar.read_text())


def test_parse_accepts_what_the_writer_wrote(document):
	assert parse(document).schema == 1
	assert payload.canonical(document) == payload.canonical(json.loads(payload.canonical(document)))


@pytest.mark.parametrize(
	("change", "message"),
	[
		(lambda doc: doc.update(schema=2), "version 2 is not supported"),
		(lambda doc: doc.pop("schema"), "schema"),
		(lambda doc: doc.update(files={}), "files: expected a list"),
		(lambda doc: doc["files"][0].update(sha256="xyz"), "files[0].sha256"),
		(lambda doc: doc["files"][0].update(kind="mystery"), "'kind' must be one of"),
		(lambda doc: doc["files"][0].update(size=-1), "'size'"),
		(lambda doc: doc["files"][0].update(path="/abs"), "forward slashes"),
		(lambda doc: doc["files"][0].update(path="a\\b"), "forward slashes"),
		(lambda doc: doc["files"].append(dict(doc["files"][0], path=doc["files"][0]["path"].upper())), "listed twice"),
		(lambda doc: doc["files"][0].pop("source"), "source"),
		(lambda doc: doc["removals"].append({"path": "x", "kind": "file", "by": "magic"}), "'by' must be one of"),
		(lambda doc: doc["registry"].update(applied="yes"), "registry.applied"),
		(lambda doc: doc["lock"].update(sha256="short"), "lock.sha256"),
		(lambda doc: doc.pop("registry"), "registry"),
	],
)
def test_parse_refuses_a_bad_manifest(document, change, message):
	change(document)
	with pytest.raises(PayloadError, match=message.replace("[", r"\[").replace("]", r"\]")):
		parse(document)


def test_a_stock_hash_belongs_to_a_patched_file_only(document):
	patched = next(entry for entry in document["files"] if entry["kind"] == "patched")
	patched.pop("stock_sha256")
	with pytest.raises(PayloadError, match="stock_sha256"):
		parse(document)
	added = next(entry for entry in document["files"] if entry["kind"] == "added")
	added["stock_sha256"] = "0" * 64
	patched["stock_sha256"] = "0" * 64
	with pytest.raises(PayloadError, match="only a patched file"):
		parse(document)


def test_load_names_an_unreadable_file(tmp_path):
	with pytest.raises(PayloadError, match="cannot read"):
		load(tmp_path / "missing.payload.json")
	broken = tmp_path / "broken.payload.json"
	broken.write_text("{")
	with pytest.raises(PayloadError, match="cannot read"):
		load(broken)


def entry(path, data, kind="added", **extra):
	document = {
		"path": path,
		"sha256": payload.sha256_bytes(data),
		"size": len(data),
		"kind": kind,
		"source": {"kind": "recipe", "name": "x"},
	}
	if kind == "patched":
		document["stock_sha256"] = "1" * 64
	return {**document, **extra}


def manifest_of(files):
	return parse(
		{
			"schema": 1,
			"recipe": {"name": "r", "sha256": "2" * 64},
			"lock": {"sha256": "3" * 64},
			"files": files,
			"removals": [],
			"registry": {"applied": False, "files": [], "values": []},
		}
	)


def test_the_cabinet_split_puts_each_kind_in_its_folder_and_says_what_it_leaves_out():
	contents = {
		"ReactOS/system32/user32.dll": b"patched",
		"ReactOS/media/Ding.wav": b"ding",
		"ReactOS/Web/Wallpaper/Dusk.bmp": b"bmp",
		"Sounds/tune.wav": b"tune",
		"ReactOS/readme.txt": b"readme",
		"Documents and Settings/Administrator/Desktop/Quill.lnk": b"lnk",
		"NOTICE.txt": b"notice",
	}
	kinds = {
		"ReactOS/system32/user32.dll": "patched",
		"Documents and Settings/Administrator/Desktop/Quill.lnk": "shortcut",
		"NOTICE.txt": "generated",
	}
	manifest = manifest_of([entry(path, data, kinds.get(path, "added")) for path, data in contents.items()])
	split = to_cabinet_payload(manifest, lambda path: contents[path])
	placed = {(item.directory, item.name) for item in split.files}
	assert placed == {
		("system32", "user32.dll"),
		("media", "Ding.wav"),
		("Web\\Wallpaper", "Dusk.bmp"),
		("\\Sounds", "tune.wav"),
		("\\", "readme.txt"),
	}
	assert [(item.path, "root" in item.reason) for item in split.refused] == [("NOTICE.txt", True)]
	assert [item.path for item in split.skipped] == ["Documents and Settings/Administrator/Desktop/Quill.lnk"]


def test_the_cabinet_split_refuses_what_the_cabinet_cannot_carry():
	contents = {
		"ReactOS/a/same.txt": b"one",
		"ReactOS/b/same.txt": b"two",
		"ReactOS/c/ok.txt": b"fine",
		"ReactOS/d/bad.txt": b"changed on the way",
		"ReactOS/e/.hidden": b"dot",
		"ReactOS/f/lost.txt": b"gone",
	}
	manifest = manifest_of(
		[
			*[entry(path, data) for path, data in contents.items() if path != "ReactOS/d/bad.txt"],
			entry("ReactOS/d/bad.txt", b"as built"),
		]
	)

	def read(path):
		if path == "ReactOS/f/lost.txt":
			raise KeyError(path)
		return contents[path]

	split = to_cabinet_payload(manifest, read)
	reasons = {item.path: item.reason for item in split.refused}
	assert "flat" in reasons["ReactOS/b/same.txt"]
	assert "do not match" in reasons["ReactOS/d/bad.txt"]
	assert "plain file name" in reasons["ReactOS/e/.hidden"]
	assert "cannot be read" in reasons["ReactOS/f/lost.txt"]
	assert "ReactOS/a/same.txt" not in reasons and "ReactOS/c/ok.txt" not in reasons
	assert {(item.directory, item.name) for item in split.files} == {("a", "same.txt"), ("c", "ok.txt")}


def test_the_cabinet_split_spells_a_folder_one_way_and_reads_the_real_image(dressed):
	recipe, work = dressed
	out, sidecar = built(recipe, work)
	disk = FatImage(out)
	split = to_cabinet_payload(load(sidecar), disk.read)
	placed = {(item.directory, item.name): item.data for item in split.files}
	assert placed[("system32", "user32.dll")] == b"patched" and placed[("\\Quill", "PAYLOAD.TXT")] == b"payload"
	assert ("\\LICENSES", "GPL-2.0.txt") in placed  # a folder outside ReactOS is spelled from the drive root
	assert {item.path for item in split.refused} == {"NOTICE.txt", "CHANGES.txt"}
	assert [item.path for item in split.skipped] == ["Documents and Settings/Administrator/Desktop/Quill.lnk"]


def test_files_for_folders_outside_the_install_folder_can_be_kept_apart(dressed):
	recipe, work = dressed
	out, sidecar = built(recipe, work)
	split = to_cabinet_payload(load(sidecar), FatImage(out).read, absolute_folders=False)
	assert {(item.directory, item.name) for item in split.outside} >= {("\\LICENSES", "GPL-2.0.txt"), ("\\Quill", "PAYLOAD.TXT")}
	assert all(item.directory == "\\" or not item.directory.startswith("\\") for item in split.files)
	assert ("system32", "user32.dll") in {(item.directory, item.name) for item in split.files}


def test_paths_resolve_against_the_disks_own_spelling(fat, tmp_path):
	"""Hidden and system files, short and long names, names with spaces and folders in mixed case all resolve, and the disk's case is kept."""
	disk = FatImage(fat.image)
	source = tmp_path / "f"
	source.write_bytes(b"x")
	for folder in (
		"ReactOS",
		"ReactOS/System32",
		"Documents and Settings",
		"Documents and Settings/Administrator",
		"Sounds",
		"ReactOS/Web",
	):
		disk.make_directory(folder)
	for name in (
		"FREELDR.INI",
		"ReactOS/System32/CARDS.DLL",
		"ReactOS/agexplorer.exe",
		"ReactOS/AGNTOSKR.EXE",
		"ReactOS/Web/Afterglow Dusk (dark, smooth).bmp",
		"Sounds/Chime Long Name.wav",
		"Documents and Settings/Administrator/Quill Notes.lnk",
		"Documents and Settings/Administrator/A.SCR",
	):
		disk.copy_in(source, name)
	disk.set_attributes("FREELDR.INI", "+h +s +r")
	assert "FREELDR.INI" not in disk.list_files()  # the plain listing hides it, which is why the manifest does not use it
	listings: dict[str, list[str]] = {}
	for asked, spelled in (
		("freeldr.ini", "FREELDR.INI"),
		("reactos/system32/cards.dll", "ReactOS/System32/CARDS.DLL"),
		("ReactOS/AGEXPLORER.EXE", "ReactOS/agexplorer.exe"),
		("ReactOS/agntoskr.exe", "ReactOS/AGNTOSKR.EXE"),
		("reactos/web/afterglow dusk (dark, smooth).bmp", "ReactOS/Web/Afterglow Dusk (dark, smooth).bmp"),
		("sounds/chime long name.wav", "Sounds/Chime Long Name.wav"),
		("documents and settings/administrator/quill notes.lnk", "Documents and Settings/Administrator/Quill Notes.lnk"),
		("Documents and Settings/Administrator/a.scr", "Documents and Settings/Administrator/A.SCR"),
	):
		assert payload.resolve_path(disk, asked, listings) == spelled
		assert disk.read(spelled) == b"x"
	assert payload.resolve_path(disk, "ReactOS/missing.dll") is None
	assert payload.resolve_path(disk, "Nowhere/freeldr.ini") is None


def test_a_hidden_system_file_in_the_root_is_in_the_manifest(dressed):
	recipe, work = dressed
	disk = FatImage(golden_path(recipe, work))
	source = work / "f"
	source.write_bytes(b"[FREELOADER]\n")
	disk.copy_in(source, "freeldr.ini")
	disk.set_attributes("freeldr.ini", "+h +s +r")
	patched = work / "ini.bin"
	patched.write_bytes(b"[FREELOADER]\nafterglow\n")
	original = patchers.PATCHERS["test.patch"]
	patchers.PATCHERS["test.patch"] = lambda *args: [
		*original(*args),
		PatchedFile("freeldr.ini", patched, "+h +s +r"),
	]
	try:
		_, sidecar = built(recipe, work)
	finally:
		patchers.PATCHERS["test.patch"] = original
	entry = load(sidecar).entry("freeldr.ini")
	assert entry.kind == "patched" and entry.sha256 == payload.sha256_bytes(b"[FREELOADER]\nafterglow\n")
