# Read a Windows registry hive file (regf): the keys, their subkeys and their values. Read only, standard library only; enough for the
# audit to list what a hive launches, not a general registry library.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import struct
from collections.abc import Iterator
from dataclasses import dataclass

REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_MULTI_SZ = 7
BIG_DATA_BLOCK = 0x3FD8  # the most data one block of a big value holds; a longer value is a `db` cell that lists its blocks
HIVE_BINS_START = 0x1000  # offsets in a hive are relative to the first hive bin, after the 4 KiB base block
INLINE_DATA = 0x80000000  # set in a value's data length when the data is held in the offset field itself


class HiveError(ValueError):
	"""Bytes that are not a hive this reader understands."""


@dataclass(frozen=True)
class RegistryValue:
	name: str
	kind: int
	data: bytes

	def text(self) -> str:
		"""The value as text: a string for REG_SZ and REG_EXPAND_SZ, the first string of a REG_MULTI_SZ; empty for any other type."""
		if self.kind not in (REG_SZ, REG_EXPAND_SZ, REG_MULTI_SZ):
			return ""
		decoded = self.data.decode("utf-16-le", errors="replace")
		return decoded.split("\0", 1)[0]

	def dword(self) -> int | None:
		"""The number of a REG_DWORD; None for any other type or a value that is not four bytes."""
		if self.kind != REG_DWORD or len(self.data) != 4:
			return None
		return struct.unpack("<I", self.data)[0]

	def strings(self) -> list[str]:
		"""Every string of a REG_MULTI_SZ, without the empty ones that end the list; the one string of REG_SZ and REG_EXPAND_SZ."""
		if self.kind not in (REG_SZ, REG_EXPAND_SZ, REG_MULTI_SZ):
			return []
		decoded = self.data.decode("utf-16-le", errors="replace")
		if self.kind == REG_MULTI_SZ:
			return [part for part in decoded.split("\0") if part]
		return [decoded.split("\0", 1)[0]]

	def describe(self) -> str:
		"""The value in the form a `.reg` file shows it, long binary data cut short."""
		if self.kind in (REG_SZ, REG_EXPAND_SZ):
			return f'"{self.text()}"'
		if self.kind == REG_MULTI_SZ:
			return "multi " + "; ".join(f'"{part}"' for part in self.strings())
		if (number := self.dword()) is not None:
			return f"dword:{number:08x}"
		return f"hex({self.kind:x}):" + ",".join(f"{byte:02x}" for byte in self.data[:24]) + ("..." if len(self.data) > 24 else "")


class Hive:
	"""A hive held in memory. `open_key` takes a backslash path from the root and returns a key or None."""

	def __init__(self, data: bytes):
		if len(data) < HIVE_BINS_START + 0x20 or data[:4] != b"regf":
			raise HiveError("not a registry hive")
		self.data = data
		(self.root_offset,) = struct.unpack_from("<I", data, 0x24)

	def _cell(self, offset: int) -> bytes:
		start = HIVE_BINS_START + offset
		try:
			(size,) = struct.unpack_from("<i", self.data, start)
		except struct.error as error:
			raise HiveError(f"cell {offset:#x} is outside the hive") from error
		length = abs(size)
		return self.data[start + 4 : start + length]

	def root(self) -> "Key":
		return Key(self, self.root_offset)

	def open_key(self, path: str) -> "Key | None":
		key = self.root()
		for part in [piece for piece in path.split("\\") if piece]:
			key = key.subkey(part)
			if key is None:
				return None
		return key


class Key:
	def __init__(self, hive: Hive, offset: int):
		self.hive = hive
		self.offset = offset
		cell = hive._cell(offset)
		if cell[:2] != b"nk":
			raise HiveError(f"cell {offset:#x} is not a key")
		(flags,) = struct.unpack_from("<H", cell, 2)
		(self._subkey_count,) = struct.unpack_from("<I", cell, 0x14)
		(self._subkey_list,) = struct.unpack_from("<I", cell, 0x1C)
		(self._value_count,) = struct.unpack_from("<I", cell, 0x24)
		(self._value_list,) = struct.unpack_from("<I", cell, 0x28)
		(name_length,) = struct.unpack_from("<H", cell, 0x48)
		raw_name = cell[0x4C : 0x4C + name_length]
		self.name = raw_name.decode("latin-1" if flags & 0x20 else "utf-16-le", errors="replace")

	def _subkey_offsets(self, list_offset: int) -> list[int]:
		cell = self.hive._cell(list_offset)
		kind = cell[:2]
		(count,) = struct.unpack_from("<H", cell, 2)
		if kind in (b"lf", b"lh"):
			return [struct.unpack_from("<I", cell, 4 + 8 * index)[0] for index in range(count)]
		if kind == b"li":
			return [struct.unpack_from("<I", cell, 4 + 4 * index)[0] for index in range(count)]
		if kind == b"ri":
			offsets = []
			for index in range(count):
				offsets += self._subkey_offsets(struct.unpack_from("<I", cell, 4 + 4 * index)[0])
			return offsets
		raise HiveError(f"unknown subkey list {kind!r}")

	def subkeys(self) -> list["Key"]:
		if not self._subkey_count or self._subkey_list == 0xFFFFFFFF:
			return []
		return [Key(self.hive, offset) for offset in self._subkey_offsets(self._subkey_list)]

	def subkey(self, name: str) -> "Key | None":
		wanted = name.lower()
		for key in self.subkeys():
			if key.name.lower() == wanted:
				return key
		return None

	def values(self) -> list[RegistryValue]:
		if not self._value_count or self._value_list == 0xFFFFFFFF:
			return []
		cell = self.hive._cell(self._value_list)
		found = []
		for index in range(self._value_count):
			(offset,) = struct.unpack_from("<I", cell, 4 * index)
			found.append(self._value(offset))
		return found

	def _value(self, offset: int) -> RegistryValue:
		cell = self.hive._cell(offset)
		if cell[:2] != b"vk":
			raise HiveError(f"cell {offset:#x} is not a value")
		(name_length,) = struct.unpack_from("<H", cell, 2)
		(length_field,) = struct.unpack_from("<I", cell, 4)
		(data_offset,) = struct.unpack_from("<I", cell, 8)
		(kind,) = struct.unpack_from("<I", cell, 12)
		(flags,) = struct.unpack_from("<H", cell, 16)
		raw_name = cell[0x14 : 0x14 + name_length]
		name = raw_name.decode("latin-1" if flags & 1 else "utf-16-le", errors="replace")
		length = length_field & ~INLINE_DATA
		if length_field & INLINE_DATA:
			data = struct.pack("<I", data_offset)[:length]
		elif length > BIG_DATA_BLOCK:
			data = self._big_data(data_offset, length)
		else:
			data = self.hive._cell(data_offset)[:length]
		return RegistryValue(name, kind, data)

	def value_data_location(self, name: str) -> tuple[int, int] | None:
		"""Where a value's data sits in the hive's bytes, as (position, length), for a writer that changes it in place. None when there
		is no such value or its data is a big-data block list."""
		wanted = name.lower()
		if not self._value_count or self._value_list == 0xFFFFFFFF:
			return None
		value_list = self.hive._cell(self._value_list)
		for index in range(self._value_count):
			(offset,) = struct.unpack_from("<I", value_list, 4 * index)
			cell = self.hive._cell(offset)
			if cell[:2] != b"vk":
				raise HiveError(f"cell {offset:#x} is not a value")
			(name_length,) = struct.unpack_from("<H", cell, 2)
			(length_field,) = struct.unpack_from("<I", cell, 4)
			(data_offset,) = struct.unpack_from("<I", cell, 8)
			(flags,) = struct.unpack_from("<H", cell, 16)
			raw_name = cell[0x14 : 0x14 + name_length]
			if raw_name.decode("latin-1" if flags & 1 else "utf-16-le", errors="replace").lower() != wanted:
				continue
			length = length_field & ~INLINE_DATA
			if length_field & INLINE_DATA:
				return HIVE_BINS_START + offset + 4 + 8, length  # held in the data-offset field of the value cell
			if length > BIG_DATA_BLOCK:
				return None
			return HIVE_BINS_START + data_offset + 4, length
		return None

	def _big_data(self, offset: int, length: int) -> bytes:
		"""A value too large for one cell: a `db` cell names a list of blocks that hold it in order."""
		cell = self.hive._cell(offset)
		if cell[:2] != b"db":
			raise HiveError(f"cell {offset:#x} is not a big data cell")
		(count,) = struct.unpack_from("<H", cell, 2)
		(list_offset,) = struct.unpack_from("<I", cell, 4)
		blocks = self.hive._cell(list_offset)
		data = b""
		for index in range(count):
			(block_offset,) = struct.unpack_from("<I", blocks, 4 * index)
			data += self.hive._cell(block_offset)[: min(BIG_DATA_BLOCK, length - len(data))]
		return data

	def walk(self, prefix: str = "") -> Iterator[tuple[str, "Key"]]:
		"""This key and every key below it, each with its path from here (this key's own is empty), depth first in stored order."""
		yield prefix, self
		for child in self.subkeys():
			yield from child.walk(f"{prefix}\\{child.name}" if prefix else child.name)

	def value(self, name: str) -> RegistryValue | None:
		wanted = name.lower()
		for value in self.values():
			if value.name.lower() == wanted:
				return value
		return None
