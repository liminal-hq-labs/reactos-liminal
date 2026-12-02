# Zero every free cluster of the FAT32 partition in a raw disk image, then punch holes so the image is sparse again. Deleted files
# leave their data behind; zeroing it lets the image compress and split into tiny parts.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .fatcheck import FatCheckError, free_clusters, open_checked, read_fat
from .mtools import PARTITION_OFFSET


class ZeroFreeError(Exception):
	"""The image is not a FAT32 disk this can safely change; the message names the rule that failed."""


@dataclass(frozen=True)
class ZeroFreeResult:
	free_clusters: int
	zeroed_clusters: int
	cluster_bytes: int

	@property
	def zeroed_mib(self) -> float:
		return self.zeroed_clusters * self.cluster_bytes / 2**20


def zero_free_clusters(image: Path, partition_offset: int = PARTITION_OFFSET) -> ZeroFreeResult:
	"""Zero the data of every free cluster. Only the free clusters are written; files, directories and the FAT are untouched.

	The image is checked first (`fatcheck.validate_volume`): nothing is written unless the partition table, the boot sector, the FAT
	geometry, the mirrors and every cluster chain hold up, and free clusters come from the active FAT. The file's size is checked
	unchanged afterwards."""
	try:
		with open_checked(image, partition_offset, write=True) as (disk, volume):
			fat = read_fat(disk, volume)
			zeros = bytes(volume.cluster_bytes)
			free = zeroed = 0
			for cluster in free_clusters(volume, fat):
				position = volume.cluster_offset(cluster)
				if position + volume.cluster_bytes > volume.partition_offset + volume.partition_bytes:
					raise FatCheckError("cluster bounds", f"cluster {cluster} ends outside its partition")
				disk.seek(position)
				if disk.read(volume.cluster_bytes) != zeros:
					disk.seek(position)
					disk.write(zeros)
					zeroed += 1
				free += 1
			disk.flush()
	except FatCheckError as error:
		raise ZeroFreeError(f"{image}: {error}") from error
	return ZeroFreeResult(free, zeroed, volume.cluster_bytes)


def dig_holes(image: Path) -> bool:
	"""Make the all-zero runs of the image sparse with `fallocate --dig-holes`. False when fallocate is not installed."""
	if shutil.which("fallocate") is None:
		return False
	done = subprocess.run(["fallocate", "--dig-holes", str(image)], capture_output=True, text=True, check=False)
	if done.returncode != 0:
		raise ZeroFreeError(f"fallocate failed: {done.stderr.strip()}")
	return True
