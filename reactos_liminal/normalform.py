# The normal form of a disk image's low-risk differences, applied to the scratch copy `rl parts` zeroes.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# It is never applied to the image in the work folder, so `rl compare`, `rl iso` and the payload manifest see what the guest left.
# After a build the clock and the boot order leave fingerprints that say nothing about the system: when a directory entry was written,
# when a registry key was last touched, who logged on when.
# This sets them all to the recipe's epoch, at the same size and in the same place, so two builds from one golden disk agree.
#
# What it changes: (1) every live directory entry's create, access and modify time, and every deleted entry (PAGEFILE.SYS and the apply
# script's lock are made and deleted during the settings boot) down to the deleted marker; (2) every registry hive: its base block time,
# every key's last-write time, the free cells, the checksum, the profile load times and the Administrator's last logon.
#
# What it leaves, on purpose, because rewriting it could cost a boot: the `\??\Volume{GUID}` names in `MountedDevices`, the bodies of the
# hives' `.LOG` files and the event logs (`docs/pipeline.md`, "The normal form").
import datetime
import struct
from dataclasses import dataclass
from pathlib import Path

from .fatcheck import FatCheckError, open_checked, read_fat
from .fatwalk import ATTRIBUTE_LONG_NAME, DELETED, ENTRY_BYTES, Entry, cluster_chain, read_clusters, walk_directories, write_clusters
from .hivenormal import HiveNormalError, HiveNormalReport, is_hive, normalise_hive
from .mtools import PARTITION_OFFSET

NORMAL_FORM_VERSION = 1  # written to the parts manifest as `normalForm`, so a consumer knows which bytes were rewritten
HIVE_FILE_NAMES = frozenset({"SYSTEM", "SYSTEM.ALT", "SOFTWARE", "DEFAULT", "SAM", "SECURITY", "NTUSER.DAT", "USRCLASS.DAT"})


class NormalFormError(Exception):
	"""An image the normal form cannot be applied to safely; the message says which rule or file."""


@dataclass
class NormalFormReport:
	entries_stamped: int = 0
	deleted_entries_blanked: int = 0
	hives: int = 0
	keys_stamped: int = 0
	free_cells_zeroed: int = 0
	profile_times: int = 0
	last_logons: int = 0

	def add_hive(self, report: HiveNormalReport) -> None:
		self.hives += 1
		self.keys_stamped += report.keys_stamped
		self.free_cells_zeroed += report.free_cells_zeroed
		self.profile_times += report.profile_times
		self.last_logons += report.last_logons

	def describe(self) -> str:
		return (
			f"{self.entries_stamped} directory entries set to the epoch, {self.deleted_entries_blanked} deleted entries blanked; "
			f"{self.hives} hives: {self.keys_stamped} keys stamped, {self.free_cells_zeroed} free cells zeroed, "
			f"{self.profile_times} profile load times, {self.last_logons} last logons"
		)


def dos_date_and_time(epoch: int) -> tuple[int, int]:
	"""A Unix time as the 16-bit date and time of a FAT directory entry (UTC, two-second resolution)."""
	moment = datetime.datetime.fromtimestamp(epoch, datetime.UTC)
	if not 1980 <= moment.year <= 2107:
		raise NormalFormError(f"the epoch {epoch} is outside the years a FAT directory entry can hold")
	return ((moment.year - 1980) << 9) | (moment.month << 5) | moment.day, (moment.hour << 11) | (moment.minute << 5) | moment.second // 2


def _stamp_entry(data: bytearray, entry: Entry, date: int, time: int, report: NormalFormReport) -> None:
	slot = entry.offset
	if entry.deleted:
		blank = bytes([DELETED]) + bytes(ENTRY_BYTES - 1)
		if bytes(data[slot : slot + ENTRY_BYTES]) != blank:
			data[slot : slot + ENTRY_BYTES] = blank
			report.deleted_entries_blanked += 1
		return
	if entry.attributes == ATTRIBUTE_LONG_NAME or entry.is_label:
		return
	before = bytes(data[slot : slot + ENTRY_BYTES])
	data[slot + 13] = 0  # tenths of a second of the create time
	struct.pack_into("<HHH", data, slot + 14, time, date, date)  # create time, create date, access date
	struct.pack_into("<HH", data, slot + 22, time, date)  # modify time, modify date
	if bytes(data[slot : slot + ENTRY_BYTES]) != before:
		report.entries_stamped += 1


def _is_hive_name(name: str) -> bool:
	return name.upper() in HIVE_FILE_NAMES


def apply_normal_form(image: Path, epoch: int, partition_offset: int = PARTITION_OFFSET) -> NormalFormReport:
	"""Normalise `image` in place; run it on a copy. Every hive must be clean and well formed, or nothing in that hive is written and
	`NormalFormError` names it. The image is checked first with `fatcheck`, like every writer."""
	date, time = dos_date_and_time(epoch)
	report = NormalFormReport()
	try:
		with open_checked(image, partition_offset, write=True) as (disk, volume):
			fat = read_fat(disk, volume)
			hive_files: list[tuple[str, Entry]] = []
			for directory in walk_directories(disk, volume, fat):
				for entry in directory.entries:
					_stamp_entry(directory.data, entry, date, time, report)
					if not entry.deleted and not entry.is_directory and not entry.is_long_name_part and _is_hive_name(entry.name):
						hive_files.append((f"{directory.path}/{entry.name}", entry))
				directory.save(disk, volume)
			for path, entry in hive_files:
				chain = cluster_chain(fat, entry.first_cluster, volume.cluster_count)
				data = read_clusters(disk, volume, chain)[: entry.size]
				if not is_hive(data):
					continue
				try:
					report.add_hive(normalise_hive(data, epoch, path, entry.name.upper()))
				except HiveNormalError as error:
					raise NormalFormError(str(error)) from error
				write_clusters(disk, volume, chain, data)
			disk.flush()
	except FatCheckError as error:
		raise NormalFormError(f"{image}: {error}") from error
	return report
