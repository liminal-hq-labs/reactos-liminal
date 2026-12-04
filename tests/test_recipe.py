# Tests for the recipe loader and validator.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import pytest

from reactos_liminal.recipe import DEFAULT_CHUNK_SIZE, RecipeError, load, parse_size, shortcut_place

MINIMAL = """
[recipe]
name = "child"
extends = "base.toml"
"""


def write(directory, name, text):
	path = directory / name
	path.write_text(text)
	return path


def test_base_recipe_loads_with_pinned_inputs(base_recipe_path):
	recipe = load(base_recipe_path)
	assert recipe.name == "afterglow"
	iso = recipe.section("inputs", "reactos_iso")
	assert iso["name"] == "ReactOS-0.4.16-i386.iso"
	assert len(iso["sha256"]) == 64 and len(iso["zip_sha256"]) == 64
	assert recipe.section("inputs", "afterglow")["commit"] == "fcf4a2e6e399e9b38b1c1547ec4607113d7bfb14"
	assert recipe.section("patchers", "list") == [
		"afterglow.pointers",
		"afterglow.start",
		"afterglow.logon",
		"afterglow.icons",
		"afterglow.cpl-icons",
		"afterglow.program-icons",
		"afterglow.dialog-icons",
		"afterglow.map-icons",
		"afterglow.toolbar-bitmaps",
		"afterglow.dialog-bitmaps",
		"afterglow.setup-art",
		"afterglow.colours",
		"afterglow.textmode",
		"afterglow.boot",
	]
	assert recipe.section("trim", "profile") == "none"  # the full ReactOS; the compact recipe sets "base"


def test_the_compact_recipe_is_the_base_recipe_with_the_base_trim(base_recipe_path, compact_recipe_path):
	full, compact = load(base_recipe_path), load(compact_recipe_path)
	assert compact.name == "afterglow-compact" and compact.section("trim", "profile") == "base"
	assert compact.section("patchers", "list") == full.section("patchers", "list")
	assert [*compact.section("settings", "reg_files"), "ac97-volume-control"] == full.section(
		"settings", "reg_files"
	)  # the full image only (RL-96)
	assert compact.section("inputs", "afterglow") == full.section("inputs", "afterglow")
	assert compact.data["files"] == full.data["files"]


def test_chunk_size_defaults_to_eight_mebibytes(base_recipe_path, tmp_path):
	assert load(base_recipe_path).chunk_size == 8 * 1024 * 1024 == DEFAULT_CHUNK_SIZE
	text = base_recipe_path.read_text().replace('chunk_size = "8MiB"\n', "")
	path = write(tmp_path, "nochunk.toml", text)
	assert load(path).chunk_size == DEFAULT_CHUNK_SIZE


def test_chunk_size_is_a_recipe_parameter(base_recipe_path, tmp_path):
	text = base_recipe_path.read_text().replace('"8MiB"', '"1MiB"')
	assert load(write(tmp_path, "small.toml", text)).chunk_size == 1 << 20


@pytest.mark.parametrize("bad", ['"3MiB"', "1000", '"4KiB"', "true", '"lots"'])
def test_bad_chunk_sizes_are_refused(base_recipe_path, tmp_path, bad):
	text = base_recipe_path.read_text().replace('"8MiB"', bad)
	with pytest.raises(RecipeError, match="chunk_size"):
		load(write(tmp_path, "bad.toml", text))


def test_parse_size_units():
	assert parse_size("8MiB", "k") == 8 << 20
	assert parse_size(" 2 GiB", "k") == 2 << 30
	assert parse_size(512, "k") == 512


def test_unknown_key_names_its_path(base_recipe_path, tmp_path):
	text = base_recipe_path.read_text() + "\n[install_typo]\nx = 1\n"
	with pytest.raises(RecipeError, match="install_typo: unknown key"):
		load(write(tmp_path, "typo.toml", text))


def test_missing_pin_is_named(base_recipe_path, tmp_path):
	text = base_recipe_path.read_text().replace('sha256 = "6f15', 'sha256x = "6f15')
	with pytest.raises(RecipeError, match="sha256x: unknown key|sha256: required"):
		load(write(tmp_path, "nopin.toml", text))


def test_malformed_hash_is_refused(base_recipe_path, tmp_path):
	text = base_recipe_path.read_text().replace("6f15ca6e", "6F15CA6E")
	with pytest.raises(RecipeError, match="inputs.reactos_iso.sha256"):
		load(write(tmp_path, "upper.toml", text))


def test_unknown_trim_profile_and_patcher_are_refused(base_recipe_path, tmp_path):
	text = base_recipe_path.read_text().replace('profile = "none"', 'profile = "tiny"')
	with pytest.raises(RecipeError, match="trim.profile"):
		load(write(tmp_path, "trim.toml", text))
	text = base_recipe_path.read_text().replace(
		'list = [\n\t"afterglow.pointers",\n\t"afterglow.start",\n\t"afterglow.logon",\n\t"afterglow.icons",\n\t"afterglow.cpl-icons",\n\t"afterglow.program-icons",\n\t"afterglow.dialog-icons",\n\t"afterglow.map-icons",\n\t"afterglow.toolbar-bitmaps",\n\t"afterglow.dialog-bitmaps",\n\t"afterglow.setup-art",\n\t"afterglow.colours",\n\t"afterglow.textmode",\n\t"afterglow.boot",\n]',
		'list = ["made.up"]',
	)
	with pytest.raises(RecipeError, match="patchers.list"):
		load(write(tmp_path, "patch.toml", text))


def test_the_dialog_icon_patcher_must_follow_the_pointer_patcher(base_recipe_path, tmp_path):
	"""Both patch user32.dll, and the later one's file is the one written to the image."""
	text = base_recipe_path.read_text()
	assert text.index('"afterglow.pointers"') < text.index('"afterglow.dialog-icons"')
	load(write(tmp_path, "ordered.toml", text))
	swapped = text.replace('\t"afterglow.pointers",\n', "", 1).replace(
		'\t"afterglow.dialog-icons",\n', '\t"afterglow.dialog-icons",\n\t"afterglow.pointers",\n'
	)
	with pytest.raises(RecipeError, match="listed before it"):
		load(write(tmp_path, "swapped.toml", swapped))
	missing = text.replace('\t"afterglow.pointers",\n', "", 1)
	with pytest.raises(RecipeError, match="listed before it"):
		load(write(tmp_path, "missing.toml", missing))


def test_a_recipe_without_the_iso_pin_is_refused(tmp_path):
	with pytest.raises(RecipeError, match="reactos_iso"):
		load(write(tmp_path, "empty.toml", '[recipe]\nname = "x"\n'))


def test_a_recipe_without_a_name_is_refused(tmp_path):
	with pytest.raises(RecipeError, match="recipe"):
		load(write(tmp_path, "anon.toml", "[install]\nlocale = '0409'\n"))


def test_extends_merges_tables_key_by_key(base_recipe_path, tmp_path):
	write(tmp_path, "base.toml", base_recipe_path.read_text())
	child = write(
		tmp_path,
		"child.toml",
		MINIMAL + '\n[install]\ncomputer_name = "QUILLDEMO"\n\n[trim]\nprofile = "none"\n\n[patchers]\nlist = ["afterglow.pointers"]\n',
	)
	recipe = load(child)
	assert recipe.name == "child"
	assert recipe.section("install", "computer_name") == "QUILLDEMO"
	assert recipe.section("install", "owner_name") == "ReactOS user"
	assert recipe.section("trim", "profile") == "none"
	assert "afterglow.pointers" in recipe.section("patchers", "list")
	assert recipe.section("inputs", "reactos_iso")["name"] == "ReactOS-0.4.16-i386.iso"
	assert [path.name for path in recipe.chain] == ["child.toml", "base.toml"]


def test_extends_cycle_is_refused(tmp_path):
	write(tmp_path, "a.toml", '[recipe]\nname = "a"\nextends = "b.toml"\n')
	write(tmp_path, "b.toml", '[recipe]\nname = "b"\nextends = "a.toml"\n')
	with pytest.raises(RecipeError, match="extends itself"):
		load(tmp_path / "a.toml")


def test_rl_prefix_names_a_recipe_in_the_repository(tmp_path):
	child = write(tmp_path, "child.toml", '[recipe]\nname = "child"\nextends = "rl:recipes/afterglow.toml"\n')
	assert load(child).section("inputs", "reactos_iso")["name"].endswith(".iso")


def test_missing_and_malformed_files_are_reported(tmp_path):
	with pytest.raises(RecipeError, match="no such recipe"):
		load(tmp_path / "nope.toml")
	with pytest.raises(RecipeError, match="bad.toml"):
		load(write(tmp_path, "bad.toml", "this is = = not toml"))


REG_TEXT = 'Windows Registry Editor Version 5.00\n\n[HKEY_CURRENT_USER\\Software\\Test]\n"Value"="one"\n'


def test_a_reg_path_is_resolved_beside_the_recipe_that_lists_it(base_recipe_path, tmp_path):
	child_folder = tmp_path / "child"
	child_folder.mkdir()
	write(child_folder, "extra.reg", REG_TEXT)
	child = write(
		child_folder, "child.toml", f'[recipe]\nname = "child"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["extra.reg"]\n'
	)
	listed = load(child).section("settings", "reg_files")
	assert listed[:-1] == [
		"display",
		"quiet",
		"watermark-off",
		"afterglow-logon",
		"regional-canada",
		"pointer-defaults",
		"ac97-volume-control",
	]
	assert listed[-1] == str(child_folder / "extra.reg")


def test_the_named_files_come_first_and_each_recipe_adds_its_own_paths(base_recipe_path, tmp_path):
	write(tmp_path, "middle.reg", REG_TEXT)
	write(tmp_path, "top.reg", REG_TEXT)
	middle = write(
		tmp_path,
		"middle.toml",
		f'[recipe]\nname = "middle"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["middle.reg", "display"]\n',
	)
	top = write(tmp_path, "top.toml", '[recipe]\nname = "top"\nextends = "middle.toml"\n[settings]\nreg_files = ["top.reg"]\n')
	assert load(middle).section("settings", "reg_files") == ["display", str(tmp_path / "middle.reg")]
	assert load(top).section("settings", "reg_files") == ["display", str(tmp_path / "middle.reg"), str(tmp_path / "top.reg")]


def test_a_missing_or_headerless_reg_file_is_refused(base_recipe_path, tmp_path):
	missing = write(
		tmp_path, "missing.toml", f'[recipe]\nname = "missing"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["nope.reg"]\n'
	)
	with pytest.raises(RecipeError, match=r"settings.reg_files.*nope.reg is not a file"):
		load(missing)
	write(tmp_path, "bad.reg", "[HKEY_CURRENT_USER\\Software\\Test]\n")
	headerless = write(
		tmp_path, "headerless.toml", f'[recipe]\nname = "headerless"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["bad.reg"]\n'
	)
	with pytest.raises(RecipeError, match="must start with the line"):
		load(headerless)


def test_a_duplicate_reg_path_is_refused(base_recipe_path, tmp_path):
	write(tmp_path, "extra.reg", REG_TEXT)
	twice = write(
		tmp_path,
		"twice.toml",
		f'[recipe]\nname = "twice"\nextends = "{base_recipe_path}"\n[settings]\nreg_files = ["extra.reg", "extra.reg"]\n',
	)
	with pytest.raises(RecipeError, match="duplicate"):
		load(twice)


def test_files_merge_by_destination_across_extends(base_recipe_path, tmp_path):
	base = load(base_recipe_path)
	assert len(base.data["files"]) == 11
	child_dir = tmp_path / "quill"
	child_dir.mkdir()
	write(child_dir, "mine.cmd", "@echo mine\n")
	child = write(
		child_dir,
		"child.toml",
		'[recipe]\nname = "child"\nextends = "rl:recipes/afterglow.toml"\n\n'
		'[[files]]\nsource = "mine.cmd"\ndestination = "ReactOS/System32/AFTERFETCH.cmd"\n\n'
		'[[files]]\nsource = "mine.cmd"\ndestination = "Quill/run.cmd"\n',
	)
	files = load(child).data["files"]
	assert [entry["destination"] for entry in files] == [
		"ReactOS/system32/afterfetch.exe",
		"ReactOS/System32/AFTERFETCH.cmd",
		"ReactOS/system32/neofetch.cmd",
		"ReactOS/system32/fastfetch.cmd",
		"ReactOS/system32/screenfetch.cmd",
		"ReactOS/system32/winfetch.cmd",
		"ReactOS/system32/AGMAZE.SCR",
		"ReactOS/system32/AGCRACK.SCR",
		"ReactOS/system32/AGTWILIT.SCR",
		"ReactOS/system32/AGINK.SCR",
		"ReactOS/system32/AGCOLLCT.SCR",
		"Quill/run.cmd",
	]
	assert files[0]["source"] == "built:afterfetch"
	assert files[1]["source"] == str(child_dir / "mine.cmd")


def test_inherited_file_sources_stay_relative_to_the_recipe_that_wrote_them(base_recipe_path, tmp_path):
	child = write(tmp_path, "child.toml", '[recipe]\nname = "child"\nextends = "rl:recipes/afterglow.toml"\n')
	files = {entry["destination"]: entry["source"] for entry in load(child).data["files"]}
	assert files["ReactOS/system32/afterfetch.cmd"] == str(base_recipe_path.parent.parent / "guest" / "cmd" / "afterfetch.cmd")
	assert files["ReactOS/system32/afterfetch.exe"] == "built:afterfetch"


def test_the_fetch_names_are_shims_that_run_afterfetch(base_recipe_path):
	guest_cmd = base_recipe_path.parent.parent / "guest" / "cmd"
	for name in ("neofetch", "fastfetch", "screenfetch", "winfetch"):
		assert "\nafterfetch.exe %*\n" in (guest_cmd / f"{name}.cmd").read_text()


@pytest.mark.parametrize(
	"first, second",
	[
		("afterglow.start", "afterglow.program-icons"),
		("afterglow.logon", "afterglow.program-icons"),
		("afterglow.icons", "afterglow.dialog-bitmaps"),
		("afterglow.program-icons", "afterglow.dialog-bitmaps"),
	],
)
def test_a_patcher_that_builds_on_another_copy_must_follow_it(base_recipe_path, tmp_path, first, second):
	"""The later patcher takes the newest copy of each path; one listed first would be overwritten from the stock file."""
	text = base_recipe_path.read_text()
	assert text.index(f'"{first}"') < text.index(f'"{second}"')
	swapped = text.replace(f'\t"{first}",\n', "", 1).replace(f'\t"{second}",\n', f'\t"{second}",\n\t"{first}",\n', 1)
	with pytest.raises(RecipeError, match="must be listed before it"):
		load(write(tmp_path, "swapped.toml", swapped))


def test_the_compact_recipe_has_the_same_patch_list_as_the_base_recipe(base_recipe_path, compact_recipe_path):
	"""The trim profile differs, the patch list does not, so the pins are the same for both."""
	assert load(compact_recipe_path).section("patchers", "list") == load(base_recipe_path).section("patchers", "list")


def test_the_base_recipe_labels_the_disc_afterglow_and_the_defaults_are_the_official_label(base_recipe_path, fake_iso_recipe):
	from reactos_liminal.recipe import ISO_EPOCH, ISO_WRITER_PIN

	iso = load(base_recipe_path).section("iso")
	assert iso == {
		"writer": ISO_WRITER_PIN,
		"volume": "Afterglow",
		"epoch": ISO_EPOCH,
		"exclude_reg": ["ac97-preinstall", "ac97-record-mic"],
		"live_wallpapers": True,
		"setup_theme": "afterglow",
	}
	assert fake_iso_recipe[0].section("iso")["volume"] == "ReactOS"


def test_the_live_wallpapers_and_setup_theme_are_checked(base_recipe_path, tmp_path):
	path = tmp_path / "r.toml"
	path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\nlive_wallpapers = false\nsetup_theme = "stock"\n')
	assert load(path).section("iso", "live_wallpapers") is False and load(path).section("iso", "setup_theme") == "stock"
	for bad in ('live_wallpapers = "no"', 'setup_theme = "classic"'):
		path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\n{bad}\n')
		with pytest.raises(RecipeError, match="iso"):
			load(path)


def test_exclude_reg_takes_setting_file_names_and_refuses_anything_else(base_recipe_path, tmp_path):
	path = tmp_path / "r.toml"
	path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\nexclude_reg = ["quiet", "my-own"]\n')
	assert load(path).section("iso", "exclude_reg") == ["quiet", "my-own"]
	path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\nexclude_reg = []\n')
	assert load(path).section("iso", "exclude_reg") == []
	for bad in ('["A/b"]', '["quiet", "quiet"]', '"quiet"'):
		path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\nexclude_reg = {bad}\n')
		with pytest.raises(RecipeError, match="iso.exclude_reg"):
			load(path)


@pytest.mark.parametrize("key, value", [("writer", "xorriso 1.5.8"), ("writer", "genisoimage"), ("volume", "a/b"), ("volume", "x" * 33)])
def test_a_bad_iso_key_is_refused(base_recipe_path, tmp_path, key, value):
	path = tmp_path / "r.toml"
	path.write_text(f'[recipe]\nname = "x"\nextends = "{base_recipe_path}"\n[iso]\n{key} = "{value}"\n')
	with pytest.raises(RecipeError, match=f"iso.{key}"):
		load(path)


def test_a_shortcut_goes_on_the_desktop_unless_it_says_programs(base_recipe_path, tmp_path):
	recipe = load(base_recipe_path)
	by_name = {shortcut["name"]: shortcut for shortcut in recipe.data["shortcuts"]}
	assert by_name["Sound test"]["place"] == "programs" and by_name["Sound test"]["folder"] == "Afterglow"
	assert shortcut_place(by_name["Sound test"]) == "Start Menu/Programs/Afterglow"
	text = (
		MINIMAL.replace("base.toml", str(base_recipe_path))
		+ '[[shortcuts]]\nname = "Plain"\ntarget = "C:\\\\x.exe"\n'
		+ '[[shortcuts]]\nname = "Menu"\ntarget = "C:\\\\x.exe"\nplace = "programs"\n'
	)
	child = load(write(tmp_path, "child.toml", text))
	plain, menu = child.data["shortcuts"]
	assert (plain["place"], plain["folder"]) == ("desktop", "")
	assert shortcut_place(plain) == "Desktop" and shortcut_place(menu) == "Start Menu/Programs"


@pytest.mark.parametrize(
	"extra, message",
	[
		('place = "start"', "place"),
		('place = "programs"\nfolder = "A/B"', "folder"),
		('place = "programs"\nfolder = ".."', "folder"),
		('folder = "Sound"', "only a shortcut with place"),
	],
)
def test_a_bad_shortcut_place_or_folder_is_refused(base_recipe_path, tmp_path, extra, message):
	text = MINIMAL.replace("base.toml", str(base_recipe_path)) + f'[[shortcuts]]\nname = "X"\ntarget = "C:\\\\x.exe"\n{extra}\n'
	with pytest.raises(RecipeError, match=message):
		load(write(tmp_path, "bad.toml", text))
