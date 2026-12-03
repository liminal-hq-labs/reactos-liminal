# Tests for the edits to the disc's tree: the guarded text edits, the install CD against the published disc, the second cabinet.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import difflib
import json
import os
import shutil
import struct
import subprocess
import zlib

import pytest
from iso_fixtures import FILES, FREELDR, make_tree, stock_sums

from reactos_liminal import isotree
from reactos_liminal.cabinet_payload import PayloadFile, load_payload, validate
from reactos_liminal.isobuild import IsoBuildError, check_tree_names, detect_writer, read_primary_tree, write_iso
from reactos_liminal.isotree import (
	apply_install,
	apply_menu,
	build_cabinet,
	changed_files,
	check_no_answers,
	insert_after,
	replace_line,
)


@pytest.fixture(autouse=True)
def synthetic_stock(monkeypatch):
	monkeypatch.setattr(isotree, "STOCK_SUMS", stock_sums())


def test_a_line_is_replaced_once_and_keeps_its_line_ending():
	assert replace_line(b"a=1\r\nb=2\r\n", b"b=", b"b=9") == b"a=1\r\nb=9\r\n"
	assert replace_line(b"a=1\nb=2", b"b=", b"b=9") == b"a=1\nb=9"
	with pytest.raises(IsoBuildError, match="found 0"):
		replace_line(b"a=1\n", b"c=", b"c=9")
	with pytest.raises(IsoBuildError, match="found 2"):
		replace_line(b"a=1\na=2\n", b"a=", b"a=9")


def test_a_line_is_added_after_another():
	assert (
		insert_after(b"x\r\nCabinet = a.cab\r\ny\r\n", b"Cabinet = a", b"Cabinet = b.cab")
		== b"x\r\nCabinet = a.cab\r\nCabinet = b.cab\r\ny\r\n"
	)


def test_the_menu_text_carries_the_afterglow_name_and_the_default_stays_live(tmp_path):
	tree = make_tree(tmp_path)
	apply_menu(tree)
	text = (tree / "freeldr.ini").read_bytes().decode()
	assert "TitleText=ReactOS (Afterglow) Boot Media\r\n" in text
	assert 'Setup="ReactOS (Afterglow) Setup (Text Mode)"\r\n' in text
	assert 'LiveImg="ReactOS (Afterglow) Live Environment (Graphics Mode)"\r\n' in text
	assert "DefaultOS=LiveImg\r\n" in text


def test_the_menu_edit_refuses_a_menu_it_does_not_know(tmp_path):
	tree = make_tree(tmp_path)
	(tree / "freeldr.ini").write_bytes(b"[FREELOADER]\r\nDefaultOS=LiveImg\r\n")
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		apply_menu(tree)


def test_the_install_cd_and_the_published_disc_differ_in_exactly_three_files(tmp_path):
	published = make_tree(tmp_path / "published")
	install = make_tree(tmp_path / "install")
	for tree in (published, install):
		apply_menu(tree)
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\nAutoPartition = 1\r\n")
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]
	assert b"DefaultOS=Setup\r\n" in (install / "freeldr.ini").read_bytes()
	assert b'SetupDebugOptions = "/NODEBUG"\r\n' in (install / "i386/txtsetup.sif").read_bytes()
	assert (install / "i386/unattend.inf").read_bytes() == b"[Unattend]\nUnattendSetupEnabled = yes\nAutoPartition = 1\n"


def test_the_answers_are_never_allowed_on_the_published_disc(tmp_path):
	published = make_tree(tmp_path / "published")
	apply_menu(published)
	check_no_answers(published)
	install = make_tree(tmp_path / "install")
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	with pytest.raises(IsoBuildError, match="unattend.inf is not the stock file"):
		check_no_answers(install)
	# the answers file is stock but Setup was made the default entry: still the install CD
	mixed = make_tree(tmp_path / "mixed")
	(mixed / "freeldr.ini").write_bytes(replace_line((mixed / "freeldr.ini").read_bytes(), b"DefaultOS=", b"DefaultOS=Setup"))
	with pytest.raises(IsoBuildError, match="install CD"):
		check_no_answers(mixed)


@pytest.mark.skipif(shutil.which("xorriso") is None, reason="needs xorriso")
def test_a_disc_whose_edited_files_are_not_the_stock_ones_is_refused(tmp_path, monkeypatch):
	tree = make_tree(tmp_path / "src")
	iso = tmp_path / "stock.iso"
	subprocess.run(["xorriso", "-as", "mkisofs", "-iso-level", "4", "-o", str(iso), str(tree)], check=True, capture_output=True)
	destination = tmp_path / "extracted"
	isotree.stock_tree(iso, destination)
	assert (destination / "freeldr.ini").is_file()
	shutil.rmtree(destination)
	monkeypatch.setitem(isotree.STOCK_SUMS, "i386/txtsetup.sif", "0" * 64)
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		isotree.stock_tree(iso, tmp_path / "extracted-again")
	assert not (tmp_path / "extracted-again").exists()


def test_the_install_cd_and_the_published_disc_differ_only_in_the_answer_files(tmp_path):
	"""With the second cabinet and every Setup edit on both, the trees still differ in exactly the three answer files."""
	published = make_tree(tmp_path / "published")
	install = make_tree(tmp_path / "install")
	for tree in (published, install):
		apply_menu(tree)
		(tree / "i386/agreg.inf").write_bytes(isotree.agreg_inf("cmd.exe /c echo hi"))
		isotree.add_cabinet_line(tree)
		isotree.add_hive_inf(tree, verify=False)
		isotree.remove_source_files(tree, ["wallpaper.bmp"])
		isotree.edit_shell(tree, [(b"DefaultThemesOff", b"DefaultThemesOff = yes")])
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]
	check_no_answers(published)


def test_check_no_answers_accepts_shell_edits_and_refuses_the_rest(tmp_path):
	tree = make_tree(tmp_path)
	isotree.edit_shell(tree, [(b"DefaultThemesOff", b"DefaultThemesOff = yes")])
	check_no_answers(tree)
	path = tree / "i386/unattend.inf"
	stock = path.read_bytes()
	path.write_bytes(stock.replace(b"UnattendSetupEnabled = no", b"UnattendSetupEnabled = yes"))
	with pytest.raises(IsoBuildError, match="not the stock file"):
		check_no_answers(tree)
	path.write_bytes(stock + b"[GuiRunOnce]\r\ncmd.exe\r\n")
	with pytest.raises(IsoBuildError, match="GuiRunOnce"):
		check_no_answers(tree)
	path.write_bytes(stock.replace(b";[GuiRunOnce]", b"[GuiRunOnce]"))
	with pytest.raises(IsoBuildError, match="not the stock file"):
		check_no_answers(tree)


def test_the_new_files_pass_the_freeldr_name_check(tmp_path):
	tree = make_tree(tmp_path)
	(tree / "i386/afterglow.cab").write_bytes(b"MSCF")
	(tree / "i386/afterglow.inf").write_bytes(b"x")
	(tree / "i386/agreg.inf").write_bytes(b"x")
	(tree / "reactos/system32/agntoskr.exe").write_bytes(b"MZ")
	check_tree_names(tree)
	(tree / "i386" / ("x" * 32)).write_bytes(b"x")
	with pytest.raises(IsoBuildError, match="too long"):
		check_tree_names(tree)


def test_the_cabinet_line_goes_in_once_after_the_stock_one_and_only_into_a_stock_file(tmp_path):
	tree = make_tree(tmp_path)
	isotree.add_cabinet_line(tree)
	assert b"Cabinet = reactos.cab\r\nCabinet = afterglow.cab\r\n" in (tree / "i386/txtsetup.sif").read_bytes()
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		isotree.add_cabinet_line(tree)
	with pytest.raises(IsoBuildError, match="already names"):
		isotree.add_cabinet_line(tree, verify=False)


def test_the_hive_line_goes_at_the_end_of_the_install_section_only(tmp_path):
	tree = make_tree(tmp_path)
	isotree.add_hive_inf(tree)
	text = (tree / "i386/txtsetup.sif").read_bytes().decode()
	assert text.startswith(
		"[HiveInfs.Install]\r\n; Called HiveInfs.Fresh\r\nAddReg = caroots.inf,AddReg\r\nAddReg = registry.inf,AddReg\r\n"
		"AddReg = agreg.inf,AddReg\r\n\r\n[HiveInfs.Upgrade]\r\n"
	)
	assert text.count("agreg.inf") == 1
	with pytest.raises(IsoBuildError, match="already holds"):
		isotree.add_hive_inf(tree, verify=False)
	(tree / "i386/txtsetup.sif").write_bytes(b"[Cabinets]\r\n")
	with pytest.raises(IsoBuildError, match="not the file"):
		isotree.add_hive_inf(tree)
	with pytest.raises(IsoBuildError, match="found 0"):
		isotree.add_hive_inf(tree, verify=False)


def test_agreg_inf_is_the_run_once_text_given():
	assert isotree.agreg_inf('cmd /c "x"') == (
		b'[Version]\r\nSignature = "$Windows NT$"\r\n\r\n[AddReg]\r\n'
		b'HKLM,"Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce","AfterglowSetup",0x00000000,"cmd /c ""x"""\r\n'
	)
	with pytest.raises(IsoBuildError):
		isotree.agreg_inf("")


def test_reactos_inf_entries_are_removed_by_name_and_each_must_be_there_once(tmp_path):
	tree = make_tree(tmp_path)
	isotree.remove_source_files(tree, ["Wallpaper.BMP", "calc.exe"])
	assert (tree / "i386/reactos.inf").read_bytes().decode() == FILES["i386/reactos.inf"].decode().replace("calc.exe=2\r\n", "").replace(
		"wallpaper.bmp=1\r\n", ""
	)
	with pytest.raises(IsoBuildError, match="not the file ReactOS"):
		isotree.remove_source_files(tree, ["readme.txt"])
	two = make_tree(tmp_path / "two")
	path = two / "i386/reactos.inf"
	path.write_bytes(path.read_bytes().replace(b"calc.exe=2", b"readme.txt=2"))
	with pytest.raises(IsoBuildError, match="found 2"):
		isotree.remove_source_files(two, ["readme.txt"], verify=False)
	isotree.remove_source_files(two, ["readme.txt=2"], verify=False)
	assert path.read_bytes().count(b"readme.txt") == 1
	with pytest.raises(IsoBuildError, match="found 0"):
		isotree.remove_source_files(tree, ["missing.exe"], verify=False)
	with pytest.raises(IsoBuildError, match="found 0"):
		isotree.remove_source_files(tree, ["name"], verify=False)  # only [SourceFiles] is searched


def test_the_shell_hook_changes_only_the_shell_section(tmp_path):
	tree = make_tree(tmp_path)
	isotree.edit_shell(tree, [(b"DefaultThemesOff", b"DefaultThemesOff = yes")])
	assert (tree / "i386/unattend.inf").read_bytes() == FILES["i386/unattend.inf"].replace(
		b"DefaultThemesOff = no", b"DefaultThemesOff = yes"
	)
	with pytest.raises(IsoBuildError, match="found 0"):
		isotree.edit_shell(tree, [(b"Nope", b"Nope=1")], verify=False)


def test_a_stock_check_of_the_second_cabinet_edits_runs_before_any_edit(tmp_path):
	tree = make_tree(tmp_path)
	(tree / "i386/txtsetup.sif").write_bytes(b"[Cabinets]\r\nCabinet = reactos.cab\r\n")
	with pytest.raises(IsoBuildError, match="not the file"):
		isotree.apply_second_cabinet(tree, [PayloadFile("\\", "a.txt", b"x")], 0, tmp_path / "s", "cmd")
	assert not (tree / "i386/afterglow.cab").exists()


def test_the_payload_refuses_two_different_files_with_one_name_and_bad_names():
	validate([PayloadFile("\\Sounds", "a.wav", b"1"), PayloadFile("\\Other", "A.WAV", b"1")])
	with pytest.raises(IsoBuildError, match="two different files"):
		validate([PayloadFile("\\Sounds", "a.wav", b"1"), PayloadFile("system32", "a.wav", b"2")])
	with pytest.raises(IsoBuildError, match="spelled"):
		validate([PayloadFile("\\Sounds", "a", b"1"), PayloadFile("\\sounds", "b", b"1")])
	with pytest.raises(IsoBuildError, match="plain file name"):
		validate([PayloadFile("\\", "../a", b"1")])
	with pytest.raises(IsoBuildError, match="plain file name"):
		validate([PayloadFile("\\", "-a", b"1")])
	with pytest.raises(IsoBuildError, match="no '..'"):
		validate([PayloadFile("a\\..\\b", "a", b"1")])
	with pytest.raises(IsoBuildError, match="at least one file"):
		validate([])


def test_a_payload_loads_from_json(tmp_path):
	(tmp_path / "tune.wav").write_bytes(b"RIFF")
	(tmp_path / "p.json").write_text(json.dumps({"files": [{"directory": "\\Sounds", "name": "tune.wav", "source": "tune.wav"}]}))
	assert load_payload(tmp_path / "p.json") == [PayloadFile("\\Sounds", "tune.wav", b"RIFF")]
	(tmp_path / "bad.json").write_text(json.dumps({"files": [{"name": "x"}]}))
	with pytest.raises(IsoBuildError, match="needs"):
		load_payload(tmp_path / "bad.json")


needs_cab = pytest.mark.skipif(shutil.which("gcab") is None, reason="needs gcab")

PAYLOAD = [
	PayloadFile("\\Sounds", "tune.wav", bytes(range(256)) * 600),
	PayloadFile("\\LICENSES", "COPYING.txt", b"licence text\r\n"),
	PayloadFile("system32", "My File.dll", b"MZ" + b"abcdefgh" * 30000),
	PayloadFile("\\Sounds", "My File.dll", b"MZ" + b"abcdefgh" * 30000),
	PayloadFile("system32", "a.dll", b"MZ" * 50),
]
LISTING = (
	b'[Version]\r\nSignature = "$Windows NT$"\r\n\r\n[Directories]\r\n1 = "\\LICENSES"\r\n2 = "\\Sounds"\r\n3 = system32\r\n\r\n'
	b'[SourceFiles]\r\na.dll=3\r\nCOPYING.txt=1\r\n"My File.dll"=2\r\n"My File.dll"=3\r\ntune.wav=2\r\n'
)


def cabinet_blocks(cabinet: bytes) -> list[bytes]:
	"""Each MSZIP block's data, inflated with a fresh decoder and no history."""
	signature, _, size, _, _, _, _, _, folders, files, flags, _, _ = struct.unpack("<4sIIIIIBBHHHHH", cabinet[:36])
	assert signature == b"MSCF" and size == len(cabinet) and folders == 1 and files > 0 and flags == 0
	data_offset, block_count, method = struct.unpack("<IHH", cabinet[36:44])
	assert method == 1  # MSZIP
	blocks = []
	position = data_offset
	for _ in range(block_count):
		_, compressed, uncompressed = struct.unpack("<IHH", cabinet[position : position + 8])
		payload = cabinet[position + 8 : position + 8 + compressed]
		assert payload[:2] == b"CK"
		inflated = zlib.decompressobj(-15).decompress(payload[2:])
		assert len(inflated) == uncompressed
		blocks.append(inflated)
		position += 8 + compressed
	assert position == len(cabinet)
	return blocks


@needs_cab
def test_the_second_cabinet_lists_every_directory_and_one_source_under_several_ids(tmp_path):
	cabinet, listing = build_cabinet(PAYLOAD, 1756425600, tmp_path / "one")
	assert cabinet[:4] == b"MSCF"
	assert listing == LISTING


@needs_cab
def test_the_cabinet_holds_each_file_once_and_its_blocks_inflate_alone(tmp_path):
	cabinet, _ = build_cabinet(PAYLOAD, 1756425600, tmp_path / "one")
	blocks = cabinet_blocks(cabinet)
	assert len(blocks) > 1  # the payload spans several 32 KiB blocks
	unique = {entry.name: entry.data for entry in PAYLOAD}
	assert b"".join(blocks) == b"".join(unique[name] for name in sorted(unique, key=str.casefold))
	if shutil.which("cabextract"):
		(tmp_path / "cab").write_bytes(cabinet)
		listed = subprocess.run(["cabextract", "-l", str(tmp_path / "cab")], capture_output=True, text=True, check=True).stdout
		names = sorted(
			line.split("|")[-1].strip() for line in listed.splitlines() if line.count("|") == 2 and line.split("|")[-1].strip() != "Name"
		)
		assert names == sorted(unique)


@needs_cab
def test_the_cabinet_is_the_same_each_time(tmp_path):
	if isotree.cabinet_writer_identity() != isotree.CABINET_WRITER_PIN:
		pytest.skip(f"needs the pinned {isotree.CABINET_WRITER_PIN}; {isotree.cabinet_writer_identity()} is installed")
	assert build_cabinet(PAYLOAD, 1756425600, tmp_path / "one") == build_cabinet(PAYLOAD, 1756425600, tmp_path / "two")


@needs_cab
def test_a_cabinet_refuses_two_different_files_of_one_name(tmp_path):
	with pytest.raises(IsoBuildError, match="two different files"):
		build_cabinet([PayloadFile("a", "x", b"1"), PayloadFile("b", "x", b"2")], 0, tmp_path)


@needs_cab
def test_the_cabinet_goes_on_the_disc_after_the_stock_one(tmp_path):
	tree = make_tree(tmp_path)
	before = (tree / "i386" / "reactos.cab").read_bytes()
	isotree.apply_second_cabinet(tree, PAYLOAD, 0, tmp_path / "scratch", "cmd.exe /c echo hi")
	text = (tree / "i386/txtsetup.sif").read_bytes().decode()
	assert "Cabinet = reactos.cab\r\nCabinet = afterglow.cab\r\n" in text
	assert "AddReg = registry.inf,AddReg\r\nAddReg = agreg.inf,AddReg\r\n" in text
	assert (tree / "i386/afterglow.cab").is_file() and (tree / "i386/afterglow.inf").read_bytes() == LISTING
	assert b"RunOnce" in (tree / "i386/agreg.inf").read_bytes()
	assert (tree / "i386/reactos.cab").read_bytes() == before == FILES["i386/reactos.cab"]
	check_tree_names(tree)


def test_the_pinned_cabinet_writer_is_reported():
	assert isotree.CABINET_WRITER_PIN == "gcab 1.6"
	if shutil.which("gcab"):
		assert isotree.cabinet_writer_identity().startswith("gcab ")


def test_the_install_disc_boots_the_new_names_and_the_answers_are_on_it(tmp_path):
	try:
		writer = detect_writer()
	except IsoBuildError:
		pytest.skip("needs an ISO writer")
	tree = make_tree(tmp_path)
	apply_menu(tree)
	apply_install(tree, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	out = write_iso(tree, tmp_path / "install.iso", tmp_path / "scratch", writer, 1756425600)
	assert "i386/unattend.inf" in read_primary_tree(out)


DISPLAY_DIFF = [
	"-TitleText=ReactOS Boot Media",
	"+TitleText=ReactOS (Afterglow) Boot Media",
	"+SelectedColor=Brown",
	"+SelectedTextColor=Black",
	"+TimeText=Starting the selected entry in %d s",
]


def changed_lines(before: bytes, after: bytes) -> list[str]:
	"""The lines a diff adds and removes, without the file headers and context."""
	diff = difflib.unified_diff(before.decode().splitlines(), after.decode().splitlines(), lineterm="", n=0)
	return [line for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---"))]


def test_the_display_section_gets_the_gold_bar_keys_at_its_end(tmp_path):
	tree = make_tree(tmp_path)
	apply_menu(tree)
	after = (tree / "freeldr.ini").read_bytes()
	menu_lines = [line for line in changed_lines(FREELDR.encode(), after) if "Setup" not in line and "LiveImg" not in line]
	assert menu_lines == DISPLAY_DIFF
	assert after.decode().startswith(
		"[FREELOADER]\r\nDefaultOS=LiveImg\r\nTimeOut=3\r\n\r\n[Display]\r\nTitleText=ReactOS (Afterglow) Boot Media\r\nMinimalUI=Yes\r\n"
		"SelectedColor=Brown\r\nSelectedTextColor=Black\r\nTimeText=Starting the selected entry in %d s\r\n\r\n[Operating Systems]\r\n"
	)


def test_the_display_edits_refuse_a_file_that_was_already_edited(tmp_path, monkeypatch):
	tree = make_tree(tmp_path)
	apply_menu(tree)
	# a second run sees an edited file: the checksum guard refuses it
	with pytest.raises(IsoBuildError, match="not the file ReactOS 0.4.16 ships"):
		apply_menu(tree)
	# the checksum guard alone is not all: a stock-sum file that already holds a key is refused too
	held = FREELDR.replace("MinimalUI=Yes\r\n", "MinimalUI=Yes\r\nSelectedColor=Red\r\n").encode()
	with pytest.raises(IsoBuildError, match="already holds SelectedColor"):
		isotree.add_display_keys(held)
	two = FREELDR.replace("[Operating Systems]", "[Display]\r\n[Operating Systems]").encode()
	with pytest.raises(IsoBuildError, match="expected one section"):
		isotree.add_display_keys(two)


def test_both_discs_get_the_same_menu_look(tmp_path):
	published = make_tree(tmp_path / "published")
	install = make_tree(tmp_path / "install")
	for tree in (published, install):
		apply_menu(tree)
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	shared = [line for line in changed_lines(FREELDR.encode(), (published / "freeldr.ini").read_bytes()) if line.startswith("+")]
	for line in shared:
		assert line.encode().removeprefix(b"+") + b"\r\n" in (install / "freeldr.ini").read_bytes()
	assert changed_lines((published / "freeldr.ini").read_bytes(), (install / "freeldr.ini").read_bytes()) == [
		"-DefaultOS=LiveImg",
		"+DefaultOS=Setup",
	]
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]


LIVE_RESULT = (
	"[LiveImg]\r\nBootType=Windows2003\r\nSystemPath=\\reactos\r\nOptions=/FASTDETECT /MININT\r\nKernel=agntoskr.exe\r\n\r\n"
	"[LiveImg_Stock]\r\nBootType=Windows2003\r\nSystemPath=\\reactos\r\nOptions=/FASTDETECT /MININT\r\n\r\n"
	"[LiveImg_RamDisk]\r\n"
)


def test_the_live_entry_starts_the_logo_kernel_and_the_stock_entry_stays(tmp_path):
	tree = make_tree(tmp_path)
	apply_menu(tree)
	isotree.apply_live_kernel(tree, b"MZ" + b"logo" * 10)
	text = (tree / "freeldr.ini").read_bytes().decode()
	assert LIVE_RESULT in text
	assert (
		'LiveImg_RamDisk="ReactOS (Afterglow) Live Environment - RamDisk"\r\nLiveImg_Stock="ReactOS (Afterglow) Live Environment - stock boot logo"\r\n'
		in text
	)
	assert "DefaultOS=LiveImg\r\n" in text
	assert text.count("Kernel=") == 1
	assert (tree / "reactos/system32/agntoskr.exe").read_bytes() == b"MZ" + b"logo" * 10
	check_no_answers(tree)
	check_tree_names(tree)


def test_the_live_kernel_is_the_same_on_both_discs(tmp_path):
	published = make_tree(tmp_path / "published")
	install = make_tree(tmp_path / "install")
	for tree in (published, install):
		apply_menu(tree)
		isotree.apply_live_kernel(tree, b"MZkernel")
	apply_install(install, b"[Unattend]\r\nUnattendSetupEnabled = yes\r\n")
	assert changed_files(published, install) == ["freeldr.ini", "i386/txtsetup.sif", "i386/unattend.inf"]


def test_the_live_kernel_edit_refuses_a_tree_it_does_not_know(tmp_path):
	tree = make_tree(tmp_path)
	apply_menu(tree)
	with pytest.raises(IsoBuildError, match="not an executable"):
		isotree.apply_live_kernel(tree, b"nope")
	isotree.apply_live_kernel(tree, b"MZkernel")
	with pytest.raises(IsoBuildError, match="already in the tree"):
		isotree.apply_live_kernel(tree, b"MZkernel")
	other = make_tree(tmp_path / "other")
	apply_menu(other)
	shutil.rmtree(other / "reactos/system32/drivers")
	(other / "reactos/system32/agntoskr.exe").unlink(missing_ok=True)
	path = other / "freeldr.ini"
	path.write_bytes(path.read_bytes().replace(b"Options=/FASTDETECT /MININT\r\n", b"Options=/FASTDETECT /MININT\r\nKernel=x.exe\r\n", 1))
	with pytest.raises(IsoBuildError, match="already names a kernel"):
		isotree.apply_live_kernel(other, b"MZkernel")
	assert not (other / "reactos/system32/agntoskr.exe").exists()
	missing = make_tree(tmp_path / "missing")
	apply_menu(missing)
	shutil.rmtree(missing / "reactos/system32")
	with pytest.raises(IsoBuildError, match="has no reactos/system32 folder"):
		isotree.apply_live_kernel(missing, b"MZkernel")


def test_the_live_kernel_never_writes_through_a_hard_link(tmp_path):
	tree = make_tree(tmp_path)
	kernel = tree / "reactos/system32/ntoskrnl.exe"
	link = tree / "i386/ntoskrnl.exe"
	os.link(kernel, link)
	apply_menu(tree)
	isotree.apply_live_kernel(tree, b"MZlogo")
	assert kernel.read_bytes() == link.read_bytes() == FILES["reactos/system32/ntoskrnl.exe"]
	assert os.path.samefile(kernel, link)
	assert not os.path.samefile(tree / "reactos/system32/agntoskr.exe", kernel)
	# a name that is already a link to the stock kernel is refused rather than written through
	other = make_tree(tmp_path / "other")
	apply_menu(other)
	os.link(other / "reactos/system32/ntoskrnl.exe", other / "reactos/system32/agntoskr.exe")
	with pytest.raises(IsoBuildError, match="already in the tree"):
		isotree.apply_live_kernel(other, b"MZlogo")
	assert (other / "reactos/system32/ntoskrnl.exe").read_bytes() == FILES["reactos/system32/ntoskrnl.exe"]
