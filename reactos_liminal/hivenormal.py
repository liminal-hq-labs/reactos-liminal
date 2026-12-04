# Put a registry hive into a normal form in place, at the same size: the times the guest's clock wrote (the base block's, every key's last
# write, the profile load times and the Administrator's last logon) are set to one moment, the free cells are zeroed and the base
# block's checksum is recomputed. Nothing is moved, so every offset in the hive stays valid. A hive that is not clean (its two sequence
# numbers differ) is refused, because its log may hold changes the primary file does not yet.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import struct
from dataclasses import dataclass

from .hive import HIVE_BINS_START, Hive, HiveError

FILETIME_UNIX_DELTA = 11_644_473_600  # seconds from 1601-01-01 to 1970-01-01
BASE_BLOCK_BYTES = HIVE_BINS_START
SEQUENCE_PRIMARY = 4
SEQUENCE_SECONDARY = 8
TIMESTAMP_AT = 12
BINS_LENGTH_AT = 0x28
CHECKSUM_AT = 0x1FC
CHECKSUM_WORDS = 127
BIN_HEADER_BYTES = 32
PROFILE_LIST = r"Microsoft\Windows NT\CurrentVersion\ProfileList"
SAM_USERS = r"SAM\Domains\Account\Users"
LAST_LOGON_AT = 8  # in a user's `F` value
LAST_LOGON_VALUE_BYTES = 16


class HiveNormalError(ValueError):
	"""A hive that cannot be put into its normal form safely."""


@dataclass
class HiveNormalReport:
	keys_stamped: int = 0
	free_cells_zeroed: int = 0
	profile_times: int = 0
	last_logons: int = 0


def filetime(epoch: int) -> int:
	"""A Unix time as a Windows FILETIME (100 ns ticks since 1601)."""
	return (epoch + FILETIME_UNIX_DELTA) * 10_000_000


def checksum(data: bytes | bytearray) -> int:
	"""The base block's checksum: the XOR of its first 127 dwords, with 0 and 0xFFFFFFFF stored as 1 and 0xFFFFFFFE."""
	value = 0
	for index in range(CHECKSUM_WORDS):
		value ^= struct.unpack_from("<I", data, index * 4)[0]
	return {0xFFFFFFFF: 0xFFFFFFFE, 0: 1}.get(value, value)


def is_hive(data: bytes | bytearray) -> bool:
	return len(data) >= BASE_BLOCK_BYTES and bytes(data[:4]) == b"regf"


def _walk_cells(data: bytearray, report: HiveNormalReport, stamp: int) -> None:
	bins_end = BASE_BLOCK_BYTES + struct.unpack_from("<I", data, BINS_LENGTH_AT)[0]
	if bins_end > len(data):
		raise HiveNormalError(f"the base block says the bins end at {bins_end} but the hive is {len(data)} bytes")
	position = BASE_BLOCK_BYTES
	while position < bins_end:
		if bytes(data[position : position + 4]) != b"hbin":
			raise HiveNormalError(f"no bin header at {position:#x}")
		bin_size = struct.unpack_from("<I", data, position + 8)[0]
		if bin_size < BIN_HEADER_BYTES or position + bin_size > bins_end:
			raise HiveNormalError(f"the bin at {position:#x} has the size {bin_size}, which leaves the hive")
		cell_at = position + BIN_HEADER_BYTES
		while cell_at < position + bin_size:
			cell_size = struct.unpack_from("<i", data, cell_at)[0]
			length = abs(cell_size)
			if length < 8 or length % 8 or cell_at + length > position + bin_size:
				raise HiveNormalError(f"the cell at {cell_at:#x} has the size {cell_size}, which does not fit its bin")
			if cell_size > 0:
				if any(data[cell_at + 4 : cell_at + length]):
					data[cell_at + 4 : cell_at + length] = bytes(length - 4)
					report.free_cells_zeroed += 1
			elif bytes(data[cell_at + 4 : cell_at + 6]) == b"nk":
				struct.pack_into("<Q", data, cell_at + 8, stamp)  # an nk cell: signature, flags, then the last-write time
				report.keys_stamped += 1
			cell_at += length
		position += bin_size


def _set_profile_times(data: bytearray, hive: Hive, stamp: int, report: HiveNormalReport) -> None:
	profile_list = hive.open_key(PROFILE_LIST)
	if profile_list is None:
		return
	for profile in profile_list.subkeys():
		low, high = profile.value_data_location("ProfileLoadTimeLow"), profile.value_data_location("ProfileLoadTimeHigh")
		if low is None or high is None or low[1] != 4 or high[1] != 4:
			continue
		if not (struct.unpack_from("<I", data, low[0])[0] or struct.unpack_from("<I", data, high[0])[0]):
			continue  # a profile that never loaded keeps its zero
		struct.pack_into("<I", data, low[0], stamp & 0xFFFFFFFF)
		struct.pack_into("<I", data, high[0], stamp >> 32)
		report.profile_times += 1


def _set_last_logons(data: bytearray, hive: Hive, stamp: int, report: HiveNormalReport) -> None:
	users = hive.open_key(SAM_USERS)
	if users is None:
		return
	for user in users.subkeys():
		location = user.value_data_location("F")
		if location is None or location[1] < LAST_LOGON_VALUE_BYTES:
			continue
		position = location[0] + LAST_LOGON_AT
		if struct.unpack_from("<Q", data, position)[0]:  # an account that never logged on keeps its zero
			struct.pack_into("<Q", data, position, stamp)
			report.last_logons += 1


def normalise_hive(data: bytearray, epoch: int, name: str = "hive", kind: str = "") -> HiveNormalReport:
	"""Rewrite `data` in place. `kind` is the hive's upper-case file name: `SOFTWARE` also gets its profile load times set and `SAM` its
	last logons. Raises `HiveNormalError` for a hive that is dirty or whose cells do not add up, before changing anything it cannot undo
	(the caller writes the bytes back only when this returns)."""
	if not is_hive(data):
		raise HiveNormalError(f"{name} is not a registry hive")
	if struct.unpack_from("<I", data, SEQUENCE_PRIMARY) != struct.unpack_from("<I", data, SEQUENCE_SECONDARY):
		raise HiveNormalError(f"{name} is dirty: its sequence numbers differ, so its log may hold changes the file does not")
	stamp = filetime(epoch)
	report = HiveNormalReport()
	try:
		hive = Hive(bytes(data))
		struct.pack_into("<Q", data, TIMESTAMP_AT, stamp)
		_walk_cells(data, report, stamp)
		if kind == "SOFTWARE":
			_set_profile_times(data, hive, stamp, report)
		elif kind == "SAM":
			_set_last_logons(data, hive, stamp, report)
	except (HiveError, struct.error) as error:
		raise HiveNormalError(f"{name}: {error}") from error
	struct.pack_into("<I", data, CHECKSUM_AT, checksum(data))
	return report
