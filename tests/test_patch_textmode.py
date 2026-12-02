# Tests for the text-mode Setup patcher on a synthetic blue.sys: a PE with the stock palette and attribute registers appended, and for
# the palette's contrast. The real file is checked only under `pytest -m slow`, from the pinned ISO.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from pe_fixture import make_dib, make_pe

from reactos_liminal import patch_textmode
from reactos_liminal.fetch import has_hash
from reactos_liminal.patch_base import PatchError
from reactos_liminal.patch_textmode import (
	ATTRIBUTE_TAIL,
	IDENTITY_ATTRIBUTES,
	PALETTE_FILE,
	STOCK_ATTRIBUTES,
	STOCK_PALETTE,
	hex_colour,
	load_palette,
	palette_bytes,
	patch_blue,
	shown,
)
from reactos_liminal.patchers import run_patchers
from reactos_liminal.pe_resource import PeFile, pe_checksum
from reactos_liminal.recipe import load

REPO = Path(__file__).resolve().parent.parent


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def blue_sys(palettes: int = 1, registers: int = 1) -> bytes:
	data = bytearray(make_pe({1: make_dib(4, 4, 24)}))
	for _ in range(palettes):
		data += b"\xcc" * 5 + STOCK_PALETTE
	for _ in range(registers):
		data += b"\xcc" * 3 + STOCK_ATTRIBUTES + ATTRIBUTE_TAIL
	return bytes(data)


@pytest.fixture
def pinned(monkeypatch):
	"""A synthetic stock file, pinned as the stock sum, and the sum its patched copy must have."""
	stock = blue_sys()
	monkeypatch.setattr(patch_textmode, "STOCK_SHA256", sha(stock))
	expected = patch_blue(stock)
	monkeypatch.setattr(patch_textmode, "RESULT_SHA256", sha(expected))
	return stock, expected


@pytest.fixture
def disk(fat, tmp_path, pinned):
	stock = pinned[0]
	stock_file = tmp_path / "blue.sys"
	stock_file.write_bytes(stock)
	for folder in ("ReactOS", "ReactOS/system32", "ReactOS/system32/drivers"):
		fat.make_directory(folder)
	fat.copy_in(stock_file, "ReactOS/system32/drivers/blue.sys")
	scratch = tmp_path / "scratch"
	scratch.mkdir()
	return fat, scratch


def test_the_palette_and_the_nine_attribute_bytes_are_written_in_place(pinned):
	stock, expected = pinned
	palette = load_palette()
	assert len(expected) == len(stock)
	assert palette_bytes(palette) in expected and STOCK_PALETTE not in expected
	assert STOCK_ATTRIBUTES not in expected
	assert IDENTITY_ATTRIBUTES + ATTRIBUTE_TAIL in expected
	changed = [offset for offset in range(len(stock)) if stock[offset] != expected[offset]]
	attributes = stock.index(STOCK_ATTRIBUTES)
	assert [offset - attributes for offset in changed if attributes <= offset < attributes + 16] == [6, 8, 9, 10, 11, 12, 13, 14, 15]
	assert IDENTITY_ATTRIBUTES[6] == 0x06 and list(IDENTITY_ATTRIBUTES[8:]) == list(range(8, 16))


def test_the_pe_checksum_is_recomputed(pinned):
	stock, expected = pinned
	pe = PeFile(expected)
	assert int.from_bytes(expected[pe.checksum_offset : pe.checksum_offset + 4], "little") == pe_checksum(expected, pe.checksum_offset)
	assert expected[pe.checksum_offset : pe.checksum_offset + 4] != stock[pe.checksum_offset : pe.checksum_offset + 4]


def test_a_second_run_is_byte_identical(pinned):
	stock, expected = pinned
	assert patch_blue(stock) == expected == patch_blue(stock)


def test_the_patcher_writes_the_pinned_result_and_leaves_the_golden_disk(disk, pinned):
	fat, scratch = disk
	before = sha(fat.image.read_bytes())
	patched = run_patchers(["afterglow.textmode"], fat, Path("."), Path("."), scratch)
	assert [item.image_path for item in patched] == ["ReactOS/system32/drivers/blue.sys"]
	assert patched[0].local_file.read_bytes() == pinned[1]
	assert sha(fat.image.read_bytes()) == before


def test_another_blue_sys_is_refused(disk, tmp_path):
	fat, scratch = disk
	changed = tmp_path / "changed.sys"
	changed.write_bytes(blue_sys() + b"\0")
	fat.copy_in(changed, "ReactOS/system32/drivers/blue.sys")
	with pytest.raises(PatchError, match="refused"):
		run_patchers(["afterglow.textmode"], fat, Path("."), Path("."), scratch)


def test_a_patched_input_is_refused(pinned):
	_stock, expected = pinned
	with pytest.raises(PatchError, match="refused"):
		patch_blue(expected)


def test_a_one_byte_change_is_refused(pinned):
	stock, _expected = pinned
	altered = bytearray(stock)
	altered[-1] ^= 1
	with pytest.raises(PatchError, match="refused"):
		patch_blue(bytes(altered))


@pytest.mark.parametrize(
	"palettes, registers, what", [(0, 1, "palette table"), (2, 1, "palette table"), (1, 0, "attribute"), (1, 2, "attribute")]
)
def test_a_table_that_is_missing_or_repeated_is_refused(monkeypatch, palettes, registers, what):
	stock = blue_sys(palettes, registers)
	monkeypatch.setattr(patch_textmode, "STOCK_SHA256", sha(stock))
	with pytest.raises(PatchError, match=f"{what}.*not once"):
		patch_blue(stock)


def test_a_result_that_does_not_match_the_pin_is_refused(disk, monkeypatch):
	fat, scratch = disk
	monkeypatch.setattr(patch_textmode, "RESULT_SHA256", "0" * 64)
	with pytest.raises(PatchError, match="expected"):
		run_patchers(["afterglow.textmode"], fat, Path("."), Path("."), scratch)
	assert not (scratch / "blue-afterglow.sys").exists()


def test_the_pinned_sums_are_real_hashes():
	assert len(patch_textmode.STOCK_SHA256) == len(patch_textmode.RESULT_SHA256) == 64
	assert patch_textmode.STOCK_SHA256 != patch_textmode.RESULT_SHA256


def test_a_palette_whose_columns_disagree_is_refused(tmp_path):
	palette = json.loads(PALETTE_FILE.read_text())
	palette["entries"][1]["dac"] = [0, 0, 0]
	path = tmp_path / "bad.json"
	path.write_text(json.dumps(palette))
	with pytest.raises(PatchError, match="dac"):
		load_palette(path)
	palette = json.loads(PALETTE_FILE.read_text())
	palette["entries"][1]["shown"] = "#000000"
	path.write_text(json.dumps(palette))
	with pytest.raises(PatchError, match="shown"):
		load_palette(path)


def test_the_palette_has_the_sixteen_colours_setup_uses():
	entries = load_palette()["entries"]
	assert [entry["index"] for entry in entries] == list(range(16))
	assert len({entry["rgb"] for entry in entries}) >= 14
	# Setup's background is index 1 and must not be the stock blue; its text (7) and highlight (15) must differ.
	assert entries[1]["rgb"] != "#0000aa" and entries[7]["rgb"] != entries[15]["rgb"]
	assert len(palette_bytes(load_palette())) == 48


def luminance(colour: tuple[int, int, int]) -> float:
	channels = [value / 255 for value in colour]
	linear = [value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
	return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(foreground: tuple[int, int, int], background: tuple[int, int, int]) -> float:
	lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
	return (lighter + 0.05) / (darker + 0.05)


def test_every_pair_setup_draws_keeps_its_contrast_at_six_bits():
	palette = load_palette()
	by_name = {entry["name"]: hex_colour(entry["shown"]) for entry in palette["entries"]}
	pairs = palette["contrast"]
	assert {pair["use"] for pair in pairs} >= {"body text", "highlighted text", "status bar", "progress bar", "error on a box"}
	for pair in pairs:
		ratio = contrast(by_name[pair["foreground"]], by_name[pair["background"]])
		minimum = 4.5 if pair["use"] not in ("progress bar", "reboot countdown bar") else 3.0
		assert pair["minimum"] == minimum, pair["use"]
		assert ratio >= minimum, f"{pair['use']}: {ratio:.2f}:1 is under {minimum}:1"


def test_the_contrast_check_fails_on_a_low_contrast_pair():
	assert contrast((0x12, 0x17, 0x41), (0x00, 0x00, 0xAA)) < 3.0
	assert contrast(shown([63, 63, 63]), (0, 0, 0)) == pytest.approx(21.0)


WORK = os.environ.get("RL_TEST_WORK")


@pytest.mark.slow
def test_the_real_blue_sys_on_the_disc_patches_to_the_pinned_sum(tmp_path):
	pin = load(REPO / "recipes" / "afterglow.toml").section("inputs", "reactos_iso")
	iso = Path(WORK or "/nonexistent") / "dl" / pin["name"]
	if not has_hash(iso, pin["sha256"]) or shutil.which("xorriso") is None:
		pytest.skip(f"the pinned ISO is not at {iso}, or xorriso is missing")
	for path in patch_textmode.DISC_PATHS:
		out = tmp_path / path.replace("/", "_")
		subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", "/" + path, str(out)], check=True, capture_output=True)
		patched = patch_blue(out.read_bytes())
		assert sha(patched) == patch_textmode.RESULT_SHA256
