# The text-mode Setup patcher: Afterglow's 16 colours in the VGA palette of `blue.sys`, the console driver text-mode Setup draws through.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Text-mode Setup (`usetup`, shipped as `smss.exe`) names its colours as VGA text attribute indexes (blue background, grey text, white
# highlights, a yellow progress bar). What those indexes look like is set by `blue.sys` (`drivers/setup/blue/blue.c`, 0.4.16), which
# programs the DAC from a 16-entry `DefaultPalette[]` of 8-bit RGB (shifted right by two, because the DAC keeps six bits per channel).
# That table is not enough on its own: the attribute registers in `VidpMode3Regs` send index 6 to DAC entry 0x14 and indexes 8 to 15
# to entries 0x38 to 0x3F, and the driver only writes DAC entries 0 to 15, so those nine indexes would keep whatever the firmware left.
# The patcher writes the palette over `DefaultPalette[]` and sets those nine attribute bytes to 0x06 and 0x08 to 0x0F, so every index
# shows its own entry. It edits in place at the same size and recomputes the PE checksum; the input must be exactly the 0.4.16 file,
# each table must occur once in it, and the result must match the pinned sum. The palette is `textmode_palette.json`.
#
# The same file is on the install disc twice (`i386/system32/drivers/blue.sys` for Setup, `reactos/system32/drivers/blue.sys` for the
# live system) and on an installed disk (`ReactOS/system32/drivers/blue.sys`), all byte for byte the stock file.
import hashlib
import json
from pathlib import Path

from .fetch import sha256_file
from .log import log
from .mtools import FatImage
from .patch_base import PatchedFile, PatchError, is_trimmed
from .pe_resource import PeError, PeFile, pe_checksum

PATH = "ReactOS/system32/drivers/blue.sys"
DISC_PATHS = ("i386/system32/drivers/blue.sys", "reactos/system32/drivers/blue.sys")
PALETTE_FILE = Path(__file__).resolve().parent / "textmode_palette.json"
# The ReactOS 0.4.16 blue.sys, the one file this patcher accepts.
STOCK_SHA256 = "cd5431d0637a7be4e91a71f811191d87fa3c15fba1984f142f20f7f176d41ad1"
# The result for the palette in `textmode_palette.json`. A different palette gives a different sum.
RESULT_SHA256 = "1616d0bce8b8af8937e200e70b9c77431c25cff0ec5f0cd24dc8c1bb38472f70"
# `DefaultPalette[]` as stock: 16 entries of (red, green, blue), the usual VGA colours.
STOCK_COLOURS = (
	(0x00, 0x00, 0x00), (0x00, 0x00, 0xC0), (0x00, 0xC0, 0x00), (0x00, 0xC0, 0xC0), (0xC0, 0x00, 0x00), (0xC0, 0x00, 0xC0),
	(0xC0, 0xC0, 0x00), (0xC0, 0xC0, 0xC0), (0x80, 0x80, 0x80), (0x00, 0x00, 0xFF), (0x00, 0xFF, 0x00), (0x00, 0xFF, 0xFF),
	(0xFF, 0x00, 0x00), (0xFF, 0x00, 0xFF), (0xFF, 0xFF, 0x00), (0xFF, 0xFF, 0xFF),
)  # fmt: skip
STOCK_PALETTE = bytes(value for colour in STOCK_COLOURS for value in colour)
# The attribute controller's 16 palette registers as stock (index 6 to 0x14, 8 to 15 to 0x38 to 0x3F), then the registers that follow
# them (mode control, overscan, plane enable, pixel panning, colour select), which make the block unique.
STOCK_ATTRIBUTES = bytes([0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x14, 0x07, 0x38, 0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F])
ATTRIBUTE_TAIL = bytes([0x0C, 0x00, 0x0F, 0x08, 0x00])
IDENTITY_ATTRIBUTES = bytes(range(16))


def load_palette(path: Path = PALETTE_FILE) -> dict:
	"""The palette file, checked: 16 entries in index order whose `dac` is `rgb >> 2` and whose `shown` is what the DAC displays."""
	try:
		palette = json.loads(path.read_text(encoding="utf-8"))
		entries = palette["entries"]
		if [entry["index"] for entry in entries] != list(range(16)):
			raise PatchError(f"{path.name}: expected 16 entries, indexes 0 to 15 in order")
		for entry in entries:
			rgb = hex_colour(entry["rgb"])
			dac = [channel >> 2 for channel in rgb]
			if entry["dac"] != dac:
				raise PatchError(f"{path.name}: entry {entry['index']} ({entry['name']}) has dac {entry['dac']}, expected {dac}")
			if hex_colour(entry["shown"]) != shown(dac):
				raise PatchError(f"{path.name}: entry {entry['index']} ({entry['name']}) has the wrong shown colour")
	except (OSError, ValueError, KeyError, TypeError) as error:
		raise PatchError(f"{path.name}: {error}") from error
	return palette


def hex_colour(text: str) -> tuple[int, int, int]:
	if len(text) != 7 or text[0] != "#":
		raise ValueError(f"{text!r} is not a #rrggbb colour")
	return (int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))


def shown(dac: list[int]) -> tuple[int, int, int]:
	"""What the screen displays for six-bit channel values: the value in the top six bits, the low two set when it is odd."""
	return tuple((value << 2) | (3 if value & 1 else 0) for value in dac)  # type: ignore[return-value]


def palette_bytes(palette: dict) -> bytes:
	"""The 48 bytes of `DefaultPalette[]`: each channel's six-bit value in the top six bits, which the driver shifts back down."""
	return bytes(value << 2 for entry in palette["entries"] for value in entry["dac"])


def patch_blue(stock: bytes, palette: dict | None = None) -> bytes:
	"""A copy of the stock blue.sys with the palette written over `DefaultPalette[]` and the attribute registers set to the identity."""
	if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
		raise PatchError("refused: blue.sys is not the ReactOS 0.4.16 file this patcher was written for")
	table = palette_bytes(palette if palette is not None else load_palette())
	attributes = STOCK_ATTRIBUTES + ATTRIBUTE_TAIL
	for name, pattern in (("palette table", STOCK_PALETTE), ("attribute registers", attributes)):
		if stock.count(pattern) != 1:
			raise PatchError(f"the {name} occurs {stock.count(pattern)} times in blue.sys, not once; refused")
	data = bytearray(stock)
	start = stock.index(STOCK_PALETTE)
	data[start : start + len(table)] = table
	start = stock.index(attributes)
	data[start : start + 16] = IDENTITY_ATTRIBUTES
	try:
		checksum_offset = PeFile(data).checksum_offset
	except PeError as error:
		raise PatchError(f"blue.sys: {error}") from error
	data[checksum_offset : checksum_offset + 4] = pe_checksum(data, checksum_offset).to_bytes(4, "little")
	return bytes(data)


def afterglow_textmode_patch(golden: FatImage, source_tree: Path, files: Path, scratch: Path) -> list[PatchedFile]:
	"""Patch a copy of the guest's blue.sys with the Afterglow text-mode palette; refuse any other blue.sys."""
	if is_trimmed(PATH):
		log("patch", "   afterglow.textmode: blue.sys is trimmed, left alone")
		return []
	stock = scratch / "blue.sys"
	golden.copy_out(PATH, stock)
	patched = scratch / "blue-afterglow.sys"
	patched.write_bytes(patch_blue(stock.read_bytes()))
	result = sha256_file(patched)
	if result != RESULT_SHA256:
		patched.unlink(missing_ok=True)
		raise PatchError(f"patched blue.sys is {result}, expected {RESULT_SHA256}")
	log("patch", f"   afterglow.textmode: blue.sys patched ({result})")
	return [PatchedFile(PATH, patched)]
