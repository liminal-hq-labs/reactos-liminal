# Tests for `rl iso`: the Afterglow disc assembled from a synthetic official disc and a synthetic finished image with its payload manifest,
# and the install CD that differs from it in the answer files only.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import pytest
from assembly_fixtures import KERNEL, STOCK_WALLPAPERS, make_image, make_official_tree, synthetic_constants, write_recipe
from iso_fixtures import have_writer
from live_fixtures import ADDED, PATCHED, sha

from reactos_liminal import iso as iso_module
from reactos_liminal import licences, patch_textmode
from reactos_liminal.fetch import FetchError
from reactos_liminal.iso import (
	IsoError,
	assemble_tree,
	build_iso,
	check_published_disc,
	install_answers,
	load_image_manifest,
	nonce_for,
	read_disc_file,
)
from reactos_liminal.isobuild import detect_writer, freeldr_lookup, read_primary_tree, remove_tree, write_iso
from reactos_liminal.isotree import apply_install, changed_files, check_no_answers, stock_tree
from reactos_liminal.mtools import FatImage

pytestmark = pytest.mark.skipif(
	not have_writer() or shutil.which("gcab") is None, reason="needs xorriso, an ISO writer (mkisofs or genisoimage) and gcab"
)

EPOCH = 1756425600


@pytest.fixture(autouse=True)
def no_clock(monkeypatch):
	monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
	monkeypatch.setattr(iso_module, "check_changes", lambda manifest, changes: [])  # the synthetic CHANGES.txt is not the image's own


@pytest.fixture
def world(tmp_path, fat, monkeypatch):
	"""An official disc, a recipe pinned to it and an image with its manifest. Returns a namespace-like dict."""
	synthetic_constants(monkeypatch)
	official_tree = make_official_tree(tmp_path / "official")
	official = tmp_path / "work" / "dl" / "TEST.iso"
	write_iso(official_tree, official, tmp_path / "official-scratch", detect_writer(), EPOCH)
	digest = hashlib.sha256(official.read_bytes()).hexdigest()
	recipe = write_recipe(tmp_path / "recipe.toml", digest)
	scratch = tmp_path / "scratch"
	scratch.mkdir()
	contents = make_image(recipe, fat, scratch)
	return {"recipe": recipe, "work": tmp_path / "work", "image": fat.image, "iso": official, "contents": contents, "tmp": tmp_path}


def build(world, name="out.iso", **options):
	return build_iso(world["recipe"], world["work"], world["image"], world["tmp"] / name, **options)


def text(iso, path):
	return read_disc_file(iso, path).decode("latin-1")


def change_recipe(world, key, value):
	"""An `[iso]` setting is part of the lock, so the image's manifest is written again for the changed recipe."""
	world["recipe"].data["iso"][key] = value
	scratch = world["tmp"] / "again"
	scratch.mkdir(exist_ok=True)
	make_image(world["recipe"], FatImage(world["image"]), scratch)


def assembled(world, tmp_path, install=False):
	"""The assembled tree (and the install CD's edits when asked) without writing a disc."""
	tree = tmp_path / ("install-tree" if install else "tree")
	stock_tree(world["iso"], tree)
	scratch = tmp_path / ("install-scratch" if install else "scratch2")
	scratch.mkdir()
	manifest = load_image_manifest(world["recipe"], world["image"])
	assembly = assemble_tree(tree, world["recipe"], manifest, FatImage(world["image"]).read, world["image"], scratch)
	if install:
		apply_install(tree, install_answers(world["recipe"], assembly.theme))
	return tree, assembly


# --- the published disc ---


def test_the_published_disc_has_every_assembled_piece(world):
	out = build(world)
	names = read_primary_tree(out)
	for path in (
		"i386/afterglow.cab",
		"i386/afterglow.inf",
		"i386/agreg.inf",
		"NOTICE.txt",
		"CHANGES.txt",
		"LICENSES/GPL-2.0.txt",
		"reactos/system32/agntoskr.exe",
	):
		assert path in names, path
	assert read_disc_file(out, "reactos/system32/agntoskr.exe") == KERNEL
	assert "Cabinet = afterglow.cab" in text(out, "i386/txtsetup.sif") and "agreg.inf,AddReg" in text(out, "i386/txtsetup.sif")
	assert "/NODEBUG" not in text(out, "i386/txtsetup.sif")
	assert "RunOnce" in text(out, "i386/agreg.inf") and "AGSETUP.CMD" in text(out, "i386/agreg.inf")


def test_the_label_is_the_recipes_volume(world):
	out = build(world)
	label = out.read_bytes()[16 * 2048 + 40 : 16 * 2048 + 72].decode().strip()
	assert label == world["recipe"].section("iso")["volume"] == "Afterglow"
	assert freeldr_lookup(out, "freeldr.ini") is not None


def test_the_menu_is_afterglows_and_the_live_entry_is_the_default(world):
	menu = text(build(world), "freeldr.ini")
	assert "DefaultOS=LiveImg" in menu and "DefaultOS=Setup" not in menu
	assert "ReactOS (Afterglow) Setup (Text Mode)" in menu and "SelectedColor=Brown" in menu
	assert "Kernel=agntoskr.exe" in menu and "[LiveImg_Stock]" in menu


def test_the_answers_are_not_on_the_published_disc_and_the_shell_names_the_afterglow_style(world):
	unattend = text(build(world), "i386/unattend.inf")
	assert "UnattendSetupEnabled = no" in unattend and "[GuiRunOnce]" not in unattend.replace(";[GuiRunOnce]", "")
	assert 'CustomDefaultThemeFile = "%WINDIR%\\Resources\\Themes\\Afterglow\\afterglow.msstyles"' in unattend
	assert "x.msstyles" not in unattend


def test_the_disc_notice_credits_what_the_cabinet_carries(world):
	notice = text(build(world), "NOTICE.txt")
	assert "On this install disc" in notice and notice.count("On this install disc") == 1
	for phrase in (
		"Backwoods.jpg: CC-BY-NC-3.0",
		'Forum user "Angelus"',
		"Wine Gecko 2.40",
		"wine-mozilla-2.40-src.tar.bz2",
		licences.WINEVDM_COMMIT,
	):
		assert phrase in notice, phrase
	assert "\r\n" in notice and "\n" not in notice.replace("\r\n", "")  # Windows line ends, as the rest of the file


def test_a_written_published_disc_passes_the_release_check_and_the_install_cd_does_not(world):
	out = build(world)
	assert any("check_no_answers" in line for line in check_published_disc(out))
	install = world["work"] / "iso" / "test-install-cd.iso"
	build_iso(world["recipe"], world["work"], world["image"], install, install_cd=True)
	with pytest.raises(Exception, match="not the stock|install CD"):
		check_published_disc(install)


def test_setup_stops_copying_the_stock_wallpapers_the_image_removed(world):
	inf = text(build(world), "i386/reactos.inf")
	assert "Nebula.bmp" not in inf and "README.txt" not in inf
	assert "readme.txt=1" in inf and "calc.exe=2" in inf  # the other entries stay


def test_the_cabinet_holds_the_manifest_files_and_the_first_logon_files(world):
	listing = text(build(world), "i386/afterglow.inf")
	for name in ("afterglow.msstyles", "agmsgina.dll", "AGSETUP.CMD", "NOTICE.TXT", "CHANGES.TXT", "inside_cabinet.dll", "Dusk melody.wav"):
		assert name in listing, name
	assert "Afterglow" in listing and "Afterglow\\outside" in listing
	# Setup 0.4.16 makes a folder outside the system folder and copies nothing into it, so no cabinet folder names one.
	assert '"\\Sounds"' not in listing
	assert "freeldr.ini" not in listing.lower()  # a root file the cabinet cannot hold


def test_the_live_environment_is_dressed_and_blue_sys_is_the_afterglow_file_in_both_places(world):
	out = build(world)
	patched = PATCHED["ReactOS/system32/drivers/blue.sys"][0]
	for name in patch_textmode.DISC_PATHS:
		assert read_disc_file(out, name) == patched
	assert read_disc_file(out, "reactos/system32/msgina.dll") == PATCHED["ReactOS/system32/msgina.dll"][0]
	assert "Afterglow\\afterglow.msstyles" in text(out, "reactos/unattend.inf")
	assert "AfterglowLive" in text(out, "reactos/inf/syssetup.inf")
	assert freeldr_lookup(out, "reactos/Web/Wallpaper/Dusk.bmp") is not None
	assert freeldr_lookup(out, "reactos/Web/Wallpaper/Nebula.bmp") is None


def test_the_text_mode_file_is_written_once_by_one_code_path(world, tmp_path):
	tree, assembly = assembled(world, tmp_path)
	replaced = assembly.live.replaced
	assert sorted(name for name in replaced if name.endswith("blue.sys")) == sorted(patch_textmode.DISC_PATHS)
	assert assembly.textmode and not hasattr(iso_module, "patch_blue")
	assert (tree / patch_textmode.DISC_PATHS[0]).stat().st_ino != (tree / patch_textmode.DISC_PATHS[1]).stat().st_ino


def test_a_recipe_without_the_text_mode_patch_keeps_the_stock_blue_sys(world, tmp_path, monkeypatch, fat):
	tmp = tmp_path / "second"
	tmp.mkdir()
	patched = {path: value for path, value in PATCHED.items() if not path.endswith("blue.sys")}
	other = tmp_path / "image2.img"
	from conftest import make_fat_image

	disk = make_fat_image(other)
	make_image(world["recipe"], disk, tmp, patched=patched)
	tree = tmp_path / "tree2"
	stock_tree(world["iso"], tree)
	manifest = load_image_manifest(world["recipe"], other)
	assembly = assemble_tree(tree, world["recipe"], manifest, disk.read, other, tmp)
	assert not assembly.textmode
	stock = PATCHED["ReactOS/system32/drivers/blue.sys"][1]
	assert all((tree / name).read_bytes() == stock for name in patch_textmode.DISC_PATHS)


def test_changes_txt_lists_every_disc_edit_and_the_cabinet(world):
	changes = text(build(world), "CHANGES.txt")
	assert "6. Disc changes (the remastered install disc)" in changes
	for phrase in (
		"i386/afterglow.cab",
		"agreg.inf",
		"CustomDefaultThemeFile",
		"agntoskr.exe",
		"blue.sys",
		"Nebula.bmp, README.txt",
		"AGSETUP.CMD",
	):
		assert phrase in changes, phrase
	assert changes.isascii() and "\r\n" in changes


def test_the_written_disc_names_stay_exact_and_the_official_disc_is_only_read(world):
	before = world["iso"].read_bytes()
	out = build(world)
	assert world["iso"].read_bytes() == before
	names = read_primary_tree(out)
	assert "Profiles/Default User/ntuser.dat" in names and freeldr_lookup(out, "reactos/system32/config/system") is not None


def test_no_tree_is_left_behind(world):
	build(world)
	assert list((world["work"] / "scratch").iterdir()) == []


# --- the install CD ---


def test_the_install_cd_differs_in_exactly_the_answer_files(world, tmp_path):
	published, _ = assembled(world, tmp_path)
	install, assembly = assembled(world, tmp_path, install=True)
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]
	answers = (install / "i386" / "unattend.inf").read_text()
	assert "UnattendSetupEnabled = yes" in answers
	assert answers.count("CustomDefaultThemeFile") == 1 and "Afterglow\\afterglow.msstyles" in answers  # the same [Shell] style line
	assert "DefaultOS=Setup" in (install / "freeldr.ini").read_text()
	assert "/NODEBUG" in (install / "i386" / "txtsetup.sif").read_text()
	assert "Cabinet = afterglow.cab" in (install / "i386" / "txtsetup.sif").read_text()
	check_no_answers(published)
	with pytest.raises(Exception, match="not the stock|install CD"):
		check_no_answers(install)
	assert assembly.theme


def test_the_install_cd_is_written_in_the_work_folder_only(world):
	with pytest.raises(IsoError, match="work folder"):
		build(world, install_cd=True)
	out = world["work"] / "iso" / "test-install-cd.iso"
	build_iso(world["recipe"], world["work"], world["image"], out, install_cd=True)
	assert "UnattendSetupEnabled = yes" in text(out, "i386/unattend.inf") and "DefaultOS=Setup" in text(out, "freeldr.ini")
	assert "reactos/system32/agntoskr.exe" in read_primary_tree(out)


def test_a_stock_theme_changes_neither_disc(world, tmp_path):
	change_recipe(world, "setup_theme", "stock")
	tree, assembly = assembled(world, tmp_path)
	assert not assembly.theme and "x.msstyles" in (tree / "i386" / "unattend.inf").read_text()
	assert "Afterglow" not in install_answers(world["recipe"], assembly.theme).decode()


def test_the_live_wallpapers_can_be_left_stock(world, tmp_path):
	change_recipe(world, "live_wallpapers", False)
	tree, assembly = assembled(world, tmp_path)
	assert (tree / "reactos/Web/Wallpaper/Nebula.bmp").is_file() and not (tree / "reactos/Web/Wallpaper/Dusk.bmp").exists()
	assert assembly.live.wallpapers == []


# --- reproducible ---


def test_two_runs_on_the_same_inputs_give_the_same_bytes(world):
	first, second = build(world, "one.iso"), build(world, "two.iso")
	assert first.read_bytes() == second.read_bytes()
	one = world["work"] / "iso" / "one.iso"
	two = world["work"] / "iso" / "two.iso"
	build_iso(world["recipe"], world["work"], world["image"], one, install_cd=True)
	build_iso(world["recipe"], world["work"], world["image"], two, install_cd=True)
	assert one.read_bytes() == two.read_bytes() and one.read_bytes() != first.read_bytes()


def test_a_tree_assembled_on_another_filesystem_gives_the_same_bytes(world):
	first = build(world, "one.iso")
	shm = Path("/dev/shm")
	scratch = Path(tempfile.mkdtemp(dir=shm if shm.is_dir() else world["tmp"]))
	try:
		second = build(world, "two.iso", scratch_dir=scratch)
	finally:
		shutil.rmtree(scratch, ignore_errors=True)
	assert first.read_bytes() == second.read_bytes()


def test_the_epoch_is_the_only_clock(world, monkeypatch):
	first = build(world, "one.iso")
	monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
	assert build(world, "two.iso").read_bytes() != first.read_bytes()


def test_the_nonce_follows_the_inputs(world):
	manifest = load_image_manifest(world["recipe"], world["image"])
	assert nonce_for(world["recipe"], manifest) == nonce_for(world["recipe"], manifest)
	assert len(nonce_for(world["recipe"], manifest)) == 16


# --- refusals ---


def test_a_missing_manifest_is_refused(world):
	manifest = world["image"].with_name(world["image"].name + ".payload.json")
	manifest.unlink()
	with pytest.raises(IsoError, match="rl image"):
		build(world)


def test_a_manifest_for_another_recipe_or_lock_is_refused(world):
	path = world["image"].with_name(world["image"].name + ".payload.json")
	document = json.loads(path.read_text())
	other = {**document, "recipe": {**document["recipe"], "sha256": "1" * 64}}
	path.write_text(json.dumps(other))
	with pytest.raises(IsoError, match="another recipe"):
		build(world)
	path.write_text(json.dumps({**document, "lock": {"sha256": "2" * 64}}))
	with pytest.raises(IsoError, match="another lock"):
		build(world)


def test_a_trimmed_image_is_refused_until_the_disc_carries_a_trim(world, tmp_path, fat):
	scratch = tmp_path / "trimscratch"
	scratch.mkdir()
	make_image(world["recipe"], fat, scratch, extra_removals=("ReactOS/system32/mspaint.exe",))
	with pytest.raises(IsoError, match="trim"):
		build(world)


def test_a_disagreeing_changes_file_is_refused(world, monkeypatch):
	monkeypatch.setattr(iso_module, "check_changes", lambda manifest, changes: ["CHANGES.txt lists x, which the manifest does not hold"])
	with pytest.raises(IsoError, match="disagrees"):
		build(world)


def test_a_wrong_iso_is_refused(world, tmp_path):
	other = tmp_path / "other.iso"
	other.write_bytes(b"x")
	with pytest.raises(FetchError, match="pinned ISO"):
		build(world, official_iso=other)


def test_the_output_may_not_be_the_official_iso(world):
	with pytest.raises(IsoError, match="official"):
		build_iso(world["recipe"], world["work"], world["image"], world["iso"])


def test_an_image_without_the_notices_is_refused(world, tmp_path):
	disk = FatImage(world["image"])
	assert disk.delete_file("NOTICE.txt")
	with pytest.raises(IsoError, match="rl image"):
		build(world)


def test_a_disc_file_that_is_not_the_stock_one_stops_the_build(world, tmp_path):
	tree = tmp_path / "bad"
	stock_tree(world["iso"], tree)
	(tree / "i386" / "reactos.inf").write_bytes(b"changed")
	manifest = load_image_manifest(world["recipe"], world["image"])
	scratch = tmp_path / "badscratch"
	scratch.mkdir()
	with pytest.raises(Exception, match="not the file ReactOS"):
		assemble_tree(tree, world["recipe"], manifest, FatImage(world["image"]).read, world["image"], scratch)
	remove_tree(tree)


def test_a_manifest_file_whose_bytes_changed_is_refused(world, tmp_path):
	disk = FatImage(world["image"])
	from assembly_fixtures import put

	put(disk, tmp_path, "ReactOS/system32/agmsgina.dll", b"tampered")
	with pytest.raises(Exception, match="SHA-256|cannot go"):
		build(world)


def test_the_fixtures_agree_with_each_other():
	assert sha(KERNEL) and len(STOCK_WALLPAPERS) == 2 and "ReactOS/system32/agmsgina.dll" in ADDED
