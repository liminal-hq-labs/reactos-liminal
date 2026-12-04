# Tests for the stock-against-patched icon size check (`rl icon-sizes`), on synthetic DLLs.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import json
from pathlib import Path

from pe_fixtures import dib, ico, make_dll

from reactos_liminal import icon_sizes, patch_family, patch_icons

SNDVOL = "ReactOS/system32/sndvol32.exe"


class FakeDisk:
	"""The two methods of `FatImage` the survey uses, over a dict of path to bytes."""

	def __init__(self, files: dict[str, bytes]):
		self.files = files

	def exists(self, path: str) -> bool:
		return path in self.files

	def read(self, path: str) -> bytes:
		return self.files[path]


def stock_sndvol() -> bytes:
	"""A Volume Control like the stock one: the title icon at three sizes, the two balance speakers at 16 px (4, 8 and 32 bits)."""
	frames = {index: dib(16, index) for index in range(1, 13)}
	groups = {
		301: [(1, 48, 32), (2, 32, 32), (3, 16, 32)],
		302: [(4, 16, 4), (5, 16, 8), (6, 16, 32)],
		303: [(7, 16, 4), (8, 16, 8), (9, 16, 32)],
		304: [(10, 32, 32), (11, 32, 8)],
	}
	return make_dll(groups, frames)


def test_group_sizes_lists_the_distinct_widths_of_each_group():
	assert icon_sizes.group_sizes(stock_sndvol()) == {301: (16, 32, 48), 302: (16,), 303: (16,), 304: (32,)}


def test_the_patched_balance_speakers_are_not_a_risk():
	stock = stock_sndvol()
	patched, _ = patch_icons.patch_icon_groups(stock, {301: ico(0x20), 302: ico(0x20), 303: ico(0x20), 304: ico(0x20)})
	found, skipped = icon_sizes.survey(FakeDisk({SNDVOL: stock}), FakeDisk({SNDVOL: patched}), [SNDVOL])
	assert not skipped
	assert not any(group.risk for group in found)
	assert {group.group: group.patched for group in found if group.group in (302, 303)} == {}  # 16 px in, 16 px out: unchanged sizes
	assert [(group.group, group.gained) for group in found] == [(304, (16,))]  # a 32 px group is welcome to a 16 px frame


def test_a_16_px_group_that_holds_larger_frames_is_a_risk_and_is_reported():
	"""What the patcher wrote before small groups were kept small: 48, 32 and 16 px in a group the stock file holds at 16 only."""
	stock = stock_sndvol()
	frames = {index: dib(16, index) for index in range(1, 13)}
	wide = make_dll({301: [(1, 48, 32), (2, 32, 32), (3, 16, 32)], 302: [(4, 48, 32), (5, 32, 32), (6, 16, 32)]}, frames)
	found, _ = icon_sizes.survey(FakeDisk({SNDVOL: stock}), FakeDisk({SNDVOL: wide}), [SNDVOL])
	risks = [group for group in found if group.risk]
	assert [(group.path, group.group, group.stock, group.patched) for group in risks] == [(SNDVOL, 302, (16,), (16, 32, 48))]
	text = icon_sizes.render(found, [])
	assert "1 at risk" in text and f"`{SNDVOL}` group 302: 16 -> 16+32+48" in text


def test_a_file_missing_from_either_disk_is_listed_as_not_compared():
	found, skipped = icon_sizes.survey(FakeDisk({}), FakeDisk({SNDVOL: stock_sndvol()}), [SNDVOL])
	assert found == [] and skipped == [f"{SNDVOL}: not on both disks"]
	assert "## Not compared" in icon_sizes.render(found, skipped)


def test_the_sndvol32_stock_hash_and_its_pinned_result_are_in_the_tables():
	"""The guard on the real file is the stock hash in `icon_families.json`; the pin is the result with the 16 px balance speakers."""
	listed = {file_spec["path"]: file_spec for family in patch_family.load_families().values() for file_spec in family["files"]}
	assert listed[SNDVOL]["stock_sha256"] == "22c72feebf88dcdbc2f11054d6add67cd79865c98853bfc4f5db28bea872b8ce"
	pins = json.loads((Path(patch_family.PINS_FILE)).read_text())["families"]["program-icons"]
	results = {file_name: sha for by_file in pins.values() for file_name, sha in by_file.items() if file_name == SNDVOL}
	assert len(results) == 1 and len(next(iter(results.values()))) == 64


def test_the_patched_paths_start_with_shell32_and_name_every_family_file():
	families = patch_family.load_families()
	paths = icon_sizes.patched_paths(families)
	assert paths[0] == patch_icons.SHELL32 and SNDVOL in paths
