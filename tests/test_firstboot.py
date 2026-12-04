# Tests for the first-logon script: the generated AGSETUP.CMD, its payload, the RunOnce text and the guards. No guest runs here.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import os
import re
from pathlib import Path

import pytest
from test_patch_boot import STOCK_MENU

from reactos_liminal import firstboot, image, isotree, patch_boot, settings
from reactos_liminal.cabinet_payload import PayloadFile
from reactos_liminal.lnk import make_lnk, read_lnk
from reactos_liminal.payload import FileEntry, Manifest
from reactos_liminal.recipe import load

NONCE = "0123456789abcdef"
GOLDEN = Path(__file__).parent / "golden" / "agsetup.cmd"


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


@pytest.fixture
def stock_menu(monkeypatch):
	"""The synthetic stock menu stands in for the captured one, whose text is not in the repository."""
	monkeypatch.setitem(firstboot.STOCK_MENUS, "unattended", (sha(STOCK_MENU), sha(patch_boot.afterglow_menu(STOCK_MENU))))
	return {"unattended": STOCK_MENU}


@pytest.fixture
def recipe(base_recipe_path):
	return load(base_recipe_path)


def build(recipe, stock_menu=None, **kwargs):
	return firstboot.build_agsetup(recipe, None, NONCE, stock_menus=stock_menu, **kwargs)


def test_the_script_matches_the_golden_file(recipe, stock_menu):
	text = build(recipe, stock_menu).script
	if os.environ.get("RL_UPDATE_GOLDEN") == "1":
		GOLDEN.write_bytes(text.encode("ascii"))
	assert text.encode("ascii") == GOLDEN.read_bytes()


def test_the_script_is_stable_crlf_ascii_with_the_header(recipe, stock_menu):
	first, second = build(recipe, stock_menu), build(recipe, stock_menu)
	assert first.payload == second.payload
	script = next(entry for entry in first.payload if entry.name == "AGSETUP.CMD").data
	assert b"\r\n" in script and b"\n" not in script.replace(b"\r\n", b"")
	script.decode("ascii")
	assert b"SPDX-License-Identifier: Apache-2.0 OR MIT" in script[:1200]
	assert b"@" not in script.replace(b"@echo", b"")


def test_the_run_once_text_goes_through_agreg_inf(recipe):
	command = build(recipe).run_once_command
	inf = isotree.agreg_inf(command).decode()
	assert 'AfterglowSetup",0x00000000,"cmd /c %%SystemRoot%%\\Afterglow\\AGSETUP.CMD"' in inf
	assert "[AddReg]" in inf and inf.count("HKLM,") == 1
	assert firstboot.RUN_ONCE_COMMAND == "cmd /c %SystemRoot%\\Afterglow\\AGSETUP.CMD"


def test_the_registry_files_are_the_settings_files_minus_the_exclusions(recipe):
	recipe.data["settings"]["reg_files"] = [
		"display",
		"quiet",
		"ac97-preinstall",
		"ac97-record-mic",
		"ac97-volume-control",
		"regional-canada",
	]
	every = settings.settings_files(recipe)
	assert {"ac97-preinstall", "ac97-record-mic", "ac97-volume-control"} <= set(every)
	assert list(firstboot.reg_file_names(recipe)) == [name for name in every if name not in ("ac97-preinstall", "ac97-record-mic")]
	recipe.data["iso"]["exclude_reg"] = []
	assert list(firstboot.reg_file_names(recipe)) == list(every)
	recipe.data["iso"]["exclude_reg"] = ["display"]
	assert "display" not in firstboot.reg_file_names(recipe)


def test_each_registry_file_in_the_cabinet_is_the_settings_text(recipe):
	files = build(recipe)
	by_name = {entry.name: entry.data for entry in files.payload}
	wanted = firstboot.reg_file_names(recipe)
	expected = {
		f"reg:{settings.cd_file_name(index, name)}": text
		for index, (name, text) in enumerate(settings.settings_files(recipe).items(), 1)
		if name in wanted
	}
	reg_actions = [action for action in files.actions if action.startswith("reg:")]
	assert reg_actions == list(expected)
	for action, text in expected.items():
		assert by_name[action[4:]] == text.replace("\n", "\r\n").encode()
	assert "display" in wanted and "ac97-preinstall" not in wanted


def test_the_host_parser_accepts_the_script_log_and_refuses_a_bad_one(recipe, stock_menu):
	files = build(recipe, stock_menu)
	lines = [f"agsetup: start {NONCE}", *(f"agsetup: status {action} {NONCE} 0" for action in files.actions), f"agsetup: done {NONCE}"]
	assert firstboot.check_report("\n".join(lines), NONCE, files.actions) == []
	assert firstboot.check_report("\n".join(lines).replace("status pagefile", "status pagefile x"), NONCE, files.actions)
	failed = [line.replace(f"{files.actions[0]} {NONCE} 0", f"{files.actions[0]} {NONCE} 1") for line in lines]
	assert any("errorlevel 1" in problem for problem in firstboot.check_report("\n".join(failed), NONCE, files.actions))
	assert firstboot.check_report("\n".join(lines[:-1]), NONCE, files.actions) == ["the script did not report done"]
	other = [line.replace(NONCE, "ffffffffffffffff") for line in lines]
	assert firstboot.check_report("\n".join(other), NONCE, files.actions)
	# the settings run's own prefix is not this script's
	assert firstboot.check_report("\n".join(line.replace("agsetup:", "apply:") for line in lines), NONCE, files.actions)


def test_every_action_reports_in_the_script_with_the_nonce(recipe, stock_menu):
	files = build(recipe, stock_menu)
	for action in files.actions:
		assert f"echo agsetup: status {action} {NONCE} 0 >> %LOG%" in files.script
		assert f"echo agsetup: status {action} {NONCE} 1 >> %LOG%" in files.script or action == "freeldr"
	assert f"echo agsetup: status freeldr {NONCE} 1 >> %LOG%" in files.script
	assert f"echo agsetup: start {NONCE} >> %LOG%" in files.script and f"echo agsetup: done {NONCE} >> %LOG%" in files.script


def test_the_script_is_idempotent_and_logs_to_the_disk(recipe):
	script = build(recipe).script
	assert "if exist C:\\Afterglow\\agsetup.done (" in script and "if exist C:\\Afterglow\\agsetup.lck (" in script
	assert script.count(f"echo agsetup: duplicate {NONCE} >> %LOG%") == 2
	assert "set LOG=C:\\Afterglow\\agsetup.log" in script and ">> COM1" not in script
	assert script.index("del C:\\Afterglow\\agsetup.lck") < script.index("agsetup: done")
	assert f"echo {NONCE} > C:\\Afterglow\\agsetup.done" in script


def test_a_serial_build_repeats_every_report_line_on_com1_and_a_plain_one_does_not(recipe):
	plain = build(recipe).script
	serial = build(recipe, serial=True).script
	reported = [line for line in plain.splitlines() if "echo agsetup: " in line and line.endswith(">> %LOG%")]
	assert reported and serial.count(">> COM1") == len(reported)
	assert [line for line in serial.splitlines() if ">> COM1" not in line] == plain.splitlines()


def test_the_locale_guard_reads_both_locale_keys_and_wraps_regional_canada(recipe):
	assert "regional-canada" in recipe.section("settings", "reg_files")
	script = build(recipe).script
	assert 'reg query "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Nls\\Locale" /ve > C:\\Afterglow\\locale.txt' in script
	assert 'reg query "HKCU\\Control Panel\\International" /v Locale >> C:\\Afterglow\\locale.txt' in script
	assert 'find "0409" C:\\Afterglow\\locale.txt > nul' in script and 'find "1009" C:\\Afterglow\\locale.txt > nul' in script
	canada = next(action for action in build(recipe).actions if action.startswith("reg:") and "REGIO" in action)
	section = script.split(f"skip {canada} ", 1)[1].split(") else (", 1)[0]
	assert "the locale is not 0409 or 1009" in section or "if not defined LOCALE_OK" in script
	assert f"if not defined LOCALE_OK echo agsetup: skip {canada} the locale is not 0409 or 1009 >> %LOG%" in script
	# a recipe without the file has no probe
	recipe.data["settings"]["reg_files"] = ["display"]
	assert "locale.txt" not in build(recipe).script


def test_a_file_tied_to_the_install_folder_is_skipped_when_the_folder_differs(recipe, tmp_path):
	recipe.data["settings"]["wallpaper"] = "C:\\ReactOS\\Web\\Wallpaper\\X.bmp"
	script = build(recipe).script
	appearance = next(action for action in build(recipe).actions if "APPEA" in action)
	assert f"if not defined ROOTOK echo agsetup: skip {appearance} the system folder is not C:\\ReactOS >> %LOG%" in script
	display = next(action for action in build(recipe).actions if "DISPL" in action)
	assert f"skip {display} " not in script
	assert 'if /i "%SystemRoot%"=="C:\\ReactOS" set ROOTOK=1' in script


def test_the_page_file_is_set_as_the_settings_run_sets_it(recipe):
	script = build(recipe).script
	assert '/d "C:\\pagefile.sys 64 64" /f >> %LOG%' in script
	assert "pagefile" in build(recipe).actions
	apply = settings.apply_script("64 64", NONCE)
	assert 'reg add "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Memory Management" /v PagingFiles' in apply
	assert 'reg add "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Memory Management" /v PagingFiles' in script


def test_shortcuts_go_into_the_cabinet_as_links_and_are_copied_to_the_profile_desktop(recipe):
	assert recipe.data["shortcuts"]
	shortcut = recipe.data["shortcuts"][0]
	shortcut["place"], shortcut["folder"] = "desktop", ""
	files = build(recipe)
	link = next(entry for entry in files.payload if entry.name == "LNK01.LNK")
	assert link.directory == "Afterglow\\lnk"
	assert read_lnk(link.data).target == shortcut["target"]
	assert link.data == make_lnk(
		shortcut["target"],
		shortcut["arguments"],
		shortcut["working_dir"],
		shortcut["description"],
		shortcut["show"],
		shortcut["icon"],
		shortcut["icon_index"],
	)
	assert f'copy /y "%AG%\\lnk\\LNK01.LNK" "%USERPROFILE%\\Desktop\\{shortcut["name"]}.lnk" > nul' in files.script
	assert "shortcut:LNK01.LNK" in files.actions
	assert 'if defined USERPROFILE if not exist "%USERPROFILE%\\Desktop" mkdir "%USERPROFILE%\\Desktop"' in files.script


def test_the_desktop_folder_matches_the_one_the_image_writes():
	assert firstboot.DESKTOP_ENTRY_DIR == image.DESKTOP
	assert firstboot.PROFILE_ENTRY_DIR == image.PROFILE


def test_a_programs_shortcut_is_copied_to_its_start_menu_folder_and_not_the_desktop(recipe):
	sound = next(shortcut for shortcut in recipe.data["shortcuts"] if shortcut["name"] == "Sound test")
	assert sound["place"] == "programs"
	script = build(recipe).script
	folder = "%USERPROFILE%\\Start Menu\\Programs\\Afterglow"
	assert f'if not exist "{folder}" mkdir "{folder}"' in script
	assert f'copy /y "%AG%\\lnk\\LNK01.LNK" "{folder}\\Sound test.lnk" > nul' in script
	assert "Desktop\\Sound test.lnk" not in script


def test_a_programs_shortcut_is_checked_against_the_manifest_at_its_menu_path(recipe):
	sound = next(shortcut for shortcut in recipe.data["shortcuts"] if shortcut["name"] == "Sound test")
	path = f"{firstboot.PROFILE_ENTRY_DIR}/Start Menu/Programs/Afterglow/Sound test.lnk"
	wrong = Manifest(1, {}, "", (FileEntry(path, "0" * 64, 1, "shortcut", {}),), (), {})
	with pytest.raises(firstboot.FirstBootError, match="differs"):
		firstboot.build_agsetup(recipe, wrong, NONCE)
	sound["folder"] = "Bad & folder"
	with pytest.raises(firstboot.FirstBootError, match="folder"):
		build(recipe)


def test_a_desktop_shortcut_is_still_copied_to_the_desktop(recipe):
	sound = next(shortcut for shortcut in recipe.data["shortcuts"] if shortcut["name"] == "Sound test")
	sound["place"], sound["folder"] = "desktop", ""
	script = build(recipe).script
	assert 'copy /y "%AG%\\lnk\\LNK01.LNK" "%USERPROFILE%\\Desktop\\Sound test.lnk" > nul' in script
	assert "Start Menu" not in script


def test_a_shortcut_that_differs_from_the_manifest_or_has_a_hostile_name_is_refused(recipe):
	shortcut = recipe.data["shortcuts"][0]
	shortcut["place"], shortcut["folder"] = "desktop", ""
	path = f"{firstboot.DESKTOP_ENTRY_DIR}/{shortcut['name']}.lnk"
	wrong = Manifest(1, {}, "", (FileEntry(path, "0" * 64, 1, "shortcut", {}),), (), {})
	with pytest.raises(firstboot.FirstBootError, match="differs"):
		firstboot.build_agsetup(recipe, wrong, NONCE)
	shortcut["name"] = "Bad & name"
	with pytest.raises(firstboot.FirstBootError, match="character"):
		build(recipe)


def test_stock_desktop_shortcuts_are_removed_from_the_user_and_all_users(recipe):
	recipe.data["settings"]["remove_desktop_shortcuts"] = ["Old"]
	script = build(recipe).script
	assert 'del /q "%USERPROFILE%\\Desktop\\Old.lnk"' in script and 'del /q "%ALLUSERSPROFILE%\\Desktop\\Old.lnk"' in script


def test_root_notices_are_copied_from_the_image_when_the_manifest_has_them(recipe):
	notice, changes = b"notice text\n", b"changes text\n"
	entries = tuple(
		FileEntry(name, sha(data), len(data), "generated", {}) for name, data in (("CHANGES.txt", changes), ("NOTICE.txt", notice))
	)
	manifest = Manifest(1, {}, "", entries, (), {})
	files = firstboot.build_agsetup(recipe, manifest, NONCE, read=lambda path: {"NOTICE.txt": notice, "CHANGES.txt": changes}[path])
	by_name = {entry.name: entry for entry in files.payload}
	assert by_name["NOTICE.TXT"].data == notice and by_name["NOTICE.TXT"].directory == "Afterglow"
	assert (
		'copy /y "%AG%\\NOTICE.TXT" C:\\NOTICE.txt > nul' in files.script
		and 'copy /y "%AG%\\CHANGES.TXT" C:\\CHANGES.txt > nul' in files.script
	)
	assert "notice:NOTICE.TXT" in files.actions and "notice:CHANGES.TXT" in files.actions
	with pytest.raises(firstboot.FirstBootError, match="SHA-256"):
		firstboot.build_agsetup(recipe, manifest, NONCE, read=lambda path: b"other")
	assert len(build(recipe).notes) == 3  # both notices and the boot menu are left out, with a note each


def test_files_for_folders_outside_the_system_folder_are_copied_at_the_first_logon(recipe):
	"""Setup 0.4.16 makes `C:\\Sounds` from a cabinet folder named `\\Sounds` and copies nothing into it (the first real install)."""
	outside = [
		PayloadFile("\\Sounds", "Dusk melody.wav", b"wav"),
		PayloadFile("\\LICENSES", "MIT.txt", b"mit"),
		PayloadFile("\\Program Files\\Internet Explorer", "iexplore.exe", b"mz"),
	]
	files = build(recipe, outside=outside)
	by_name = {entry.name: entry for entry in files.payload}
	assert by_name["Dusk melody.wav"].directory == "Afterglow\\outside" and by_name["Dusk melody.wav"].data == b"wav"
	assert 'if not exist "C:\\Sounds" mkdir "C:\\Sounds"' in files.script
	assert 'copy /y "%AG%\\outside\\Dusk melody.wav" "C:\\Sounds\\Dusk melody.wav" > nul' in files.script
	assert 'copy /y "%AG%\\outside\\iexplore.exe" "C:\\Program Files\\Internet Explorer\\iexplore.exe" > nul' in files.script
	assert [action for action in files.actions if action.startswith("outside:")] == ["outside:001", "outside:002", "outside:003"]
	for number in (1, 2, 3):
		assert f"status outside:{number:03d} {NONCE} 0" in files.script
	with pytest.raises(firstboot.FirstBootError, match="cannot carry"):
		build(recipe, outside=[PayloadFile("\\Sounds", "a&b.wav", b"x")])


def test_the_boot_menu_step_only_replaces_a_known_stock_menu(recipe, stock_menu):
	files = build(recipe, stock_menu)
	by_name = {entry.name: entry.data for entry in files.payload}
	assert by_name["FLS1.INI"] == STOCK_MENU and by_name["FLA1.INI"] == patch_boot.afterglow_menu(STOCK_MENU)
	assert "freeldr" in files.actions
	with pytest.raises(firstboot.FirstBootError, match="not a captured stock menu"):
		build(recipe, {"unattended": STOCK_MENU + b"x"})
	with pytest.raises(firstboot.FirstBootError, match="not a captured stock menu"):
		build(recipe, {"interactive": STOCK_MENU})
	assert "freeldr" not in build(recipe).actions


def test_the_real_pins_name_the_stock_and_result_menus():
	assert firstboot.STOCK_MENUS["unattended"] == (patch_boot.MENU_STOCK_SHA256[0], patch_boot.MENU_RESULT_SHA256)
	assert firstboot.STOCK_MENUS["setup"] == (patch_boot.MENU_SETUP_SHA256[0], patch_boot.MENU_RESULT_SHA256)


def test_the_file_setup_writes_is_a_stock_menu_with_the_same_afterglow_result(recipe, monkeypatch):
	"""A disc install leaves the debugger entry as the default; that file turns into the same Afterglow menu as the golden disk's."""
	written = patch_boot.setup_written_menu(STOCK_MENU)
	assert written != STOCK_MENU and b"DefaultOS=ReactOS_KdSerial" in written and b"TimeOut=0" in written
	assert patch_boot.afterglow_menu(written) == patch_boot.afterglow_menu(STOCK_MENU)
	monkeypatch.setitem(firstboot.STOCK_MENUS, "unattended", (sha(STOCK_MENU), sha(patch_boot.afterglow_menu(STOCK_MENU))))
	monkeypatch.setitem(firstboot.STOCK_MENUS, "setup", (sha(written), sha(patch_boot.afterglow_menu(STOCK_MENU))))
	files = build(recipe, {"unattended": STOCK_MENU, "setup": written})
	assert firstboot.freeldr_outcome(written, firstboot.menu_variants({"unattended": STOCK_MENU, "setup": written})) == "replace:setup"
	assert "freeldr" in files.actions and "FLS2.INI" in {entry.name for entry in files.payload}


def decide(files, installed, kernel_present=True, root_ok=True):
	"""The decision the script's own table makes for `installed`, with the files it compares by their cabinet bytes."""
	by_name = {entry.name: entry.data for entry in files.payload}
	table = firstboot.cmd_freeldr_table(files.script)
	for outcome, compared in table:
		if outcome == "path" and not root_ok:
			return outcome
		if outcome == "kernel" and not kernel_present:
			return outcome
		if outcome == "missing" and installed is None:
			return outcome
		if compared is not None and installed == by_name[compared]:
			return outcome
	return "unexpected"


def test_the_cmd_decisions_and_the_python_function_agree(recipe, stock_menu):
	files = build(recipe, stock_menu)
	table = firstboot.cmd_freeldr_table(files.script)
	assert table == [
		("path", None),
		("kernel", None),
		("missing", None),
		("already", "FLA1.INI"),
		("replace1", "FLS1.INI"),
		("unexpected", None),
	]
	variants = firstboot.menu_variants(stock_menu)
	afterglow = patch_boot.afterglow_menu(STOCK_MENU)
	cases = [
		(STOCK_MENU, {}),
		(afterglow, {}),
		(STOCK_MENU.replace(b"TimeOut=3", b"TimeOut=4"), {}),
		(b"", {}),
		(None, {}),
		(STOCK_MENU, {"kernel_present": False}),
		(STOCK_MENU, {"root_ok": False}),
		(None, {"kernel_present": False}),
	]
	for installed, flags in cases:
		wanted = firstboot.freeldr_outcome(installed, variants, **flags)
		got = decide(files, installed, **flags)
		assert got == wanted.replace("replace:unattended", "replace1")
	assert firstboot.freeldr_outcome(STOCK_MENU, variants) == "replace:unattended"
	assert firstboot.freeldr_outcome(STOCK_MENU.replace(b"TimeOut=3", b"TimeOut=4"), variants) == "unexpected"


def test_the_script_logs_each_boot_menu_outcome_with_the_text_the_function_names(recipe, stock_menu):
	script = build(recipe, stock_menu).script
	for outcome, message in firstboot.FREELDR_LOG.items():
		assert f'if "%FL%"=="{outcome}" echo agsetup: {message} >> %LOG%' in script
	assert "freeldr.ini unexpected" in script
	assert 'if not defined FL if not exist "%SystemRoot%\\system32\\agntoskr.exe" set FL=kernel' in script
	assert script.count("fc /b C:\\freeldr.ini") == 2
	assert "attrib -r -h -s C:\\freeldr.ini" in script and "attrib +h +s C:\\freeldr.ini" in script


def test_the_script_restarts_after_a_visible_message(recipe):
	script = build(recipe).script
	assert re.search(r"echo Afterglow is set up\. Restarting in 10 seconds", script)
	assert script.index("echo Afterglow is set up") < script.index("shutdown -r -t 10")


def test_the_manifest_section_names_the_nonce_log_marker_and_files(recipe, stock_menu):
	files = build(recipe, stock_menu)
	section = files.manifest_section
	assert section["nonce"] == NONCE and section["actions"] == files.actions and section["prefix"] == "agsetup"
	assert section["log"] == "C:/Afterglow/agsetup.log" and section["marker"] == "C:/Afterglow/agsetup.done"
	assert {item["name"] for item in section["files"]} == {entry.name for entry in files.payload}


def test_a_bad_nonce_is_refused(recipe):
	for bad in ("", "XYZ", "short", "G" * 16):
		with pytest.raises(firstboot.FirstBootError, match="nonce"):
			firstboot.build_agsetup(recipe, None, bad)
