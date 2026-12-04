# Tests for the registry settings, the settings CD and the guest script.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import shutil
import subprocess

import pytest

from reactos_liminal import settings
from reactos_liminal.recipe import RecipeError, load


def test_display_values_are_dwords():
	text = settings.display_reg(1024, 768)
	assert text.count("Services\\bochsmp\\Device") == 2
	assert '"DefaultSettings.XResolution"=dword:00000400' in text
	assert '"DefaultSettings.YResolution"=dword:00000300' in text
	assert '"DefaultSettings.BitsPerPel"=dword:00000020' in text


def test_appearance_with_and_without_a_wallpaper():
	plain = settings.appearance_reg(48, None)
	assert '"Shell Icon Size"="48"' in plain and "Wallpaper" not in plain
	with_wallpaper = settings.appearance_reg(32, "C:\\ReactOS\\Web\\Wallpaper\\X.bmp")
	assert '"Wallpaper"="C:\\\\ReactOS\\\\Web\\\\Wallpaper\\\\X.bmp"' in with_wallpaper
	assert '"WallpaperStyle"="10"' in with_wallpaper


def test_the_recipe_chooses_the_static_files(fake_iso_recipe, tmp_path):
	recipe, _, _ = fake_iso_recipe
	recipe.data["settings"]["reg_files"] = ["display", "mouse-linear", "hide-desktop-icons"]
	names = list(settings.settings_files(recipe))
	assert names == ["display", "appearance", "mouse-linear", "hide-desktop-icons"]
	files = tmp_path / "ag"
	files.mkdir()
	(files / "afterglow.reg").write_text("A")
	(files / "pointers.reg").write_text("P")
	assert list(settings.settings_files(recipe, files))[-2:] == ["afterglow-afterglow", "afterglow-pointers"]


def test_the_logon_file_selects_the_patched_dll_and_needs_its_patcher(fake_iso_recipe):
	recipe, _, _ = fake_iso_recipe
	recipe.data["settings"]["reg_files"] = ["display", "afterglow-logon"]
	recipe.data["patchers"] = {"list": []}
	with pytest.raises(settings.SettingsError, match="afterglow.logon"):
		settings.settings_files(recipe)
	recipe.data["patchers"] = {"list": ["afterglow.logon"]}
	text = settings.settings_files(recipe)["afterglow-logon"]
	assert 'Winlogon]\n"GinaDLL"="agmsgina.dll"' in text


def test_every_static_reg_file_is_a_registry_file_with_a_header():
	for name in settings.STATIC_REG_FILES:
		text = (settings.REG_DIR / f"{name}.reg").read_text()
		assert text.startswith("Windows Registry Editor Version 5.00")
		assert "SPDX-License-Identifier: Apache-2.0 OR MIT" in text


def test_an_unknown_reg_file_is_refused_by_the_recipe(base_recipe_path, tmp_path):
	path = tmp_path / "r.toml"
	path.write_text(
		base_recipe_path.read_text().replace(
			'reg_files = ["display", "quiet", "watermark-off", "afterglow-logon", "regional-canada", "pointer-defaults", "ac97-volume-control"]',
			'reg_files = ["nope"]',
		)
	)
	with pytest.raises(RecipeError, match="reg_files"):
		load(path)


def test_cd_names_fit_eight_dot_three():
	assert settings.cd_file_name(3, "hide-desktop-icons") == "03_HIDED.REG"
	assert settings.cd_file_name(1, "display") == "01_DISPL.REG"


def test_the_apply_script_takes_the_page_file():
	script = settings.apply_script("128 256", "abc123")
	assert '/d "C:\\pagefile.sys 128 256"' in script
	assert "@PAGE_FILE@" not in script and "@NONCE@" not in script and "shutdown -s -t 0" in script
	assert "apply: done abc123" in script and "apply: status pagefile abc123 0" in script


def test_the_cd_tree_has_crlf_files_and_the_script(fake_iso_recipe, tmp_path):
	recipe, _, _ = fake_iso_recipe
	tree = tmp_path / "cd"
	names = settings.write_settings_cd_tree(recipe, tree)
	assert names[0] == "01_DISPL.REG"
	assert b"\r\n" in (tree / names[0]).read_bytes() and b"\n\n" not in (tree / names[0]).read_bytes().replace(b"\r\n", b"")
	assert (tree / "APPLY.CMD").read_bytes().startswith(b"@echo off\r\n")


@pytest.mark.skipif(shutil.which("xorriso") is None, reason="needs xorriso")
def test_the_settings_iso_holds_the_files(fake_iso_recipe, tmp_path):
	recipe, _, _ = fake_iso_recipe
	tree = tmp_path / "cd"
	settings.write_settings_cd_tree(recipe, tree)
	iso = tmp_path / "setup.iso"
	settings.make_settings_iso(tree, iso)
	listing = subprocess.run(["xorriso", "-indev", str(iso), "-find", "/", "-type", "f"], capture_output=True, text=True, check=True).stdout
	assert "APPLY.CMD" in listing.upper() and ".REG" in listing.upper()


def test_the_build_vm_runs_small_and_safe(tmp_path):
	spec = settings.build_vm_spec(tmp_path / "a.img", tmp_path / "s.iso", "kvm")
	assert spec.memory_mb == 256 and spec.disk_cache == "writethrough" and spec.cdrom == tmp_path / "s.iso"


def test_wallpaper_styles_set_the_two_desktop_values():
	path = "C:\\ReactOS\\afterglow-wallpaper.bmp"
	assert '"WallpaperStyle"="2"' in settings.appearance_reg(32, path, "stretch")
	centred = settings.appearance_reg(32, path, "centre")
	assert '"WallpaperStyle"="0"' in centred and '"TileWallpaper"="0"' in centred
	tiled = settings.appearance_reg(32, path, "tile")
	assert '"WallpaperStyle"="0"' in tiled and '"TileWallpaper"="1"' in tiled
	fitted = settings.appearance_reg(32, path, "fit")
	assert '"WallpaperStyle"="6"' in fitted and '"TileWallpaper"="0"' in fitted
	filled = settings.appearance_reg(32, path)  # the default
	assert '"WallpaperStyle"="10"' in filled and '"TileWallpaper"="0"' in filled
	# The same style for HKU\\.DEFAULT, whose wallpaper the recipe leaves alone.
	default_block = filled.split("[HKEY_USERS\\.DEFAULT\\Control Panel\\Desktop]")[1]
	assert '"WallpaperStyle"="10"' in default_block and '"Wallpaper"=' not in default_block


def test_the_start_patcher_selects_its_shell(base_recipe_path):
	recipe = load(base_recipe_path)
	files = settings.settings_files(recipe)
	assert '"Shell"="agexplorer.exe"' in files["shell-agexplorer"]
	assert 'Wallpaper"="C:\\\\ReactOS\\\\Web\\\\Wallpaper\\\\Dusk.bmp"' in files["appearance"]
	recipe.data["patchers"]["list"] = ["afterglow.pointers", "afterglow.logon"]
	assert "shell-agexplorer" not in settings.settings_files(recipe)


def test_a_recipes_own_reg_file_is_applied_after_the_named_files(base_recipe_path, tmp_path):
	(tmp_path / "quill.reg").write_text(
		'Windows Registry Editor Version 5.00\n\n[HKEY_CURRENT_USER\\Software\\Quill]\n"On"=dword:00000001\n'
	)
	child = tmp_path / "child.toml"
	child.write_text(f'[recipe]\nname = "child"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["quill.reg"]\n')
	files = settings.settings_files(load(child))
	names = list(files)
	assert names.index("quill") > names.index("afterglow-logon")
	assert '"On"=dword:00000001' in files["quill"]
	assert "quill.reg" not in "".join(settings.write_settings_cd_tree(load(child), tmp_path / "cd"))


def _reg_values(name):
	"""The `"name"="value"` lines of a static registry file, as `{section: {name: raw value}}`."""
	found, section = {}, None
	for line in (settings.REG_DIR / f"{name}.reg").read_text(encoding="utf-8").splitlines():
		if line.startswith("["):
			section = line.strip("[]")
			found[section] = {}
		elif section and line.startswith('"') and "=" in line:
			key, _, value = line.partition("=")
			found[section][key.strip('"')] = value
	return found


def test_the_regional_file_sets_english_canada_with_24_hour_time_for_the_user_and_the_default_profile():
	found = _reg_values("regional-canada")
	for root in ("HKEY_CURRENT_USER", "HKEY_USERS\\.DEFAULT"):
		international = found[f"{root}\\Control Panel\\International"]
		assert international["Locale"] == '"00001009"' and international["LocaleName"] == '"en-CA"'
		assert international["iCountry"] == '"1"' and international["sCountry"] == '"Canada"'
		assert international["sShortDate"] == '"yyyy-MM-dd"' and international["sCurrency"] == '"$"'
		# the taskbar clock and the Regional Options sample both format with sTimeFormat
		assert international["sTimeFormat"] == '"HH:mm:ss"' and international["iTime"] == '"1"'
		assert international["iTLZero"] == '"1"' and international["iTimePrefix"] == '"0"'
		assert found[f"{root}\\Control Panel\\International\\Geo"] == {"Nation": '"39"', "Name": '"CA"'}
	assert found["HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\Nls\\Language"] == {"Default": '"1009"'}


def test_the_pointer_file_turns_the_shadow_on_and_empties_the_stock_system_scheme():
	found = _reg_values("pointer-defaults")
	mask = found["HKEY_CURRENT_USER\\Control Panel\\Desktop"]["UserPreferencesMask"]
	stock = bytes.fromhex("10000080")  # boot/bootdata/hivedef.inf in ReactOS 0.4.16
	bytes_written = bytes(int(part, 16) for part in mask.removeprefix("hex:").split(","))
	changed = int.from_bytes(bytes_written, "little") ^ int.from_bytes(stock, "little")
	assert changed == 0x2000  # UPM_CURSORSHADOW, and no other bit
	assert found["HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes"] == {
		"ReactOS Default": '""'
	}


def test_both_recipes_apply_the_regional_and_pointer_files_before_the_afterglow_files(base_recipe_path, compact_recipe_path):
	for path in (base_recipe_path, compact_recipe_path):
		names = list(settings.settings_files(load(path), None))
		assert names.index("regional-canada") < names.index("pointer-defaults")
