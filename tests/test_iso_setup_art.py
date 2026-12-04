# Tests for the Setup art on the disc: graphical Setup's `i386/reactos.exe` takes the wizard bitmaps of the image's patched `syssetup.dll`,
# and the loose `userinit.exe` and `syssetup.dll` of the live environment are replaced by the same route as every patched file. A synthetic
# official disc and a synthetic finished image carry the files; no ReactOS file is used.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import pytest
from assembly_fixtures import make_image, make_official_tree, synthetic_constants, write_recipe
from iso_fixtures import have_writer
from live_fixtures import PATCHED
from pe_fixtures import make_dll
from test_patch_dialog_bitmaps import dib8, dib24

from reactos_liminal import iso as iso_module
from reactos_liminal import patch_setup_art
from reactos_liminal.iso import IsoError, assemble_tree, build_iso, check_setup_program, load_image_manifest, read_disc_file
from reactos_liminal.isobuild import detect_writer, read_primary_tree, remove_tree, write_iso
from reactos_liminal.isotree import apply_install, changed_files, check_no_answers, stock_tree
from reactos_liminal.mtools import FatImage

pytestmark = pytest.mark.skipif(
	not have_writer() or shutil.which("gcab") is None, reason="needs xorriso, an ISO writer (mkisofs or genisoimage) and gcab"
)

EPOCH = 1756425600
W, H = 8, 4
SYSSETUP = "ReactOS/system32/syssetup.dll"
USERINIT = "ReactOS/system32/userinit.exe"
PROGRAM = "i386/reactos.exe"
STOCK_PROGRAM = make_dll({}, {}, bitmaps={100: dib8(1, W, H), 101: dib24(2, W, H), 102: dib24(3, W, H)})
STOCK_SYSSETUP = make_dll({}, {}, bitmaps={100: dib8(4, W, H), 101: dib24(5, W, H)})
STOCK_USERINIT = make_dll({}, {}, bitmaps={100: dib24(6, W, H), 101: dib8(7, W, H)})
PATCHED_SYSSETUP = make_dll({}, {}, bitmaps={100: dib24(0x44, W, H), 101: dib24(0x55, W, H)})
PATCHED_USERINIT = make_dll({}, {}, bitmaps={100: dib24(0x66, W, H), 101: dib8(0x77, W, H)})


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def no_clock(monkeypatch):
	monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
	monkeypatch.setattr(iso_module, "check_changes", lambda manifest, changes: [])


@pytest.fixture
def spec_and_pins(tmp_path, monkeypatch):
	"""The table and the pin file for the synthetic stock files; returns the pinned `i386/reactos.exe` bytes."""
	spec = {
		"files": [{"path": SYSSETUP, "stock_sha256": sha(STOCK_SYSSETUP)}, {"path": USERINIT, "stock_sha256": sha(STOCK_USERINIT)}],
		"stock_bits": {},
		"program": {"path": PROGRAM, "stock_sha256": sha(STOCK_PROGRAM), "from": SYSSETUP, "bitmaps": [100, 101]},
	}
	monkeypatch.setattr(patch_setup_art, "load_spec", lambda: spec)
	result = patch_setup_art.setup_program_bytes(STOCK_PROGRAM, PATCHED_SYSSETUP)
	pins = tmp_path / "pins.json"
	pins.write_text(
		json.dumps(
			{"families": {"setup-art": {"d": {SYSSETUP: sha(PATCHED_SYSSETUP), USERINIT: sha(PATCHED_USERINIT), PROGRAM: sha(result)}}}}
		)
	)
	monkeypatch.setattr(patch_setup_art, "PINS_FILE", pins)
	return result


def set_sources(image: Path, names: dict[str, str]) -> None:
	"""The synthetic manifest names every patcher `t`; this names the Setup art's patcher for its two files."""
	path = image.with_name(image.name + ".payload.json")
	document = json.loads(path.read_text())
	for item in document["files"]:
		if item["path"] in names:
			item["source"] = {"kind": "patcher", "name": names[item["path"]]}
	path.write_text(json.dumps(document))


def stage_official(tmp_path) -> Path:
	tree = make_official_tree(tmp_path / "official")
	for name, data in (
		(PROGRAM, STOCK_PROGRAM),
		("reactos/system32/syssetup.dll", STOCK_SYSSETUP),
		("reactos/system32/userinit.exe", STOCK_USERINIT),
	):
		(tree / name).write_bytes(data)
	return tree


@pytest.fixture
def world(tmp_path, fat, monkeypatch, spec_and_pins):
	synthetic_constants(monkeypatch)
	official_tree = stage_official(tmp_path)
	official = tmp_path / "work" / "dl" / "TEST.iso"
	write_iso(official_tree, official, tmp_path / "official-scratch", detect_writer(), EPOCH)
	recipe = write_recipe(tmp_path / "recipe.toml", hashlib.sha256(official.read_bytes()).hexdigest())
	scratch = tmp_path / "scratch"
	scratch.mkdir()
	patched = {**PATCHED, SYSSETUP: (PATCHED_SYSSETUP, STOCK_SYSSETUP), USERINIT: (PATCHED_USERINIT, STOCK_USERINIT)}
	make_image(recipe, fat, scratch, patched=patched)
	set_sources(fat.image, {SYSSETUP: patch_setup_art.PATCHER, USERINIT: patch_setup_art.PATCHER})
	return {"recipe": recipe, "work": tmp_path / "work", "image": fat.image, "iso": official, "tmp": tmp_path, "result": spec_and_pins}


def build(world, name="out.iso", **options):
	return build_iso(world["recipe"], world["work"], world["image"], world["tmp"] / name, **options)


def assembled(world, tmp_path, name="tree", install=False):
	tree = tmp_path / name
	stock_tree(world["iso"], tree)
	scratch = tmp_path / f"{name}-scratch"
	scratch.mkdir()
	manifest = load_image_manifest(world["recipe"], world["image"])
	assembly = assemble_tree(tree, world["recipe"], manifest, FatImage(world["image"]).read, world["image"], scratch)
	if install:
		apply_install(tree, iso_module.install_answers(world["recipe"], assembly.theme))
	return tree, assembly


def test_the_graphical_setup_program_takes_the_wizard_bitmaps_from_the_image(world):
	out = build(world)
	assert read_disc_file(out, PROGRAM) == world["result"] and read_disc_file(out, PROGRAM) != STOCK_PROGRAM


def test_the_assembly_changes_only_the_expected_disc_files(world, tmp_path):
	official = tmp_path / "plain"
	stock_tree(world["iso"], official)
	tree, assembly = assembled(world, tmp_path)
	changed = set(changed_files(official, tree))
	assert {PROGRAM, "reactos/system32/syssetup.dll", "reactos/system32/userinit.exe", "i386/afterglow.cab"} <= changed
	assert assembly.setup_program == sha(world["result"])
	assert (tree / PROGRAM).read_bytes() == world["result"]


def test_the_live_environment_replaces_the_loose_syssetup_and_userinit(world, tmp_path):
	"""The live logo (WP-ISO-9d-b): the loose `userinit.exe` is replaced because it has the manifest's stock sum."""
	out = build(world)
	assert read_disc_file(out, "reactos/system32/userinit.exe") == PATCHED_USERINIT
	assert read_disc_file(out, "reactos/system32/syssetup.dll") == PATCHED_SYSSETUP


def test_a_loose_userinit_that_is_not_the_stock_file_stops_the_build(world, tmp_path):
	tree = tmp_path / "bad"
	stock_tree(world["iso"], tree)
	(tree / "reactos" / "system32" / "userinit.exe").write_bytes(b"MZ not the stock file")
	manifest = load_image_manifest(world["recipe"], world["image"])
	scratch = tmp_path / "bad-scratch"
	scratch.mkdir()
	with pytest.raises(Exception, match="not the stock files the patchers started from"):
		assemble_tree(tree, world["recipe"], manifest, FatImage(world["image"]).read, world["image"], scratch)
	remove_tree(tree)


def test_a_stock_program_that_is_not_the_0_4_16_file_is_refused_and_nothing_is_written(world, tmp_path):
	tree = tmp_path / "bad-exe"
	stock_tree(world["iso"], tree)
	(tree / PROGRAM).write_bytes(STOCK_PROGRAM + b"\0")
	manifest = load_image_manifest(world["recipe"], world["image"])
	scratch = tmp_path / "bad-exe-scratch"
	scratch.mkdir()
	with pytest.raises(IsoError, match="is not the stock file"):
		iso_module.apply_setup_program(tree, manifest, FatImage(world["image"]).read, iso_module.Assembly())
	assert (tree / PROGRAM).read_bytes() == STOCK_PROGRAM + b"\0"
	remove_tree(tree)


def test_an_image_syssetup_that_is_not_a_pinned_result_is_refused(world, tmp_path, monkeypatch):
	pins = json.loads(patch_setup_art.PINS_FILE.read_text())
	pins["families"]["setup-art"]["d"][SYSSETUP] = "0" * 64
	patch_setup_art.PINS_FILE.write_text(json.dumps(pins))
	with pytest.raises(IsoError, match="not a pinned result"):
		assembled(world, tmp_path)


def test_a_pinned_program_result_that_differs_is_refused(world, tmp_path):
	pins = json.loads(patch_setup_art.PINS_FILE.read_text())
	pins["families"]["setup-art"]["d"][PROGRAM] = "0" * 64
	patch_setup_art.PINS_FILE.write_text(json.dumps(pins))
	with pytest.raises(IsoError, match="the pin says"):
		assembled(world, tmp_path)


def test_a_manifest_without_the_setup_art_leaves_the_program_stock_and_says_so(world, tmp_path):
	set_sources(world["image"], {SYSSETUP: "afterglow.something-else"})
	tree, assembly = assembled(world, tmp_path)
	assert (tree / PROGRAM).read_bytes() == STOCK_PROGRAM and not assembly.setup_program
	assert any("keeps its stock art" in note for note in assembly.notes)


def test_a_rerun_on_the_same_tree_changes_nothing(world, tmp_path):
	tree, assembly = assembled(world, tmp_path)
	before = (tree / PROGRAM).stat().st_ino
	manifest = load_image_manifest(world["recipe"], world["image"])
	again = iso_module.Assembly()
	iso_module.apply_setup_program(tree, manifest, FatImage(world["image"]).read, again)
	assert (tree / PROGRAM).stat().st_ino == before and again.setup_program == assembly.setup_program
	(tree / PROGRAM).write_bytes(b"MZ")
	with pytest.raises(IsoError, match="Afterglow Setup program"):
		check_setup_program(tree, assembly)


def test_the_published_tree_still_has_no_answers_and_the_install_cd_differs_in_exactly_three_files(world, tmp_path):
	published, _ = assembled(world, tmp_path)
	install, _ = assembled(world, tmp_path, "install-tree", install=True)
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]
	check_no_answers(published)
	assert (install / PROGRAM).read_bytes() == (published / PROGRAM).read_bytes()


def test_the_notes_and_changes_txt_list_the_new_files(world):
	out = build(world)
	changes = read_disc_file(out, "CHANGES.txt").decode("ascii")
	assert PROGRAM in changes and sha(STOCK_PROGRAM) in changes and sha(world["result"]) in changes
	assert "replaced reactos/system32/userinit.exe" in changes and "replaced reactos/system32/syssetup.dll" in changes
	listing = read_disc_file(out, "i386/afterglow.inf").decode("latin-1").casefold()
	assert "syssetup.dll" in listing and "userinit.exe" in listing  # the second cabinet carries both for the installed system


def test_the_disc_layout_stays_reproducible_with_the_new_files(world):
	"""RL-89: two builds, and one from a tree on another filesystem, are byte for byte the same."""
	first, second = build(world, "one.iso"), build(world, "two.iso")
	assert first.read_bytes() == second.read_bytes()
	shm = Path("/dev/shm")
	scratch = Path(tempfile.mkdtemp(dir=shm if shm.is_dir() else world["tmp"]))
	try:
		third = build(world, "three.iso", scratch_dir=scratch)
	finally:
		shutil.rmtree(scratch, ignore_errors=True)
	assert third.read_bytes() == first.read_bytes()
	assert PROGRAM in read_primary_tree(first)


def test_the_install_cd_carries_the_same_program(world):
	out = world["work"] / "iso" / "test-install-cd.iso"
	build_iso(world["recipe"], world["work"], world["image"], out, install_cd=True)
	assert read_disc_file(out, PROGRAM) == world["result"]


def test_the_manifest_row_for_syssetup_carries_the_stock_sum(world):
	manifest = load_image_manifest(world["recipe"], world["image"])
	for path, stock in ((SYSSETUP, STOCK_SYSSETUP), (USERINIT, STOCK_USERINIT)):
		entry = manifest.entry(path)
		assert entry.kind == "patched" and entry.stock_sha256 == sha(stock) and entry.source["name"] == "afterglow.setup-art"
