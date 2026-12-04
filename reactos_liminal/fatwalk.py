# Walk the directories of a checked FAT32 volume in a raw disk image: every directory's raw bytes and entries, long names joined, and
# the cluster chain of every file. It reads and writes directory clusters in place, never the FAT, so a caller can normalise what an
# entry says without moving anything.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import struct
from array import array
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import BinaryIO

from .fatcheck import BAD_CLUSTER, FAT32_ENTRY_MASK, Volume

ENTRY_BYTES = 32
DELETED = 0xE5
END_OF_DIRECTORY = 0x00
ATTRIBUTE_LONG_NAME = 0x0F
ATTRIBUTE_VOLUME_LABEL = 0x08
ATTRIBUTE_DIRECTORY = 0x10


def cluster_chain(fat: array, first: int, cluster_count: int) -> list[int]:
	"""The clusters of a chain in order. A chain that loops or leaves the data area ends there, so a damaged FAT cannot hang a walk."""
	chain: list[int] = []
	seen: set[int] = set()
	cluster = first
	while 2 <= cluster <= cluster_count + 1 and cluster not in seen:
		seen.add(cluster)
		chain.append(cluster)
		cluster = fat[cluster] & FAT32_ENTRY_MASK
		if cluster >= BAD_CLUSTER:
			break
	return chain


def read_clusters(disk: BinaryIO, volume: Volume, clusters: list[int]) -> bytearray:
	data = bytearray()
	for cluster in clusters:
		disk.seek(volume.cluster_offset(cluster))
		data += disk.read(volume.cluster_bytes)
	return data


def write_clusters(disk: BinaryIO, volume: Volume, clusters: list[int], data: bytes | bytearray) -> None:
	"""Write `data` over the start of the chain, a cluster at a time; clusters beyond the end of `data` are left as they are."""
	for index, cluster in enumerate(clusters):
		piece = data[index * volume.cluster_bytes : (index + 1) * volume.cluster_bytes]
		if piece:
			disk.seek(volume.cluster_offset(cluster))
			disk.write(piece)


@dataclass(frozen=True)
class Entry:
	"""One 32-byte directory slot. `offset` is the slot's position in its directory's bytes. A long-name slot has `long_name_part` set."""

	offset: int
	attributes: int
	deleted: bool
	name: str  # the long name when there is one, else the short name as `NAME.EXT`
	first_cluster: int
	size: int

	@property
	def is_long_name_part(self) -> bool:
		return self.attributes == ATTRIBUTE_LONG_NAME

	@property
	def is_label(self) -> bool:
		return bool(self.attributes & ATTRIBUTE_VOLUME_LABEL) and not self.is_long_name_part

	@property
	def is_directory(self) -> bool:
		return bool(self.attributes & ATTRIBUTE_DIRECTORY) and not self.is_long_name_part and not self.deleted

	@property
	def is_dot(self) -> bool:
		return self.name in (".", "..")


@dataclass
class Directory:
	"""A directory's bytes and clusters. Edit `data` in place and call `save`."""

	path: str
	clusters: list[int]
	data: bytearray
	entries: list[Entry] = field(default_factory=list)

	def save(self, disk: BinaryIO, volume: Volume) -> None:
		write_clusters(disk, volume, self.clusters, self.data)


def _long_name_text(parts: list[bytes]) -> str:
	text = b""
	for part in reversed(parts):  # the slots come last piece first
		text += part[1:11] + part[14:26] + part[28:32]
	units = [text[index : index + 2] for index in range(0, len(text), 2)]
	characters = []
	for unit in units:
		if unit in (b"\x00\x00", b"\xff\xff"):
			break
		characters.append(unit.decode("utf-16-le", errors="replace"))
	return "".join(characters)


def read_entries(data: bytes | bytearray) -> list[Entry]:
	"""Every slot up to the first unused one (a first byte of 0), with long names joined to the short entry they belong to."""
	entries: list[Entry] = []
	long_parts: list[bytes] = []
	for offset in range(0, len(data) - ENTRY_BYTES + 1, ENTRY_BYTES):
		raw = bytes(data[offset : offset + ENTRY_BYTES])
		if raw[0] == END_OF_DIRECTORY:
			break
		attributes = raw[11]
		deleted = raw[0] == DELETED
		if attributes == ATTRIBUTE_LONG_NAME:
			long_parts = [] if deleted else [*long_parts, raw]
			entries.append(Entry(offset, attributes, deleted, "", 0, 0))
			continue
		first = (struct.unpack_from("<H", raw, 20)[0] << 16) | struct.unpack_from("<H", raw, 26)[0]
		size = struct.unpack_from("<I", raw, 28)[0]
		if deleted:
			name = raw[1:11].decode("latin-1")
		else:
			short = raw[:8].decode("latin-1").rstrip()
			extension = raw[8:11].decode("latin-1").rstrip()
			name = _long_name_text(long_parts) if long_parts else short + ("." + extension if extension else "")
		long_parts = []
		entries.append(Entry(offset, attributes, deleted, name, first, size))
	return entries


def walk_directories(disk: BinaryIO, volume: Volume, fat: array) -> Iterator[Directory]:
	"""Every directory, the root first and each folder's children after it, with each name path as `Folder/Sub` from the root. A cluster
	reached twice (a damaged FAT) is walked once."""
	pending = [("", volume.root_cluster)]
	visited: set[int] = set()
	while pending:
		path, first = pending.pop(0)
		clusters = cluster_chain(fat, first, volume.cluster_count)
		if not clusters or first in visited:
			continue
		visited.update(clusters)
		directory = Directory(path, clusters, read_clusters(disk, volume, clusters))
		directory.entries = read_entries(directory.data)
		yield directory
		for entry in directory.entries:
			if entry.is_directory and not entry.is_dot and entry.first_cluster:
				pending.append((f"{path}/{entry.name}" if path else entry.name, entry.first_cluster))
