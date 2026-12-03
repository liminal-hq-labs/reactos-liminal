# Tests for `rl compare`, on small FAT images made in the test: two that match, then one change at a time. No QEMU, no ReactOS file.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from conftest import make_fat_image
from hive_fixture import build_hive, dword, key, sz

from reactos_liminal.cli import main
from reactos_liminal.compare import (
	ALLOW_FILE,
	CompareError,
	check_image_usable,
	compare_images,
	image_in_use,
	load_allow,
	load_payload,
	normal_path,
	parse_allow,
)
from reactos_liminal.mtools import FatImage

pytestmark = pytest.mark.skipif(shutil.which("mformat") is None, reason="needs mtools")

USER = "Documents and Settings/Administrator"
PAYLOAD_FILE = b"the payload file\n" * 50
FREELDR = b"[FREELOADER]\r\nDefaultOS=ReactOS\r\nTimeOut=3\r\n"
WINLOGON = "Windows NT\\CurrentVersion\\Winlogon"
THEME = "Windows\\CurrentVersion\\ThemeManager"


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def put(fat: FatImage, tmp_path: Path, path: str, data: bytes) -> None:
	folder = ""
	for part in path.split("/")[:-1]:
		folder = f"{folder}/{part}".strip("/")
		fat.make_directory(folder)
	source = tmp_path / "upload.bin"
	source.write_bytes(data)
	fat.copy_in(source, path)


def software_hive(shell: str = "explorer.exe", afterglow: int = 3) -> bytes:
	return build_hive(
		{
			"Microsoft": key(
				{},
				{
					"Windows NT": key(
						{}, {"CurrentVersion": key({}, {"Winlogon": key({"Shell": sz(shell), "GinaDLL": sz("agmsgina.dll")})})}
					),
					"Windows": key({}, {"CurrentVersion": key({}, {"ThemeManager": key({"ThemeActive": sz("1")})})}),
				},
			),
			"Afterglow": key({"Version": dword(afterglow)}),
		}
	)


def user_hive(sound: str = "start.wav") -> bytes:
	return build_hive(
		{
			"AppEvents": key({}, {"Schemes": key({"": sz("Afterglow")}, {"Apps": key({}, {"SystemStart": key({"": sz(sound)})})})}),
			"Software": key(
				{},
				{"Microsoft": key({}, {"Windows": key({}, {"CurrentVersion": key({}, {"ThemeManager": key({"ThemeActive": sz("1")})})})})},
			),
		}
	)


def make_disk(tmp_path: Path, name: str, **changes) -> Path:
	"""One synthetic Afterglow disk in `tmp_path/work/images`, so it counts as rl's. `changes` alter one thing."""
	path = tmp_path / "work" / "images" / name
	path.parent.mkdir(parents=True, exist_ok=True)
	make_fat_image(path)
	fat = FatImage(path)
	put(fat, tmp_path, "freeldr.ini", changes.get("freeldr", FREELDR))
	put(fat, tmp_path, "ReactOS/system32/payload.dll", changes.get("payload", PAYLOAD_FILE))
	put(fat, tmp_path, "ReactOS/system32/notepad.exe", b"MZ")
	put(fat, tmp_path, f"{USER}/Desktop/Quill.lnk", changes.get("lnk", b"lnk"))
	put(fat, tmp_path, "ReactOS/system32/config/SOFTWARE", changes.get("software", software_hive()))
	put(fat, tmp_path, f"{USER}/ntuser.dat", changes.get("user", user_hive()))
	for extra in changes.get("extra", []):
		put(fat, tmp_path, extra, b"x")
	for gone in changes.get("remove", []):
		assert fat.delete_file(gone)
	return path


@pytest.fixture
def pair(tmp_path):
	return make_disk(tmp_path, "a.img"), make_disk(tmp_path, "b.img")


def write_manifest(tmp_path: Path, **overrides) -> Path:
	"""A payload manifest in the real form (`payload.py`), with the one payload file, two removals and one registry value."""
	data = {
		"schema": 1,
		"recipe": {"name": "afterglow", "sha256": "a" * 64},
		"lock": {"sha256": "b" * 64},
		"files": [
			{
				"path": "ReactOS/system32/payload.dll",
				"sha256": sha(PAYLOAD_FILE),
				"size": len(PAYLOAD_FILE),
				"kind": "patched",
				"stock_sha256": "c" * 64,
				"source": {"kind": "patcher", "name": "afterglow.test"},
				"superseded": [{"sha256": sha(b"first version"), "source": {"kind": "patcher", "name": "afterglow.first"}}],
			},
			{
				"path": f"{USER}/Desktop/Quill.lnk",
				"sha256": "d" * 64,
				"size": 10,
				"kind": "shortcut",
				"source": {"kind": "recipe", "name": "shortcuts[Quill]"},
			},
		],
		"removals": [
			{"path": "ReactOS/system32/winmine.exe", "kind": "file", "by": "trim"},
			{"path": "ReactOS/Games", "kind": "folder", "by": "trim"},
		],
		"registry": {
			"applied": True,
			"files": [{"name": "afterglow", "cd_name": "01_AG.REG", "sha256": "e" * 64}],
			"values": [
				{
					"key": "HKEY_LOCAL_MACHINE\\SOFTWARE\\Afterglow",
					"name": "Version",
					"type": 4,
					"data": "03000000",
					"source": "afterglow",
				}
			],
		},
	}
	data.update(overrides)
	path = tmp_path / "payload.json"
	path.write_text(json.dumps(data))
	return path


def run(tmp_path, first, second, *extra):
	return main(["compare", str(first), str(second), "--work", str(tmp_path / "work"), *extra])


def areas(report):
	return sorted((item.area, item.image) for item in report.mismatches)


def test_two_matching_images_pass_and_the_images_are_not_touched(pair, tmp_path, capsys):
	first, second = pair
	before = [sha(path.read_bytes()) for path in pair]
	manifest = write_manifest(tmp_path)
	assert run(tmp_path, first, second, "--manifest", str(manifest)) == 0
	out = capsys.readouterr().out
	assert "The two images match." in out and "payload files: 2" in out
	assert [sha(path.read_bytes()) for path in pair] == before


def test_a_changed_payload_file_is_reported_with_both_sums(pair, tmp_path):
	first, second = pair
	put(FatImage(second), tmp_path, "ReactOS/system32/payload.dll", b"changed")
	report = compare_images(first, second, load_payload(write_manifest(tmp_path)))
	assert areas(report) == [("files", "b")]
	found = report.mismatches[0]
	assert found.expected == sha(PAYLOAD_FILE) and found.found == sha(b"changed") and found.where == "ReactOS/system32/payload.dll"


def test_a_missing_payload_file_is_reported_for_the_image_that_lacks_it(pair, tmp_path):
	first, second = pair
	assert FatImage(first).delete_file("ReactOS/system32/payload.dll")
	report = compare_images(first, second, load_payload(write_manifest(tmp_path)))
	assert ("files", "a") in areas(report) and ("paths", "") in areas(report)


def test_a_changed_registry_value_is_reported_with_what_was_expected(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", software=software_hive(afterglow=9))
	report = compare_images(first, second, load_payload(write_manifest(tmp_path)))
	assert areas(report) == [("registry", "b")]
	assert "dword:00000003" in report.mismatches[0].expected and "dword:00000009" in report.mismatches[0].found


def test_a_registry_file_is_checked_in_both_images(tmp_path):
	first, second = make_disk(tmp_path, "a.img"), make_disk(tmp_path, "b.img", software=software_hive(afterglow=9))
	reg = tmp_path / "afterglow.reg"
	reg.write_text('Windows Registry Editor Version 5.00\n\n[HKEY_LOCAL_MACHINE\\SOFTWARE\\Afterglow]\n"Version"=dword:00000003\n')
	assert run(tmp_path, first, second, "--reg", str(reg)) == 1
	assert run(tmp_path, first, first, "--reg", str(reg)) == 0


def test_the_winlogon_shell_must_match_between_the_images(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", software=software_hive(shell="cmd.exe"))
	report = compare_images(first, second)
	assert areas(report) == [("winlogon", "")]
	assert "explorer.exe" in report.mismatches[0].expected and "cmd.exe" in report.mismatches[0].found


def test_a_different_sound_in_the_scheme_is_reported(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", user=user_hive(sound="other.wav"))
	report = compare_images(first, second)
	assert areas(report) == [("sounds", "")] and report.mismatches[0].where.startswith("HKCU\\AppEvents\\Schemes")


def test_a_different_boot_menu_is_reported_and_line_endings_alone_are_not(tmp_path):
	first = make_disk(tmp_path, "a.img")
	assert areas(compare_images(first, make_disk(tmp_path, "b.img", freeldr=FREELDR.replace(b"\r\n", b"\n")))) == []
	other = make_disk(tmp_path, "c.img", freeldr=FREELDR.replace(b"TimeOut=3", b"TimeOut=30"))
	assert areas(compare_images(first, other)) == [("freeldr", "")]


def test_an_extra_and_a_missing_path_are_each_reported(tmp_path):
	first = make_disk(tmp_path, "a.img", extra=["ReactOS/only-a.txt"])
	second = make_disk(tmp_path, "b.img", extra=["ReactOS/only-b.txt"])
	report = compare_images(first, second)
	found = {item.where: item.found for item in report.mismatches}
	assert found == {"ReactOS/only-a.txt": "only in a", "ReactOS/only-b.txt": "only in b"}


def test_a_trimmed_path_that_is_still_there_is_reported(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", extra=["ReactOS/Games/sol.exe"])
	put(FatImage(first), tmp_path, "ReactOS/system32/winmine.exe", b"MZ")
	put(FatImage(second), tmp_path, "ReactOS/system32/winmine.exe", b"MZ")
	report = compare_images(first, second, load_payload(write_manifest(tmp_path)))
	removals = [item for item in report.mismatches if item.area == "removals"]
	assert sorted((item.where, item.image) for item in removals) == [
		("ReactOS/Games", "b"),
		("ReactOS/system32/winmine.exe", "a"),
		("ReactOS/system32/winmine.exe", "b"),
	]


def test_the_allow_list_suppresses_what_may_differ_and_counts_it(tmp_path):
	first = make_disk(tmp_path, "a.img", extra=["ReactOS/Temp/one.tmp", "AGSETUP.LOG"])
	second = make_disk(tmp_path, "b.img", extra=["ReactOS/Prefetch/X.pf"])
	report = compare_images(first, second)
	assert report.ok
	assert {"ReactOS/Temp/*", "*agsetup*", "ReactOS/Prefetch/*"} <= set(report.allowed) and report.allowed["*agsetup*"] == 1


def test_the_first_logon_files_and_the_installer_cache_names_may_differ(tmp_path):
	"""What a disc install leaves that the `rl image` disk does not have: the first-logon folders and files, and the Windows Installer
	cache's random package names (seen in the first real parity run)."""
	first = make_disk(tmp_path, "a.img", extra=["ReactOS/Installer/3ff6.msi"])
	second = make_disk(
		tmp_path,
		"b.img",
		extra=["Afterglow/agsetup.log", "ReactOS/Afterglow/AGSETUP.CMD", "ReactOS/Afterglow/lnk/LNK01.LNK", "ReactOS/Installer/453c.msi"],
	)
	report = compare_images(first, second)
	assert report.ok, report.mismatches
	assert {"Afterglow/*", "ReactOS/Afterglow/*", "ReactOS/Installer/*.msi"} <= set(report.allowed)


def test_an_allow_file_adds_to_the_shipped_list_and_a_registry_pattern_covers_values(tmp_path):
	first = make_disk(tmp_path, "a.img", extra=["Logs/run.txt"])
	second = make_disk(tmp_path, "b.img", software=software_hive(afterglow=9))
	allow_file = tmp_path / "allow.json"
	allow_file.write_text(
		json.dumps(
			{
				"entries": [
					{"applies": "path", "pattern": "logs/*", "reason": "a test folder"},
					{"applies": "registry", "pattern": "HKLM\\SOFTWARE\\Afterglow\\*", "reason": "a test value"},
				]
			}
		)
	)
	assert compare_images(first, second, load_payload(write_manifest(tmp_path)), allow=load_allow(None)).ok is False
	assert compare_images(first, second, load_payload(write_manifest(tmp_path)), allow=load_allow(allow_file)).ok


@pytest.mark.parametrize(
	"entry",
	[
		{"applies": "path", "pattern": "x/*"},
		{"applies": "path", "pattern": "x/*", "reason": "  "},
		{"applies": "path", "pattern": "*", "reason": "all"},
		{"applies": "path", "pattern": "**/", "reason": "all"},
		{"applies": "path", "pattern": "../etc/*", "reason": "out"},
		{"applies": "path", "pattern": "/abs/*", "reason": "rooted"},
		{"applies": "path", "pattern": "a\\b", "reason": "backslash"},
		{"applies": "files", "pattern": "x", "reason": "kind"},
		{"applies": "path", "pattern": "x", "reason": "r", "extra": 1},
		"just a string",
	],
)
def test_a_bad_allow_entry_is_refused(entry, tmp_path, pair, capsys):
	allow_file = tmp_path / "bad.json"
	allow_file.write_text(json.dumps({"entries": [entry]}))
	with pytest.raises(CompareError):
		parse_allow(allow_file.read_text(), "bad.json")
	assert run(tmp_path, *pair, "--allow", str(allow_file)) == 2
	assert "rl:" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["not json", "[]", '{"entries": {}}'])
def test_an_allow_file_that_is_not_a_list_of_entries_is_refused(text):
	with pytest.raises(CompareError):
		parse_allow(text, "bad.json")


def test_every_shipped_allow_entry_has_a_reason_and_a_valid_form():
	entries = parse_allow(ALLOW_FILE.read_text(), "shipped")
	assert len(entries) >= 10 and all(len(entry.reason) > 20 for entry in entries)
	assert {entry.applies for entry in entries} == {"path", "registry"}


def test_the_json_report_is_stable_sorted_and_written_safely(tmp_path):
	first = make_disk(tmp_path, "a.img", extra=["ReactOS/z.txt", "ReactOS/a.txt"])
	second = make_disk(tmp_path, "b.img", software=software_hive(shell="cmd.exe"))
	manifest = write_manifest(tmp_path)
	out_one, out_two = tmp_path / "out" / "one.json", tmp_path / "out" / "two.json"
	assert run(tmp_path, first, second, "--manifest", str(manifest), "--report", str(out_one)) == 1
	assert run(tmp_path, first, second, "--manifest", str(manifest), "--report", str(out_two)) == 1
	assert out_one.read_text() == out_two.read_text()
	data = json.loads(out_one.read_text())
	assert data["ok"] is False and data["schema"] == 1 and data["images"] == {"a": "a.img", "b": "b.img"}
	assert data["manifest"] == {
		"lock_sha256": "b" * 64,
		"recipe": "afterglow",
		"recipe_sha256": "a" * 64,
		"settings_applied": "yes",
	}
	wheres = [item["where"] for item in data["mismatches"] if item["area"] == "paths"]
	assert wheres == ["ReactOS/a.txt", "ReactOS/z.txt"]
	assert list(data) == sorted(data) and not list((tmp_path / "out").glob(".*"))


def test_a_report_may_not_overwrite_an_image_or_a_file_rl_did_not_make(pair, tmp_path, capsys):
	first, second = pair
	assert run(tmp_path, first, second, "--report", str(first)) == 2
	stranger = tmp_path / "notes.json"
	stranger.write_text("mine")
	assert run(tmp_path, first, second, "--report", str(stranger)) == 2
	assert stranger.read_text() == "mine"
	assert run(tmp_path, first, second, "--report", str(stranger), "--overwrite") == 0
	assert json.loads(stranger.read_text())["ok"] is True


def test_an_image_rl_did_not_make_is_refused_until_it_has_its_sidecar(pair, tmp_path, capsys):
	first, _ = pair
	stray = tmp_path / "elsewhere" / "stray.img"
	stray.parent.mkdir()
	shutil.copy(first, stray)
	assert run(tmp_path, first, stray) == 2
	assert "rl did not make it" in capsys.readouterr().err
	(tmp_path / "elsewhere" / "stray.img.rl-owned").write_text("written by rl\n")
	assert run(tmp_path, first, stray) == 0


def test_an_image_a_virtual_machine_has_open_is_refused(pair, tmp_path):
	first, _ = pair
	proc = tmp_path / "proc"
	(proc / "4242").mkdir(parents=True)
	(proc / "4242" / "cmdline").write_bytes(b"/usr/bin/vmbox\0-drive\0file=" + str(first.resolve()).encode() + b",format=raw\0")
	(proc / "4243").mkdir()
	(proc / "4243" / "cmdline").write_bytes(b"/usr/bin/less\0" + str(first.resolve()).encode() + b"\0")
	assert "pid 4242" in (image_in_use(first, proc) or "")
	with pytest.raises(CompareError, match="refusing"):
		check_image_usable(first, tmp_path / "work", proc)
	(proc / "4242" / "cmdline").write_bytes(b"/usr/bin/vmbox\0-drive\0file=/some/other.img\0")
	assert image_in_use(first, proc) is None


def test_a_missing_image_is_refused(pair, tmp_path, capsys):
	assert run(tmp_path, pair[0], tmp_path / "work" / "images" / "none.img") == 2


def test_manifest_paths_and_errors(tmp_path):
	assert normal_path("C:\\ReactOS\\system32\\x.dll") == "ReactOS/system32/x.dll" and normal_path("/a/b/") == "a/b"
	bad = tmp_path / "bad.json"
	good = json.loads(write_manifest(tmp_path).read_text())
	for text in (
		"not json",
		json.dumps({**good, "schema": 2}),
		json.dumps({**good, "files": [{**good["files"][0], "sha256": "short"}]}),
		json.dumps({**good, "registry": {"applied": True, "files": [], "values": [{**good["registry"]["values"][0], "data": "zz"}]}}),
	):
		bad.write_text(text)
		with pytest.raises(CompareError):
			load_payload(bad)


def test_a_shortcut_is_only_looked_for_and_a_replaced_patch_is_named(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", payload=b"first version", lnk=b"a different lnk, made later")
	report = compare_images(first, second, load_payload(write_manifest(tmp_path)))
	assert areas(report) == [("files", "b")]
	assert "afterglow.first" in report.mismatches[0].found
	third = make_disk(tmp_path, "c.img", remove=[f"{USER}/Desktop/Quill.lnk"])
	missing = compare_images(third, third, load_payload(write_manifest(tmp_path)))
	assert [item.where for item in missing.mismatches] == [f"{USER}/Desktop/Quill.lnk"] * 2


def test_a_manifest_without_settings_checks_no_registry_values(tmp_path):
	manifest = write_manifest(tmp_path, registry={"applied": False, "files": [], "values": []})
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img", software=software_hive(afterglow=9))
	assert compare_images(first, second, load_payload(manifest)).counts["registry values"] == 0


def test_hidden_and_system_files_are_part_of_the_path_set(tmp_path):
	first = make_disk(tmp_path, "a.img")
	second = make_disk(tmp_path, "b.img")
	for image in (first, second):
		FatImage(image).set_attributes("freeldr.ini", "+h +s")
	hidden = tmp_path / "hidden.txt"
	hidden.write_bytes(b"x")
	FatImage(second).copy_in(hidden, "ReactOS/secret.txt")
	FatImage(second).set_attributes("ReactOS/secret.txt", "+h +s")
	report = compare_images(first, second)
	assert [(item.where, item.found) for item in report.mismatches] == [("ReactOS/secret.txt", "only in b")]
	assert report.counts["paths in a"] == len(FatImage(first).run("mdir", "-a", "-s", "-b", "::/").stdout.decode().splitlines())
