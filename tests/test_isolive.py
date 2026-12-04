# Tests for dressing the live environment: the guarded text edits, the manifest-driven file replacement (with hard links), the wallpaper
# folder, the shortcuts and the checks that keep the answers off the published disc.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import os

import pytest
from iso_fixtures import stock_sums as base_stock_sums
from live_fixtures import (
	ADDED,
	MISSING_SHORTCUT,
	PATCHED,
	REG,
	SHORTCUT,
	SOUND_SHORTCUT,
	SYSSETUP,
	UNATTEND,
	make_live_tree,
	make_manifest,
	make_recipe,
	sha,
	stock_constants,
)

from reactos_liminal import isolive, isotree
from reactos_liminal.isobuild import IsoBuildError
from reactos_liminal.isolive import apply_live, edit_live_unattend, edit_syssetup
from reactos_liminal.isotree import apply_install, apply_menu, changed_files, check_no_answers
from reactos_liminal.lnk import read_lnk


@pytest.fixture(autouse=True)
def synthetic_stock(monkeypatch):
	monkeypatch.setattr(isotree, "STOCK_SUMS", base_stock_sums())
	for name, value in stock_constants().items():
		monkeypatch.setattr(isolive, name, value)


@pytest.fixture
def tree(tmp_path):
	return make_live_tree(tmp_path)


def run(tree, recipe=None, manifest=None, **options):
	manifest, contents = manifest or make_manifest()
	return apply_live(tree, manifest, contents.__getitem__, recipe or make_recipe(), reg_texts=REG, **options)


def snapshot(tree):
	return {path.relative_to(tree).as_posix(): path.read_bytes() for path in sorted(tree.rglob("*")) if path.is_file()}


# --- the style ---


def test_the_style_line_is_the_only_change_to_the_live_unattend_file():
	edited = edit_live_unattend(UNATTEND)
	assert b"Afterglow\\afterglow.msstyles" in edited and b"Lautus" not in edited
	assert edited.splitlines(keepends=True)[:-1] == UNATTEND.splitlines(keepends=True)[:-1]
	assert edited[: edited.index(b"[Shell]")] == UNATTEND[: UNATTEND.index(b"[Shell]")]  # `[Unattend]` is byte for byte stock
	assert edit_live_unattend(edited) == edited


def test_the_live_unattend_file_must_be_the_stock_one():
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		edit_live_unattend(UNATTEND.replace(b"= no", b"= yes"))
	twice = UNATTEND + b"[Shell]\r\nCustomDefaultThemeFile = x\r\n"
	with pytest.raises(IsoBuildError):
		edit_live_unattend(twice)


def test_the_style_files_are_added_to_the_live_tree(tree):
	run(tree)
	assert (tree / "reactos/Resources/Themes/Afterglow/afterglow.msstyles").read_bytes() == ADDED[
		"ReactOS/Resources/Themes/Afterglow/afterglow.msstyles"
	]
	assert (tree / "reactos/Resources/Themes/Afterglow/afterglow.png").is_file()
	assert (tree / "reactos/Resources/Themes/Lautus/lautus.msstyles").read_bytes() == b"lautus"  # the stock styles stay
	assert b"Afterglow\\afterglow.msstyles" in (tree / "reactos/unattend.inf").read_bytes()


# --- the registry ---


def test_syssetup_gets_one_addreg_line_and_one_generated_section():
	section = '[AfterglowLive]\r\nHKLM,"Software\\T","A",0x00000000,"1"\r\n'
	edited = edit_syssetup(SYSSETUP, section)
	assert edited.count(b"AddReg = AfterglowLive") == 1
	phase2 = edited[edited.index(b"[RegistrationPhase2]") : edited.index(b"[OleControlDlls]")]
	assert phase2.splitlines()[-2] == b"AddReg = AfterglowLive" or b"AddReg = AfterglowLive" in phase2
	assert edited.endswith(section.encode())
	assert edited.startswith(SYSSETUP.split(b"[RegistrationPhase2]")[0])
	assert edit_syssetup(edited, section) == edited  # the second run starts from the stock bytes again
	assert edit_syssetup(edited, section.replace('"1"', '"2"')).endswith(b'"2"\r\n')


def test_syssetup_is_refused_when_it_is_not_stock_or_the_section_is_not_found_once():
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		edit_syssetup(SYSSETUP + b"; changed\r\n", "[AfterglowLive]\r\n")
	doubled = SYSSETUP + b"[RegistrationPhase2]\r\n"
	with pytest.raises(IsoBuildError, match="not the file"):
		edit_syssetup(doubled, "[AfterglowLive]\r\n")


def test_the_once_only_rule_refuses_a_stock_file_with_two_phase2_sections(monkeypatch):
	doubled = SYSSETUP + b"\r\n[RegistrationPhase2]\r\nAddReg=Other\r\n"
	monkeypatch.setattr(isolive, "LIVE_STOCK_SUMS", {**isolive.LIVE_STOCK_SUMS, isolive.SYSSETUP: sha(doubled)})
	with pytest.raises(IsoBuildError, match="expected one section"):
		edit_syssetup(doubled, "[AfterglowLive]\r\n")


def test_the_registry_comes_from_the_recipes_files_less_the_excluded_ones(tree):
	report = run(tree)
	text = (tree / "reactos/inf/syssetup.inf").read_text()
	assert "[AfterglowLive]" in text and "ScreenSaveActive" in text and "GinaDLL" in text
	assert "ac97" not in text and "VEN_8086" not in text
	assert '"%10%\\Web\\Wallpaper\\Dusk.bmp"' in text
	assert "ac97-preinstall" not in report.registry_files and report.registry_values == 3


def test_a_recipes_own_exclude_list_replaces_the_default(tree):
	run(tree, make_recipe(exclude_reg=["quiet"]))
	text = (tree / "reactos/inf/syssetup.inf").read_text()
	assert "ScreenSaveActive" not in text and "VEN_8086" in text


def test_a_registry_value_an_inf_cannot_say_stops_the_build_before_any_write(tree):
	before = snapshot(tree)
	manifest, contents = make_manifest()
	with pytest.raises(IsoBuildError, match="deleting a key"):
		apply_live(tree, manifest, contents.__getitem__, make_recipe(), reg_texts={"x": "[-HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"})
	assert snapshot(tree) == before


def test_a_logon_dll_the_disc_lacks_is_refused(tree):
	manifest, contents = make_manifest(added={k: v for k, v in ADDED.items() if "agmsgina" not in k})
	with pytest.raises(IsoBuildError, match="agmsgina.dll, which is not on the disc"):
		apply_live(tree, manifest, contents.__getitem__, make_recipe(), reg_texts=REG)


# --- the patched files ---


def test_patched_files_replace_the_stock_ones_in_place(tree):
	report = run(tree)
	for image_path, (patched, _) in PATCHED.items():
		disc = isolive.disc_path(image_path)
		if (tree / disc).exists():
			assert (tree / disc).read_bytes() == patched
	assert "reactos/system32/msgina.dll" in report.replaced and "reactos/explorer.exe" in report.replaced
	assert report.in_cabinet == ["ReactOS/system32/inside_cabinet.dll"]  # not loose on the disc, so left to the cabinet
	assert (tree / "i386/system32/drivers/blue.sys").read_bytes() == PATCHED["ReactOS/system32/drivers/blue.sys"][0]


def test_a_disc_file_that_is_not_the_stock_one_is_refused_and_named(tree):
	(tree / "reactos/system32/msgina.dll").write_bytes(b"something else")
	(tree / "reactos/explorer.exe").write_bytes(b"also different")
	before = snapshot(tree)
	with pytest.raises(IsoBuildError) as caught:
		run(tree)
	assert "reactos/system32/msgina.dll" in str(caught.value) and "reactos/explorer.exe" in str(caught.value)
	assert "blue.sys" not in str(caught.value)
	assert snapshot(tree) == before  # nothing was written


def test_manifest_bytes_that_disagree_with_their_sum_are_refused(tree):
	manifest, contents = make_manifest()
	contents["ReactOS/explorer.exe"] = b"not what the manifest hashed"
	with pytest.raises(IsoBuildError, match="do not match the manifest"):
		apply_live(tree, manifest, contents.__getitem__, make_recipe(), reg_texts=REG)


def test_a_hard_linked_file_is_never_written_through(tree, tmp_path):
	"""On the official disc `blue.sys` is one file under two names (and `ntoskrnl.exe` too); the other name must keep its bytes."""
	outside = tmp_path / "outside-link.sys"
	os.link(tree / "reactos/system32/drivers/blue.sys", outside)
	os.link(tree / "i386/system32/drivers/blue.sys", tmp_path / "second-outside.sys")
	assert os.stat(outside).st_nlink >= 2
	run(tree)
	assert outside.read_bytes() == PATCHED["ReactOS/system32/drivers/blue.sys"][1]  # the stock inode is untouched
	assert (tmp_path / "second-outside.sys").read_bytes() == PATCHED["ReactOS/system32/drivers/blue.sys"][1]
	assert (tree / "reactos/system32/drivers/blue.sys").read_bytes() == PATCHED["ReactOS/system32/drivers/blue.sys"][0]
	assert os.stat(tree / "reactos/system32/drivers/blue.sys").st_ino != os.stat(outside).st_ino


def test_the_two_names_of_one_hard_linked_file_are_both_replaced(tmp_path):
	tree = make_live_tree(tmp_path)
	(tree / "i386/system32/drivers/blue.sys").unlink()
	os.link(tree / "reactos/system32/drivers/blue.sys", tree / "i386/system32/drivers/blue.sys")
	run(tree)
	new = PATCHED["ReactOS/system32/drivers/blue.sys"][0]
	assert (tree / "i386/system32/drivers/blue.sys").read_bytes() == new and (
		tree / "reactos/system32/drivers/blue.sys"
	).read_bytes() == new


def test_a_second_run_leaves_every_byte_as_it_was(tree):
	run(tree)
	first = snapshot(tree)
	report = run(tree)
	assert snapshot(tree) == first
	assert report.replaced == [] and report.added == [] and report.edited == []


def test_a_new_registry_replaces_the_old_one_on_a_rerun(tree):
	run(tree)
	run(tree, make_recipe(exclude_reg=["quiet", "ac97-preinstall"]))
	text = (tree / "reactos/inf/syssetup.inf").read_text()
	assert text.count("[AfterglowLive]") == 1 and "ScreenSaveActive" not in text


# --- the wallpapers ---


def test_the_wallpaper_folder_holds_the_scenes_and_nothing_else(tree):
	report = run(tree)
	folder = tree / "reactos/Web/Wallpaper"
	assert sorted(path.name for path in folder.iterdir()) == ["Dusk Light.bmp", "Dusk.bmp"]
	assert sorted(report.wallpapers_removed) == ["reactos/Web/Wallpaper/Nebula.bmp", "reactos/Web/Wallpaper/README.txt"]


def test_the_wallpaper_folder_is_left_alone_when_the_manifest_has_no_scenes(tree):
	added = {k: v for k, v in ADDED.items() if "Wallpaper" not in k}
	run(tree, manifest=make_manifest(added=added))
	assert (tree / "reactos/Web/Wallpaper/Nebula.bmp").read_bytes() == b"stock nebula"


# --- the shortcuts ---


def test_shortcuts_are_written_for_what_is_on_the_disc_and_the_stock_ones_stay(tree):
	report = run(tree, make_recipe([SHORTCUT, SOUND_SHORTCUT, MISSING_SHORTCUT]))
	link = tree / "Profiles/All Users/Desktop/Command shell.lnk"
	assert read_lnk(link.read_bytes()).target == "C:\\ReactOS\\explorer.exe"
	assert (tree / "Profiles/All Users/Desktop/Install ReactOS.lnk").read_bytes() == b"stock install link"
	assert report.shortcuts == ["Profiles/All Users/Desktop/Command shell.lnk"]
	assert [item.split(" (")[0] for item in report.shortcuts_skipped] == ["Sound test", "Elsewhere"]


def test_a_programs_shortcut_is_written_to_the_start_menu_folder_and_not_the_desktop(tree):
	files = tree / "reactos/system32"
	files.mkdir(parents=True, exist_ok=True)
	menu = {**SHORTCUT, "name": "Shell in menu", "place": "programs", "folder": "Afterglow"}
	report = run(tree, make_recipe([menu]))
	link = tree / "Profiles/All Users/Start Menu/Programs/Afterglow/Shell in menu.lnk"
	assert read_lnk(link.read_bytes()).target == "C:\\ReactOS\\explorer.exe"
	assert not (tree / "Profiles/All Users/Desktop/Shell in menu.lnk").exists()
	assert report.shortcuts == ["Profiles/All Users/Start Menu/Programs/Afterglow/Shell in menu.lnk"]


# --- the answers stay off the disc ---


def test_the_live_unattend_section_must_stay_stock(tree):
	run(tree)
	check_no_answers(tree)
	path = tree / "reactos/unattend.inf"
	path.write_bytes(path.read_bytes().replace(b"UnattendSetupEnabled = no", b"UnattendSetupEnabled = yes"))
	with pytest.raises(IsoBuildError, match="reactos/unattend.inf has an \\[Unattend\\] section that is not the stock one"):
		check_no_answers(tree)
	path.write_bytes(edit_live_unattend(UNATTEND) + b"[GuiRunOnce]\r\ncmd.exe\r\n")
	with pytest.raises(IsoBuildError, match="GuiRunOnce"):
		check_no_answers(tree)


def test_a_tree_without_a_live_unattend_file_is_still_checked_as_before(tmp_path):
	from iso_fixtures import make_tree

	check_no_answers(make_tree(tmp_path))


def test_the_published_and_install_trees_still_differ_in_exactly_the_answer_files(tmp_path):
	published = make_live_tree(tmp_path / "a")
	run(published)
	apply_menu(published)
	install = make_live_tree(tmp_path / "b")
	run(install)
	apply_menu(install)
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]
	check_no_answers(published)
	with pytest.raises(IsoBuildError):
		check_no_answers(install)


def test_the_i386_answers_and_the_cabinet_are_never_touched(tree):
	before = snapshot(tree)
	run(tree)
	after = snapshot(tree)
	for name in ("i386/unattend.inf", "i386/reactos.cab", "i386/txtsetup.sif", "freeldr.ini"):
		assert after[name] == before[name]
