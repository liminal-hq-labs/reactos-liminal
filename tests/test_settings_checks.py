# Tests for the guest protocol, the registry read-back after the guest run and the audit of a complete image. All synthetic: no QEMU.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import json
import shutil
import struct

import pytest
from hive_fixture import build_hive, expand, key

from reactos_liminal import settings
from reactos_liminal.audit import DEAD, OK, audit_for_recipe, expected_savers
from reactos_liminal.cli import main
from reactos_liminal.manifest import settings_summary
from reactos_liminal.recipe import load
from reactos_liminal.regcheck import (
	DEFAULT_HIVE,
	REG_DWORD,
	REG_MULTI_SZ,
	SOFTWARE_HIVE,
	SYSTEM_HIVE,
	USER_HIVE,
	locate,
	parse_reg,
)

needs_mtools = pytest.mark.skipif(shutil.which("mformat") is None, reason="needs mtools")
NONCE = "0123456789abcdef"
ACTIONS = ["reg:01_DISPL.REG", "reg:02_APPEA.REG", "pagefile"]


def good_report(nonce=NONCE, actions=ACTIONS, done=True):
	lines = [f"apply: start {nonce}"]
	lines += [f"apply: status {action.replace('reg:', 'reg:D:\\')} {nonce} 0" for action in actions]
	if done:
		lines.append(f"apply: done {nonce}")
	return "\r\n".join(lines) + "\r\n"


# The guest protocol.


def test_a_clean_report_passes():
	settings.check_guest_report(good_report(), NONCE, ACTIONS)


def test_a_regedit_failure_status_blocks():
	report = good_report().replace(f"01_DISPL.REG {NONCE} 0", f"01_DISPL.REG {NONCE} 1")
	with pytest.raises(settings.SettingsError, match=r"reg:01_DISPL.REG: errorlevel 1"):
		settings.check_guest_report(report, NONCE, ACTIONS)


def test_a_negative_errorlevel_blocks():
	report = good_report().replace(f"pagefile {NONCE} 0", f"pagefile {NONCE} -1")
	with pytest.raises(settings.SettingsError, match="pagefile: errorlevel -1"):
		settings.check_guest_report(report, NONCE, ACTIONS)


def test_a_missing_status_line_blocks():
	report = "\r\n".join(line for line in good_report().splitlines() if "02_APPEA" not in line)
	with pytest.raises(settings.SettingsError, match="reg:02_APPEA.REG: no status line"):
		settings.check_guest_report(report, NONCE, ACTIONS)


def test_a_wrong_nonce_blocks():
	report = good_report().replace(f"pagefile {NONCE}", "pagefile ffffffffffffffff")
	with pytest.raises(settings.SettingsError, match="carries nonce ffffffffffffffff"):
		settings.check_guest_report(report, NONCE, ACTIONS)
	with pytest.raises(settings.SettingsError, match="never reported its start"):
		settings.check_guest_report(good_report("ffffffffffffffff"), NONCE, ACTIONS)


def test_a_done_line_alone_is_not_enough():
	with pytest.raises(settings.SettingsError, match="no status line"):
		settings.check_guest_report(f"apply: start {NONCE}\napply: done {NONCE}\n", NONCE, ACTIONS)
	with pytest.raises(settings.SettingsError, match="did not report done"):
		settings.check_guest_report(good_report(done=False), NONCE, ACTIONS)
	with pytest.raises(settings.SettingsError, match="done with nonce"):
		settings.check_guest_report(good_report().replace(f"done {NONCE}", "done 1111"), NONCE, ACTIONS)


def test_an_action_nobody_asked_for_blocks():
	report = good_report() + f"apply: status reg:D:\\99_EXTRA.REG {NONCE} 0\r\n"
	with pytest.raises(settings.SettingsError, match="not an action of this run"):
		settings.check_guest_report(report, NONCE, ACTIONS)


def test_the_script_names_every_action_and_writes_done_last():
	script = settings.apply_script("64 64", NONCE)
	assert script.count("echo apply: status") == 6  # the three outcomes for the registry files and for the page file
	assert "if not defined FAILED echo apply: done" in script
	assert script.rindex("apply: done") > script.rindex("echo apply: status")
	assert "RLAPPLY.LCK" in script  # exactly once per build, even when the Run box command is sent twice


class StubVm:
	def __init__(self, tmp_path, report, takes_on_try=1):
		self.serial_path = tmp_path / "serial.txt"
		self.directory = tmp_path
		self.exit_record = None
		self.report = report
		self.sent = 0
		self.takes_on_try = takes_on_try

	def start(self, spec):
		self.serial_path.write_text("")

	def run_dialog(self, command):
		self.sent += 1
		if self.sent == self.takes_on_try:
			self.serial_path.write_text(self.report)

	def wait_exit(self, timeout):
		return True

	def fresh_run(self):
		return self

	def discard(self):
		pass

	def stop(self):
		pass


class Spec:
	accel = "kvm"


def test_the_run_box_is_sent_again_until_the_script_reports(tmp_path, monkeypatch):
	monkeypatch.setattr(settings.time, "sleep", lambda seconds: None)
	vm = StubVm(tmp_path, good_report(), takes_on_try=3)
	settings.apply_in_guest(vm, Spec(), NONCE, ACTIONS)
	assert vm.sent == 3


def test_a_guest_run_with_a_failed_action_raises(tmp_path, monkeypatch):
	monkeypatch.setattr(settings.time, "sleep", lambda seconds: None)
	vm = StubVm(tmp_path, good_report().replace(f"pagefile {NONCE} 0", f"pagefile {NONCE} 1"))
	with pytest.raises(settings.SettingsError, match="pagefile: errorlevel 1"):
		settings.apply_in_guest(vm, Spec(), NONCE, ACTIONS)


# Reading `.reg` text.


def test_parse_reg_reads_strings_numbers_binary_and_continuations():
	text = (
		"Windows Registry Editor Version 5.00\n\n; a comment\n[HKEY_CURRENT_USER\\Control Panel\\Desktop]\n"
		'"Wallpaper"="C:\\\\Web\\\\Dusk.bmp"\n"Say"="a \\"quote\\""\n@="default"\n"Number"=dword:0000000a\n'
		'"Bytes"=hex:01,02,\\\n  03\n"Multi"=hex(7):61,00,00,00,00,00\n"Gone"=-\n\n[-HKEY_CURRENT_USER\\Removed]\n"X"="y"\n'
	)
	found = {(item.name): item for item in parse_reg(text)}
	assert found["Wallpaper"].data == "C:\\Web\\Dusk.bmp\0".encode("utf-16-le")
	assert found["Say"].data == 'a "quote"\0'.encode("utf-16-le")
	assert found[""].key == "HKEY_CURRENT_USER\\Control Panel\\Desktop"
	assert found["Number"].kind == REG_DWORD and found["Number"].data == struct.pack("<I", 10)
	assert found["Bytes"].data == b"\x01\x02\x03"
	assert found["Multi"].kind == REG_MULTI_SZ
	assert "Gone" not in found and "X" not in found


def test_the_settings_expectations_cover_the_page_file_and_a_later_file_wins(base_recipe_path):
	recipe = load(base_recipe_path)
	expected = settings.expected_settings(recipe)
	names = {(item.key.split("\\")[-1], item.name) for item in expected}
	assert ("Memory Management", "PagingFiles") in names
	assert ("Winlogon", "Shell") in names and ("Winlogon", "GinaDLL") in names
	assert ("Device0", "DefaultSettings.XResolution") in names


def test_the_settings_expectations_cover_the_volume_control_and_record_source_files(base_recipe_path):
	recipe = load(base_recipe_path)
	assert "ac97-volume-control" in recipe.section("settings", "reg_files")  # the full image carries it
	recipe.data["settings"]["reg_files"] = [*recipe.data["settings"]["reg_files"], "ac97-record-mic"]
	expected = {(item.key.split("\\")[-2], item.key.split("\\")[-1], item.name): item for item in settings.expected_settings(recipe)}
	playback = expected[("AC'97 Sound Card", "Volume Control", "LineStates")]
	recording = expected[("AC'97 Sound Card", "Recording Control", "LineStates")]
	assert len(playback.data) == 2 * 132 and len(recording.data) == 132  # master and wave; the microphone
	assert playback.key.startswith("HKEY_CURRENT_USER\\") and recording.key.startswith("HKEY_CURRENT_USER\\")
	record_source = expected[("0000", "Settings", "RecordSelect")]
	assert record_source.data == b"\x00\x00" and "CurrentControlSet\\Control\\Class\\" in record_source.key


# A complete synthetic image.


def _tree(nodes):
	"""`{(path parts): {name: (kind, data)}}` as nested `key(...)` pairs."""
	root = {}
	for parts, values in nodes.items():
		level = root
		for part in parts:
			level = level.setdefault(part, {"": {}})
		level[""].update(values)

	def build(level):
		children = {name: build(child) for name, child in level.items() if name}
		return key(level.get("", {}), children)

	return {name: build(child) for name, child in root.items()}


def hives_for(expected, extra_system=None, select=1, control_set="ControlSet001"):
	"""One hive per file, holding exactly the values in `expected`."""
	system_nodes = {("Select",): {"Current": (REG_DWORD, struct.pack("<I", select))}}
	nodes = {SYSTEM_HIVE: system_nodes, SOFTWARE_HIVE: {}, DEFAULT_HIVE: {}, USER_HIVE: {}}
	for item in expected:
		path, inner = (
			locate(item.key, None)
			if "CurrentControlSet" not in item.key
			else (SYSTEM_HIVE, f"{control_set}\\" + item.key.split("CurrentControlSet\\", 1)[1])
		)
		nodes[path].setdefault(tuple(inner.split("\\")), {})[item.name] = (item.kind, item.data)
	for parts, values in (extra_system or {}).items():
		nodes[SYSTEM_HIVE].setdefault(parts, {}).update(values)
	return {path: build_hive(_tree(tree)) for path, tree in nodes.items()}


def put_all(fat, tmp_path, files):
	for path, data in files.items():
		folder = ""
		for part in path.split("/")[:-1]:
			folder = f"{folder}/{part}".strip("/")
			fat.make_directory(folder)
		source = tmp_path / "upload.bin"
		source.write_bytes(data)
		fat.copy_in(source, path)


@pytest.fixture
def recipe(base_recipe_path):
	return load(base_recipe_path)


@pytest.fixture
def afterglow_files(tmp_path):
	folder = tmp_path / "ag"
	folder.mkdir()
	(folder / "afterglow.reg").write_text(
		"Windows Registry Editor Version 5.00\n\n[HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\ThemeManager]\n"
		'"ThemeActive"="1"\n"DllName"="C:\\\\ReactOS\\\\Resources\\\\Themes\\\\Afterglow\\\\afterglow.msstyles"\n'
	)
	(folder / "pointers.reg").write_text("Windows Registry Editor Version 5.00\n")
	return folder


@pytest.fixture
def complete(fat, tmp_path, recipe, afterglow_files):
	"""A finished image: every hive holds the recipe's settings, the savers are on the disk."""
	expected = settings.expected_settings(recipe, afterglow_files)
	files = hives_for(expected)
	put_all(fat, tmp_path, files)
	for name in (*expected_savers(recipe), "agexplorer.exe", "agmsgina.dll"):
		put_all(fat, tmp_path, {f"ReactOS/system32/{name}": b"MZ"})
	return fat


def blocked(fat, recipe, afterglow_files, **options):
	return audit_for_recipe(fat, recipe, afterglow_files, **options).blocking()


@needs_mtools
def test_a_complete_image_passes_the_recipe_audit_and_the_read_back(complete, recipe, afterglow_files):
	assert blocked(complete, recipe, afterglow_files) == []
	assert settings.verify_settings(complete.image, recipe, afterglow_files) > 10


@needs_mtools
def test_a_failed_theme_selection_blocks(complete, tmp_path, recipe, afterglow_files):
	expected = settings.expected_settings(recipe, afterglow_files)
	changed = [item for item in expected if item.name != "ThemeActive"]
	put_all(complete, tmp_path, {USER_HIVE: hives_for(changed)[USER_HIVE]})
	found = blocked(complete, recipe, afterglow_files)
	assert any(finding.kind == "setting" and "ThemeActive" in finding.where for finding in found)
	with pytest.raises(settings.SettingsError, match=r'ThemeActive: expected "1", found no such value'):
		settings.verify_settings(complete.image, recipe, afterglow_files)


@needs_mtools
def test_a_failed_shell_selection_prints_expected_and_found(complete, tmp_path, recipe, afterglow_files):
	expected = settings.expected_settings(recipe, afterglow_files)
	wrong = [
		item if item.name != "Shell" else type(item)(item.key, item.name, item.kind, "explorer.exe\0".encode("utf-16-le"), item.source)
		for item in expected
	]
	put_all(complete, tmp_path, {SOFTWARE_HIVE: hives_for(wrong)[SOFTWARE_HIVE]})
	with pytest.raises(settings.SettingsError) as raised:
		settings.verify_settings(complete.image, recipe, afterglow_files)
	assert 'expected "agexplorer.exe", found "explorer.exe"' in str(raised.value)
	assert any(finding.kind == "setting" for finding in blocked(complete, recipe, afterglow_files))


@needs_mtools
def test_a_missing_page_file_value_blocks(complete, tmp_path, recipe, afterglow_files):
	expected = [item for item in settings.expected_settings(recipe, afterglow_files) if item.name != "PagingFiles"]
	put_all(complete, tmp_path, {SYSTEM_HIVE: hives_for(expected)[SYSTEM_HIVE]})
	with pytest.raises(settings.SettingsError, match="PagingFiles"):
		settings.verify_settings(complete.image, recipe, afterglow_files)


@needs_mtools
@pytest.mark.parametrize("path", [SYSTEM_HIVE, SOFTWARE_HIVE, DEFAULT_HIVE, USER_HIVE])
def test_a_missing_hive_blocks(complete, recipe, afterglow_files, path):
	complete.delete_file(path)
	found = blocked(complete, recipe, afterglow_files)
	assert any(finding.kind == "hive" and finding.where == path for finding in found)


@needs_mtools
@pytest.mark.parametrize("path", [SYSTEM_HIVE, SOFTWARE_HIVE, USER_HIVE])
def test_a_corrupt_hive_blocks(complete, tmp_path, recipe, afterglow_files, path):
	put_all(complete, tmp_path, {path: b"regf" + bytes(64)})  # the signature, nothing else
	assert any(finding.kind == "hive" and finding.where == path for finding in blocked(complete, recipe, afterglow_files))
	put_all(complete, tmp_path, {path: b"not a hive at all"})
	assert any(finding.kind == "hive" and finding.where == path for finding in blocked(complete, recipe, afterglow_files))
	with pytest.raises(settings.SettingsError):
		settings.verify_settings(complete.image, recipe, afterglow_files)


@needs_mtools
def test_a_hive_the_audit_does_not_need_is_not_required_without_the_settings_step(complete, recipe, afterglow_files):
	complete.delete_file(USER_HIVE)
	assert blocked(complete, recipe, None, settings_applied=False) == []


@needs_mtools
def test_the_active_control_set_comes_from_select(complete, tmp_path, recipe, afterglow_files):
	"""Select names set 2, which the hive does not have: the settings written to set 1 are not what the machine starts with."""
	expected = settings.expected_settings(recipe, afterglow_files)
	put_all(complete, tmp_path, {SYSTEM_HIVE: hives_for(expected, select=2)[SYSTEM_HIVE]})
	found = blocked(complete, recipe, afterglow_files)
	assert any(finding.kind == "control set" for finding in found)
	assert any(finding.kind == "setting" and "CurrentControlSet" in finding.where for finding in found)


@needs_mtools
def test_a_setting_in_the_other_control_set_does_not_count(complete, tmp_path, recipe, afterglow_files):
	expected = settings.expected_settings(recipe, afterglow_files)
	files = hives_for(expected, select=2, extra_system={("ControlSet002",): {}})
	put_all(complete, tmp_path, {SYSTEM_HIVE: files[SYSTEM_HIVE]})
	found = [finding for finding in blocked(complete, recipe, afterglow_files) if finding.kind == "setting"]
	assert found and all("ControlSet002" not in finding.where for finding in found)
	assert any("no such key" in finding.note for finding in found)


# Hardware the recipe binds. `ac97-preinstall.reg` writes the device, its service and the driver's ImagePath.


@pytest.fixture
def bound(complete, tmp_path, recipe, afterglow_files):
	recipe.data["settings"]["reg_files"] = [*recipe.data["settings"]["reg_files"], "ac97-preinstall"]
	expected = settings.expected_settings(recipe, afterglow_files)
	put_all(complete, tmp_path, {**hives_for(expected), "ReactOS/system32/drivers/ac97.sys": b"MZ"})
	return complete, recipe, afterglow_files, expected


def device_findings(fat, recipe, files):
	return [finding for finding in blocked(fat, recipe, files) if finding.kind == "preinstalled device"]


@needs_mtools
def test_expected_hardware_with_its_driver_passes(bound):
	fat, recipe, files, _ = bound
	assert blocked(fat, recipe, files) == []
	report = audit_for_recipe(fat, recipe, files)
	assert [finding.status for finding in report.findings if finding.kind == "preinstalled device"] == [OK]


@needs_mtools
def test_a_missing_driver_for_bound_hardware_blocks(bound):
	fat, recipe, files, _ = bound
	fat.delete_file("ReactOS/system32/drivers/ac97.sys")
	assert [finding.status for finding in device_findings(fat, recipe, files)] == [DEAD, DEAD]  # the device and the expected id


@needs_mtools
def test_a_service_without_an_image_path_blocks(bound, tmp_path):
	fat, recipe, files, expected = bound
	without = [item for item in expected if not (item.key.endswith("Services\\ac97") and item.name == "ImagePath")]
	put_all(fat, tmp_path, {SYSTEM_HIVE: hives_for(without)[SYSTEM_HIVE]})
	assert any("no ImagePath" in finding.note for finding in device_findings(fat, recipe, files))


@needs_mtools
def test_a_device_with_no_service_blocks(bound, tmp_path):
	fat, recipe, files, expected = bound
	without = [item for item in expected if not (item.key.upper().find("ENUM\\PCI\\VEN_8086&DEV_2415") > 0 and item.name == "Service")]
	put_all(fat, tmp_path, {SYSTEM_HIVE: hives_for(without)[SYSTEM_HIVE]})
	assert device_findings(fat, recipe, files)


@needs_mtools
def test_hardware_bound_only_in_the_inactive_control_set_blocks(bound, tmp_path):
	fat, recipe, files, expected = bound
	system = hives_for(expected, extra_system={("ControlSet001",): {}}, control_set="ControlSet002", select=1)[SYSTEM_HIVE]
	put_all(fat, tmp_path, {SYSTEM_HIVE: system})
	assert device_findings(fat, recipe, files)


# What the startup needs.


@needs_mtools
def test_a_boot_driver_whose_file_was_removed_blocks(complete, tmp_path, recipe, afterglow_files):
	expected = settings.expected_settings(recipe, afterglow_files)
	system = hives_for(
		expected,
		extra_system={
			("ControlSet001", "Services", "disk"): {
				"Start": (REG_DWORD, struct.pack("<I", 0)),
				"ImagePath": expand("system32\\drivers\\disk.sys"),
			},
			("ControlSet001", "Services", "later"): {
				"Start": (REG_DWORD, struct.pack("<I", 3)),
				"ImagePath": expand("system32\\drivers\\later.sys"),
			},
		},
	)[SYSTEM_HIVE]
	put_all(complete, tmp_path, {SYSTEM_HIVE: system})
	found = [finding for finding in blocked(complete, recipe, afterglow_files) if finding.kind == "startup"]
	assert [finding.where.split("\\")[-1] for finding in found] == ["disk"]  # a driver that starts on demand is not startup
	put_all(complete, tmp_path, {"ReactOS/system32/drivers/disk.sys": b"MZ"})
	assert [finding for finding in blocked(complete, recipe, afterglow_files) if finding.kind == "startup"] == []


# The command, CHANGES and the manifest.


@needs_mtools
def test_the_command_fails_on_an_image_that_lacks_a_hive(complete, recipe, afterglow_files, base_recipe_path, tmp_path, capsys):
	args = ["audit", str(complete.image), "--recipe", str(base_recipe_path), "--afterglow-files", str(afterglow_files)]
	assert main(args) == 0
	complete.delete_file(SOFTWARE_HIVE)
	assert main(args) == 1
	assert "hive" in capsys.readouterr().err


def test_the_manifest_reports_completed_settings_only():
	assert settings_summary(None)["applied"] is False
	assert settings_summary({"completed": False})["applied"] is False
	result = {"completed": True, "guest_actions": 9, "registry_values_checked": 70, "audit_blocking": 0}
	assert settings_summary(json.loads(json.dumps(result))) == {
		"applied": True,
		"guest_actions": 9,
		"registry_values_checked": 70,
		"audit_blocking": 0,
	}


def test_changes_says_not_applied_until_the_record_is_completed(recipe):
	from reactos_liminal.licences import ChangeRecord, changes_text

	assert b"not applied in this build" in changes_text(recipe, ChangeRecord())
	assert b"not applied in this build" not in changes_text(recipe, ChangeRecord(settings_applied=True))


@needs_mtools
def test_rl_image_fails_its_audit_on_a_blocking_finding(complete, recipe, afterglow_files):
	from reactos_liminal.image import ImageError, _gate_audit

	assert _gate_audit(recipe, complete.image, afterglow_files, True) == 0
	complete.delete_file(DEFAULT_HIVE)
	with pytest.raises(ImageError, match="failed its audit"):
		_gate_audit(recipe, complete.image, afterglow_files, True)
