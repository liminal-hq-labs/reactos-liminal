# Tests for the Setup art patcher and the disc's graphical Setup program on synthetic PE files, a fake Afterglow tree and a tiny FAT disk
# (no ReactOS file is used; the real files' sums are checked only against the table).
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import struct

import pytest
from conftest import REPO
from pe_fixtures import make_dll
from test_patch_dialog_bitmaps import bmp24, dib8, dib24

from reactos_liminal import patch_base, patch_dialog_bitmaps, patch_setup_art
from reactos_liminal.patchers import PATCHERS, PatchError, run_patchers
from reactos_liminal.pe_resource import PeFile, pe_checksum
from reactos_liminal.recipe import PATCHERS as RECIPE_PATCHERS
from reactos_liminal.recipe import load

SYSSETUP = "ReactOS/system32/syssetup.dll"
USERINIT = "ReactOS/system32/userinit.exe"
WIDTH, HEIGHT = 8, 4


def bmp8(fill: int, width: int = WIDTH, height: int = HEIGHT) -> bytes:
	body = dib8(fill, width, height)
	return b"BM" + struct.pack("<IHHI", 14 + len(body), 0, 0, 14 + 40 + 1024) + body


def b24(fill: int) -> bytes:
	return bmp24(fill, WIDTH, HEIGHT)


def row(name, module, resource, bits, bitmap, folder):
	return {
		"id": name,
		"file": f"desktop/{folder}/{name}.svg",
		"bitmap": bitmap,
		"module": module,
		"resource": resource,
		"name": name,
		"size": [WIDTH, HEIGHT],
		"bits": bits,
	}


# The map records the watermark at the art's 24 bits although the stock bitmap is 8-bit (the `stock_bits` table says so by name).
ROWS = [
	row("IDB_WATERMARK", "syssetup.dll", 100, 24, "mark.bmp", "setup"),
	row("IDB_HEADER", "syssetup.dll", 101, 24, "header.bmp", "setup"),
	row("IDB_REACTOS", "syssetup.dll", 106, 24, "banner.bmp", "dialogs"),
	row("IDB_LINE", "syssetup.dll", 107, 24, "bar.bmp", "logon"),
	row("IDB_ROSLOGO", "userinit.exe", 100, 24, "logo.bmp", "setup"),
	row("IDB_ROSMASK", "userinit.exe", 101, 8, "mask.bmp", "setup"),
]
ART = {
	"desktop/setup": {"mark.bmp": b24(0x11), "header.bmp": b24(0x12), "logo.bmp": b24(0x13), "mask.bmp": bmp8(0x14)},
	"desktop/dialogs": {"banner.bmp": b24(0x21)},
	"desktop/logon": {"bar.bmp": b24(0x31)},
}


def sized(maker, fill):
	return maker(fill, WIDTH, HEIGHT)


def stock_syssetup() -> bytes:
	return make_dll(
		{}, {}, bitmaps={100: sized(dib8, 1), 101: sized(dib24, 2), 102: sized(dib24, 3), 106: sized(dib24, 4), 107: sized(dib24, 5)}
	)


def stock_userinit() -> bytes:
	return make_dll({}, {}, bitmaps={100: sized(dib24, 6), 101: sized(dib8, 7)})


def write_tree(tree, rows=ROWS, art=ART):
	icons = tree / "desktop" / "icons"
	icons.mkdir(parents=True, exist_ok=True)
	(icons / "map.json").write_text(json.dumps({"icons": [], "bitmaps": rows}))
	for folder, files in art.items():
		directory = tree / folder
		directory.mkdir(parents=True, exist_ok=True)
		writes = "".join(f"open(os.path.join(sys.argv[1], {name!r}), 'wb').write({data!r})\n" for name, data in files.items())
		(directory / "render.py").write_text(f"import os, sys\nos.makedirs(sys.argv[1], exist_ok=True)\n{writes}")
		(directory / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()))


def bitmap_of(data: bytes, resource_id: int) -> bytes:
	slot = PeFile(data).bitmap(resource_id)
	return data[slot.data_offset : slot.data_offset + slot.size]


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


@pytest.fixture
def setup(fat, tmp_path, monkeypatch):
	syssetup, userinit = stock_syssetup(), stock_userinit()
	fat.make_directory("ReactOS")
	fat.make_directory("ReactOS/system32")
	for path, content in ((SYSSETUP, syssetup), (USERINIT, userinit)):
		local = tmp_path / path.rsplit("/", 1)[1]
		local.write_bytes(content)
		fat.copy_in(local, path)
	exe = make_dll({}, {}, bitmaps={100: sized(dib8, 8), 101: sized(dib24, 9), 102: sized(dib24, 10)})
	spec = {
		"files": [{"path": SYSSETUP, "stock_sha256": sha(syssetup)}, {"path": USERINIT, "stock_sha256": sha(userinit)}],
		"stock_bits": {"IDB_WATERMARK": 8},
		"program": {"path": "i386/reactos.exe", "stock_sha256": sha(exe), "from": SYSSETUP, "bitmaps": [100, 101]},
	}
	monkeypatch.setattr(patch_setup_art, "load_spec", lambda: spec)
	pins_file = tmp_path / "pins.json"
	pins_file.write_text(json.dumps({"families": {}}))
	monkeypatch.setattr(patch_setup_art, "PINS_FILE", pins_file)
	tree = tmp_path / "tree"
	write_tree(tree)
	scratch = tmp_path / "scratch"
	scratch.mkdir()
	return {
		"fat": fat,
		"tree": tree,
		"scratch": scratch,
		"syssetup": syssetup,
		"userinit": userinit,
		"exe": exe,
		"spec": spec,
		"pins": pins_file,
	}


def run(world, tmp_path, recording=True):
	if recording:
		with patch_base.recording() as recorder:
			return run_patchers(["afterglow.setup-art"], world["fat"], world["tree"], tmp_path, world["scratch"]), recorder
	return run_patchers(["afterglow.setup-art"], world["fat"], world["tree"], tmp_path, world["scratch"]), None


def test_the_patcher_is_registered_and_the_recipe_may_list_it():
	assert PATCHERS["afterglow.setup-art"] is patch_setup_art.setup_art
	assert "afterglow.setup-art" in RECIPE_PATCHERS


def test_the_watermark_grows_into_a_new_section_and_the_rest_are_written_in_place(setup, tmp_path):
	patched, _recorder = run(setup, tmp_path)
	assert [item.image_path for item in patched] == [SYSSETUP, USERINIT]
	syssetup, userinit = (item.local_file.read_bytes() for item in patched)
	assert bitmap_of(syssetup, 100) == dib24(0x11, WIDTH, HEIGHT)  # 24-bit now, over the 8-bit slot
	assert b".agbmp" in syssetup[:0x400] and len(syssetup) > len(setup["syssetup"])
	assert bitmap_of(syssetup, 101) == dib24(0x12, WIDTH, HEIGHT)
	assert bitmap_of(syssetup, 106) == dib24(0x21, WIDTH, HEIGHT) and bitmap_of(syssetup, 107) == dib24(0x31, WIDTH, HEIGHT)
	assert bitmap_of(syssetup, 102) == dib24(3, WIDTH, HEIGHT)  # the theme previews are not in the map's rows: stock
	assert len(userinit) == len(setup["userinit"])  # userinit.exe changes in place only
	assert bitmap_of(userinit, 100) == dib24(0x13, WIDTH, HEIGHT) and bitmap_of(userinit, 101) == bmp8(0x14)[14:]
	for data in (syssetup, userinit):
		checksum_at = PeFile(data).checksum_offset
		assert struct.unpack_from("<I", data, checksum_at)[0] == pe_checksum(data, checksum_at)


def test_in_place_writes_move_only_the_bitmap_bytes_and_the_checksum(setup, tmp_path):
	patched, _recorder = run(setup, tmp_path)
	new = patched[1].local_file.read_bytes()
	old = setup["userinit"]
	slots = [PeFile(old).bitmap(number) for number in (100, 101)]
	checksum_at = PeFile(new).checksum_offset
	differing = [offset for offset in range(len(new)) if new[offset] != old[offset]]
	assert differing
	assert all(
		any(slot.data_offset <= offset < slot.data_offset + slot.size for slot in slots) or checksum_at <= offset < checksum_at + 4
		for offset in differing
	)


@pytest.mark.parametrize("path", [SYSSETUP, USERINIT])
def test_a_changed_stock_file_is_refused_naming_the_file(setup, tmp_path, path):
	changed = tmp_path / "changed.bin"
	data = bytearray(setup["syssetup"] if path == SYSSETUP else setup["userinit"])
	data[-1] ^= 1  # one byte
	changed.write_bytes(bytes(data))
	setup["fat"].copy_in(changed, path)
	with pytest.raises(PatchError, match=f"{path} is not the stock file"):
		run(setup, tmp_path)


def test_a_bitmap_whose_stock_size_is_not_the_maps_is_refused(setup, tmp_path):
	wrong = [{**ROWS[1], "size": [WIDTH + 1, HEIGHT]}]
	write_tree(
		setup["tree"],
		ROWS[:1] + wrong + ROWS[2:],
		{**ART, "desktop/setup": {**ART["desktop/setup"], "header.bmp": bmp24(0x12, WIDTH + 1, HEIGHT)}},
	)
	with pytest.raises(PatchError, match="the map says"):
		run(setup, tmp_path)


def test_art_of_another_size_or_depth_is_refused(setup, tmp_path):
	write_tree(setup["tree"], art={**ART, "desktop/logon": {"bar.bmp": bmp24(0x31, WIDTH + 1, HEIGHT)}})
	with pytest.raises(PatchError, match="is not a 8 x 4, 24-bit bitmap"):
		run(setup, tmp_path)


def test_a_stock_bitmap_of_another_depth_than_the_table_says_is_refused(setup, tmp_path):
	setup["spec"]["stock_bits"] = {}  # the map says 24 for the watermark; the stock slot is 8-bit
	with pytest.raises(PatchError, match="is 8 x 4 at 8 bits in the file"):
		run(setup, tmp_path)


def test_the_8_bit_fallback_art_is_written_in_place_with_one_map_change(setup, tmp_path):
	write_tree(
		setup["tree"],
		[{**ROWS[0], "bits": 8, "bitmap": "mark8.bmp"}, *ROWS[1:]],
		{**ART, "desktop/setup": {**ART["desktop/setup"], "mark8.bmp": bmp8(0x15)}},
	)
	patched, _recorder = run(setup, tmp_path)
	syssetup = patched[0].local_file.read_bytes()
	assert len(syssetup) == len(setup["syssetup"]) and bitmap_of(syssetup, 100) == bmp8(0x15)[14:]


def test_art_that_does_not_match_afterglows_sums_is_refused(setup, tmp_path):
	(setup["tree"] / "desktop" / "setup" / "SHA256SUMS").write_text("".join(f"{'0' * 64}  {name}\n" for name in ART["desktop/setup"]))
	with pytest.raises(PatchError, match="Afterglow records"):
		run(setup, tmp_path)


def test_the_result_is_checked_against_its_pin_and_an_unpinned_set_is_refused(setup, tmp_path):
	_patched, recorder = run(setup, tmp_path)
	((digest, results),) = recorder.results["setup-art"].items()
	assert set(results) == {SYSSETUP, USERINIT}
	pins = {"families": {"setup-art": {digest: results}}}

	def again(name):
		setup["scratch"] = tmp_path / name
		setup["scratch"].mkdir()
		return run(setup, tmp_path, recording=False)[0]

	setup["pins"].write_text(json.dumps(pins))
	assert len(again("pinned")) == 2
	pins["families"]["setup-art"][digest][SYSSETUP] = "0" * 64
	setup["pins"].write_text(json.dumps(pins))
	with pytest.raises(PatchError, match="expected"):
		again("stale")
	setup["pins"].write_text(json.dumps({"families": {}}))
	with pytest.raises(PatchError, match="no pinned result"):
		again("unpinned")


def test_a_patcher_left_out_of_the_list_changes_nothing(setup, tmp_path):
	assert run_patchers([], setup["fat"], setup["tree"], tmp_path, setup["scratch"]) == []


def test_a_file_the_trim_removes_is_left_alone(setup, tmp_path):
	with patch_base.recording(), patch_base.skipping(lambda path: path == USERINIT):
		patched = run_patchers(["afterglow.setup-art"], setup["fat"], setup["tree"], tmp_path, setup["scratch"])
	assert [item.image_path for item in patched] == [SYSSETUP]


def test_two_runs_give_the_same_bytes(setup, tmp_path):
	first, _ = run(setup, tmp_path)
	setup["scratch"] = tmp_path / "again"
	setup["scratch"].mkdir()
	second, _ = run(setup, tmp_path)
	assert [item.local_file.read_bytes() for item in first] == [item.local_file.read_bytes() for item in second]


# --- the graphical Setup program ---


def test_the_program_takes_exactly_the_two_wizard_bitmaps_of_the_patched_syssetup(setup, tmp_path):
	patched, _recorder = run(setup, tmp_path)
	syssetup = patched[0].local_file.read_bytes()
	result = patch_setup_art.setup_program_bytes(setup["exe"], syssetup)
	assert bitmap_of(result, 100) == bitmap_of(syssetup, 100) and bitmap_of(result, 101) == bitmap_of(syssetup, 101)
	assert bitmap_of(result, 102) == dib24(10, WIDTH, HEIGHT)  # not one of the two ids: untouched
	assert b".agbmp" in result[:0x400]
	assert patch_setup_art.setup_program_bytes(setup["exe"], syssetup) == result  # the same bytes every time


def test_the_program_refuses_another_stock_file_and_a_syssetup_without_the_bitmaps(setup, tmp_path):
	patched, _recorder = run(setup, tmp_path)
	syssetup = patched[0].local_file.read_bytes()
	with pytest.raises(PatchError, match="is not the stock file"):
		patch_setup_art.setup_program_bytes(setup["exe"] + b"\0", syssetup)
	with pytest.raises(PatchError, match="cannot take syssetup.dll's bitmaps"):
		patch_setup_art.setup_program_bytes(setup["exe"], make_dll({}, {}, bitmaps={102: dib24(1)}))


def test_the_program_refuses_a_bitmap_of_another_size(setup):
	smaller = make_dll({}, {}, bitmaps={100: dib24(1, WIDTH - 1, HEIGHT), 101: sized(dib24, 2)})
	with pytest.raises(PatchError, match="is not a 8 x 4"):
		patch_setup_art.setup_program_bytes(setup["exe"], smaller)


def test_the_program_result_is_pinned_by_the_syssetup_it_came_with(setup, tmp_path):
	patched, recorder = run(setup, tmp_path)
	((digest, results),) = recorder.results["setup-art"].items()
	with patch_base.recording() as second:
		second.record("setup-art", digest, SYSSETUP, results[SYSSETUP])
		iso_exe = tmp_path / "reactos.exe"
		iso_exe.write_bytes(setup["exe"])
		original = patch_setup_art.program_from_iso
		patch_setup_art.program_from_iso = lambda _iso: setup["exe"]
		try:
			patch_setup_art.settle_program(iso_exe, patched)
		finally:
			patch_setup_art.program_from_iso = original
	recorded = second.results["setup-art"][digest]["i386/reactos.exe"]
	assert recorded == sha(patch_setup_art.setup_program_bytes(setup["exe"], patched[0].local_file.read_bytes()))
	setup["pins"].write_text(json.dumps({"families": {"setup-art": {digest: {**results, "i386/reactos.exe": recorded}}}}))
	assert patch_setup_art.pinned_program_result(results[SYSSETUP]) == recorded
	assert patch_setup_art.pinned_program_result("1" * 64) is None


# --- the shipped table ---


def test_the_shipped_table_names_files_and_hashes_only():
	spec = json.loads(patch_setup_art.SPEC_FILE.read_text())
	assert [item["path"] for item in spec["files"]] == [SYSSETUP, USERINIT]
	assert all(set(item) == {"path", "stock_sha256"} for item in spec["files"])  # no resource ids here (RL-53.2)
	assert spec["files"][0]["stock_sha256"] == "11de6626639ec8607787520f28652a954bfb5af5ba8518d5927ac89a3b002d0e"
	assert spec["files"][1]["stock_sha256"] == "30917227f7ec9a71ed22eb499e097628362722fedf8465ead94882043902fc0f"
	assert spec["program"]["path"] == "i386/reactos.exe"
	assert spec["program"]["stock_sha256"] == "afb71d962a0079d91125486ae3c045c8e546e0e539a77a7bd0bec868f31a7ef6"
	assert spec["stock_bits"] == {"IDB_WATERMARK": 8}


def test_this_patcher_and_the_dialog_bitmaps_patcher_never_claim_the_same_file():
	mine = {item["path"] for item in patch_setup_art.load_spec()["files"]}
	theirs = {item["path"] for item in patch_dialog_bitmaps.load_spec()["files"]}
	assert not mine & theirs


def test_the_pinned_result_covers_the_two_files_and_the_program():
	(results,) = patch_setup_art.pinned_family().values()
	assert set(results) == {SYSSETUP, USERINIT, "i386/reactos.exe"}
	assert patch_setup_art.pinned_program_result(results[SYSSETUP]) == results["i386/reactos.exe"]


@pytest.mark.parametrize("recipe_name", ["afterglow.toml", "afterglow-compact.toml"])
def test_both_afterglow_recipes_list_the_patcher_after_the_dialog_bitmaps(recipe_name):
	names = load(REPO / "recipes" / recipe_name).section("patchers", "list")
	assert names.index("afterglow.setup-art") > names.index("afterglow.dialog-bitmaps")
