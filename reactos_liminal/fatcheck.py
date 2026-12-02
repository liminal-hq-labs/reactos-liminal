# Check a raw disk image and its FAT32 partition before anything writes to it. Every rule that fails raises a `FatCheckError` that
# names the rule and says what was found, so a malformed or unexpected disk is refused with a sentence, never with an exception trace
# from a read or write that landed outside the volume.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import errno
import fcntl
import os
import struct
from array import array
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SECTOR = 512
FAT32_ENTRY_MASK = 0x0FFFFFFF
BAD_CLUSTER = 0x0FFFFFF7
END_OF_CHAIN = 0x0FFFFFF8
MAX_FAT32_CLUSTERS = 0x0FFFFFF5
FAT32_MIN_CLUSTERS = 65525  # below this the specification calls the volume FAT16
FAT32_PARTITION_TYPES = (0x0B, 0x0C)
VALID_BYTES_PER_SECTOR = (512, 1024, 2048, 4096)
MAX_FAT_COUNT = 2


class FatCheckError(Exception):
	"""A rule the image or its FAT32 partition broke. `rule` names it; the text says what was found."""

	def __init__(self, rule: str, detail: str):
		super().__init__(f"{rule}: {detail}")
		self.rule = rule
		self.detail = detail


@dataclass(frozen=True)
class Volume:
	"""A FAT32 partition that passed every check. Offsets are bytes from the start of the image."""

	partition_offset: int
	partition_bytes: int
	bytes_per_sector: int
	sectors_per_cluster: int
	reserved_sectors: int
	fat_count: int
	sectors_per_fat: int
	total_sectors: int
	root_cluster: int
	cluster_count: int
	active_fat: int
	mirrored: bool
	file_size: int

	@property
	def cluster_bytes(self) -> int:
		return self.sectors_per_cluster * self.bytes_per_sector

	@property
	def first_data_sector(self) -> int:
		return self.reserved_sectors + self.fat_count * self.sectors_per_fat

	def fat_offset(self, index: int) -> int:
		return self.partition_offset + (self.reserved_sectors + index * self.sectors_per_fat) * self.bytes_per_sector

	def cluster_offset(self, cluster: int) -> int:
		"""Byte position of a data cluster (2 is the first)."""
		return self.partition_offset + (self.first_data_sector + (cluster - 2) * self.sectors_per_cluster) * self.bytes_per_sector


def _read_exact(disk: BinaryIO, position: int, length: int, what: str) -> bytes:
	disk.seek(position)
	data = disk.read(length)
	if len(data) != length:
		raise FatCheckError("truncated", f"the image ends inside the {what} (wanted {length} bytes at {position}, found {len(data)})")
	return data


def partition_table(disk: BinaryIO, file_size: int) -> list[tuple[int, int, int]]:
	"""The used entries of the MBR as (type, first byte, byte length), checked to lie inside the file and not to overlap."""
	if file_size < SECTOR:
		raise FatCheckError("unsupported image", f"the file is {file_size} bytes, smaller than one sector")
	sector = _read_exact(disk, 0, SECTOR, "MBR")
	if sector[510:512] != b"\x55\xaa":
		raise FatCheckError(
			"unsupported image", "no boot sector (MBR) signature at the start of the disk, so there is no partition table to trust"
		)
	entries = []
	for slot in range(4):
		status, kind, first_sector, sector_count = struct.unpack_from("<B3xB3xII", sector, 446 + 16 * slot)
		if kind == 0 and first_sector == 0 and sector_count == 0:
			continue
		if status not in (0x00, 0x80):
			raise FatCheckError("mbr", f"partition {slot + 1} has the status byte {status:#04x}, not 0x00 or 0x80")
		if kind == 0 or first_sector == 0 or sector_count == 0:
			raise FatCheckError(
				"mbr", f"partition {slot + 1} is half empty (type {kind:#04x}, start {first_sector}, {sector_count} sectors)"
			)
		start, length = first_sector * SECTOR, sector_count * SECTOR
		if start + length > file_size:
			raise FatCheckError(
				"partition bounds",
				f"partition {slot + 1} ends at byte {start + length} but the file is {file_size} bytes",
			)
		entries.append((kind, start, length))
	entries.sort(key=lambda entry: entry[1])
	for before, after in zip(entries, entries[1:], strict=False):
		if before[1] + before[2] > after[1]:
			raise FatCheckError("mbr", f"the partitions starting at bytes {before[1]} and {after[1]} overlap")
	return entries


def validate_volume(disk: BinaryIO, partition_offset: int) -> Volume:
	"""Check the MBR, the boot sector, the FAT geometry, the active FAT, the mirrors and every chain. Reads only."""
	file_size = os.fstat(disk.fileno()).st_size
	if partition_offset % SECTOR or partition_offset <= 0:
		raise FatCheckError("unsupported image", f"the partition offset {partition_offset} is not a positive multiple of {SECTOR}")
	entries = partition_table(disk, file_size)
	chosen = [entry for entry in entries if entry[1] == partition_offset]
	if not chosen:
		starts = ", ".join(str(entry[1]) for entry in entries) or "none"
		raise FatCheckError("partition start", f"no partition starts at byte {partition_offset}; the MBR's partitions start at: {starts}")
	kind, _, partition_bytes = chosen[0]
	if kind not in FAT32_PARTITION_TYPES:
		raise FatCheckError(
			"not FAT32", f"the partition type is {kind:#04x}, not FAT32 ({', '.join(f'{one:#04x}' for one in FAT32_PARTITION_TYPES)})"
		)
	boot = _read_exact(disk, partition_offset, SECTOR, "boot sector")
	if boot[510:512] != b"\x55\xaa":
		raise FatCheckError("boot sector", "the partition's boot sector has no 0x55AA signature")
	bytes_per_sector, sectors_per_cluster, reserved, fat_count, root_entries, total16 = struct.unpack_from("<HBHBHH", boot, 11)
	fat16_sectors = struct.unpack_from("<H", boot, 22)[0]
	total32, sectors_per_fat, ext_flags, _version, root_cluster, fsinfo_sector = struct.unpack_from("<IIHHIH", boot, 32)
	if bytes_per_sector not in VALID_BYTES_PER_SECTOR:
		raise FatCheckError("bytes per sector", f"{bytes_per_sector} is not one of {VALID_BYTES_PER_SECTOR}")
	if not (1 <= sectors_per_cluster <= 128 and sectors_per_cluster & (sectors_per_cluster - 1) == 0):
		raise FatCheckError("sectors per cluster", f"{sectors_per_cluster} is not a power of two from 1 to 128")
	if root_entries or fat16_sectors or not sectors_per_fat:
		raise FatCheckError("not FAT32", "the boot sector has a FAT12/16 root directory or no 32-bit FAT size")
	if reserved < 1:
		raise FatCheckError("reserved sectors", "the boot sector reserves no sectors")
	if not 1 <= fat_count <= MAX_FAT_COUNT:
		raise FatCheckError("FAT count", f"{fat_count} FATs; expected 1 or {MAX_FAT_COUNT}")
	total_sectors = total16 or total32
	if not total_sectors:
		raise FatCheckError("total sectors", "the boot sector records no volume size")
	if total_sectors * bytes_per_sector > partition_bytes:
		raise FatCheckError(
			"total sectors",
			f"the volume claims {total_sectors * bytes_per_sector} bytes but its partition holds {partition_bytes}",
		)
	if partition_offset + total_sectors * bytes_per_sector > file_size:
		raise FatCheckError("truncated", "the image file ends before the end of the volume")
	first_data = reserved + fat_count * sectors_per_fat
	if first_data >= total_sectors:
		raise FatCheckError(
			"FAT geometry", f"the reserved area and FATs ({first_data} sectors) leave no room in a {total_sectors}-sector volume"
		)
	cluster_count = (total_sectors - first_data) // sectors_per_cluster
	if cluster_count < 1 or cluster_count > MAX_FAT32_CLUSTERS:
		raise FatCheckError("not FAT32", f"{cluster_count} clusters is outside what FAT32 can address")
	if cluster_count < FAT32_MIN_CLUSTERS and boot[82:87] != b"FAT32":
		raise FatCheckError("not FAT32", f"{cluster_count} clusters and no FAT32 label: the specification calls a volume this small FAT16")
	if (cluster_count + 2) * 4 > sectors_per_fat * bytes_per_sector:
		raise FatCheckError(
			"FAT capacity",
			f"each FAT holds {sectors_per_fat * bytes_per_sector // 4} entries but {cluster_count + 2} are needed "
			f"for {cluster_count} clusters",
		)
	if not 2 <= root_cluster <= cluster_count + 1:
		raise FatCheckError("root cluster", f"cluster {root_cluster} is outside the data area (2 to {cluster_count + 1})")
	mirrored = not ext_flags & 0x80
	active = 0 if mirrored else ext_flags & 0x0F
	if active >= fat_count:
		raise FatCheckError("active FAT", f"the boot sector selects FAT {active} but there are {fat_count}")
	volume = Volume(
		partition_offset, partition_bytes, bytes_per_sector, sectors_per_cluster, reserved, fat_count, sectors_per_fat,
		total_sectors, root_cluster, cluster_count, active, mirrored, file_size,
	)  # fmt: skip
	_check_fsinfo(disk, volume, fsinfo_sector)
	fat = read_fat(disk, volume)
	_check_mirrors(disk, volume, fat)
	_check_chains(volume, fat)
	return volume


def _check_fsinfo(disk: BinaryIO, volume: Volume, fsinfo_sector: int) -> None:
	if fsinfo_sector in (0, 0xFFFF, 0xFFFFFFFF) or fsinfo_sector >= volume.reserved_sectors:
		return
	sector = _read_exact(disk, volume.partition_offset + fsinfo_sector * volume.bytes_per_sector, SECTOR, "FSInfo sector")
	if sector[0:4] != b"RRaA" or sector[484:488] != b"rrAa":
		return  # a stale or missing FSInfo is a hint that was never written, not a reason to refuse
	free_count = struct.unpack_from("<I", sector, 488)[0]
	if free_count != 0xFFFFFFFF and free_count > volume.cluster_count:
		raise FatCheckError("free count", f"the FSInfo free count {free_count} is more than the {volume.cluster_count} clusters")


def read_fat(disk: BinaryIO, volume: Volume, index: int | None = None) -> array:
	"""The entries 0 to cluster_count + 1 of one FAT (the active one by default), as 32-bit values."""
	count = volume.cluster_count + 2
	raw = _read_exact(disk, volume.fat_offset(volume.active_fat if index is None else index), count * 4, "FAT")
	entries = array("I")
	entries.frombytes(raw)
	if struct.pack("=I", 1) != struct.pack("<I", 1):
		entries.byteswap()
	return entries


def _check_mirrors(disk: BinaryIO, volume: Volume, active_fat: array) -> None:
	if not volume.mirrored:
		return
	for index in range(1, volume.fat_count):
		other = read_fat(disk, volume, index)
		if other == active_fat:
			continue
		# Entries 0 and 1 carry media and shutdown flags and the top four bits of an entry are reserved; neither is a contradiction.
		for cluster in range(2, volume.cluster_count + 2):
			if (other[cluster] ^ active_fat[cluster]) & FAT32_ENTRY_MASK:
				raise FatCheckError(
					"FAT mirror",
					f"mirroring is on but FAT 0 and FAT {index} disagree at cluster {cluster} "
					f"({active_fat[cluster] & FAT32_ENTRY_MASK:#x} against {other[cluster] & FAT32_ENTRY_MASK:#x}); no FAT can be trusted",
				)


def _check_chains(volume: Volume, fat: array) -> None:
	last = volume.cluster_count + 1
	for cluster in range(2, last + 1):
		value = fat[cluster] & FAT32_ENTRY_MASK
		if value == 0 or value >= BAD_CLUSTER or 2 <= value <= last:
			continue
		raise FatCheckError("cluster chain", f"cluster {cluster} points to {value:#x}, outside the data area (2 to {last})")
	if not fat[volume.root_cluster] & FAT32_ENTRY_MASK:
		raise FatCheckError("root cluster", f"cluster {volume.root_cluster} is marked free in the active FAT")


def free_clusters(volume: Volume, fat: array) -> Iterator[int]:
	"""Every cluster the active FAT marks free; all of them are inside the data area."""
	for cluster in range(2, volume.cluster_count + 2):
		if not fat[cluster] & FAT32_ENTRY_MASK:
			yield cluster


def _lock_whole_file(disk: BinaryIO, writable: bool) -> None:
	"""Take an open-file-description lock, the kind QEMU holds on a disk it runs, over the whole file. Another holder refuses it."""
	request = struct.pack("hhqqi4x", fcntl.F_WRLCK if writable else fcntl.F_RDLCK, os.SEEK_SET, 0, 0, 0)
	try:
		fcntl.fcntl(disk.fileno(), fcntl.F_OFD_SETLK, request)
	except OSError as error:
		if error.errno in (errno.EAGAIN, errno.EACCES):
			raise FatCheckError("image in use", "another process holds a lock on the image (a running machine or another tool)") from error
		if error.errno not in (errno.EINVAL, errno.ENOLCK, errno.EOPNOTSUPP):
			raise


def check_not_running(image: Path) -> None:
	"""Refuse an image a private machine in its folder is running, or that a loop device backs. Reads files only; signals nothing."""
	resolved = Path(image).resolve()
	pid_path = resolved.parent / "vm.pid"
	try:
		pid = int(pid_path.read_text())
	except (OSError, ValueError):
		pid = None
	if pid is not None and Path(f"/proc/{pid}").is_dir():
		try:
			command_line = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
		except OSError:
			command_line = ""
		if not command_line or str(resolved) in command_line or str(image) in command_line:
			raise FatCheckError("image in use", f"a machine (pid {pid}, from {pid_path}) is running with this image")
	for backing in Path("/sys/block").glob("loop*/loop/backing_file"):
		try:
			target = backing.read_text().strip().removesuffix(" (deleted)")
		except OSError:
			continue
		if target == str(resolved):
			raise FatCheckError("image in use", f"{backing.parent.parent.name} has the image attached, so it may be mounted")


@contextmanager
def open_checked(image: Path, partition_offset: int, write: bool = True) -> Iterator[tuple[BinaryIO, Volume]]:
	"""Open the image, refuse one in use, validate it and hand back the open file and its Volume. With `write`, the file is locked
	for the length of the block and its size is checked unchanged on the way out."""
	path = Path(image)
	if not path.is_file():
		raise FatCheckError("unsupported image", f"{path} is not a regular file")
	check_not_running(path)
	with open(path, "r+b" if write else "rb") as disk:
		_lock_whole_file(disk, write)
		size_before = os.fstat(disk.fileno()).st_size
		volume = validate_volume(disk, partition_offset)
		yield disk, volume
		if os.fstat(disk.fileno()).st_size != size_before:
			raise FatCheckError("size changed", f"the image was {size_before} bytes and is now {os.fstat(disk.fileno()).st_size}")


def validate_image(image: Path, partition_offset: int, write: bool = False) -> Volume:
	"""Validate an image without changing it. With `write`, also refuse one that is locked or running."""
	with open_checked(image, partition_offset, write=write) as (_, volume):
		return volume
