# Read registry values back from the offline hives of a built image and compare them with what the settings files wrote.
#
# The guest applies the settings with `regedit /s`, which reports little. This module parses the same `.reg` text the host put on the
# settings CD and checks each value in the image's own hives, so a setting the guest did not write is found on the host.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import re
import struct
from dataclasses import dataclass

from .hive import REG_EXPAND_SZ, REG_MULTI_SZ, REG_SZ, Hive, HiveError, Key
from .mtools import FatImage

REG_DWORD = 4
REG_BINARY = 3
BIG_DATA = 0x3FD0  # the hive reader does not return a value larger than this, so it is not compared

CONFIG = "ReactOS/system32/config"
SYSTEM_HIVE = f"{CONFIG}/SYSTEM"
SOFTWARE_HIVE = f"{CONFIG}/SOFTWARE"
DEFAULT_HIVE = f"{CONFIG}/DEFAULT"
USER_HIVE = "Documents and Settings/Administrator/ntuser.dat"  # the account the build VM is signed in to, so what `HKCU` means

ROOTS = {
	"HKEY_LOCAL_MACHINE": "HKLM",
	"HKLM": "HKLM",
	"HKEY_CURRENT_USER": "HKCU",
	"HKCU": "HKCU",
	"HKEY_USERS": "HKU",
	"HKU": "HKU",
	"HKEY_CLASSES_ROOT": "HKCR",
	"HKCR": "HKCR",
}


class ControlSetError(ValueError):
	"""A SYSTEM hive whose `Select` key does not name a control set that exists."""


@dataclass(frozen=True)
class Expected:
	"""One value a settings file writes: `key` is the full key as the file writes it, `name` is "" for the default value."""

	key: str
	name: str
	kind: int
	data: bytes
	source: str = ""


@dataclass(frozen=True)
class Mismatch:
	where: str
	expected: str
	found: str

	def line(self) -> str:
		return f"{self.where}: expected {self.expected}, found {self.found}"


def _unescape(text: str) -> str:
	return re.sub(r"\\(.)", r"\1", text)


def _utf16(text: str) -> bytes:
	return (text + "\0").encode("utf-16-le")


def _join_continuations(text: str) -> list[str]:
	"""The lines of a `.reg` file with a trailing-backslash continuation (used by long `hex:` values) joined to one."""
	lines = []
	pending = ""
	for raw in text.lstrip("﻿").splitlines():
		line = raw.strip()
		if pending:
			line = pending + line
			pending = ""
		if line.endswith("\\") and HEX_START.search(line):
			pending = line[:-1]
			continue
		lines.append(line)
	if pending:
		lines.append(pending)
	return lines


HEX_START = re.compile(r"=hex(\([0-9a-fA-F]+\))?:", re.IGNORECASE)
NAMED_VALUE = re.compile(r'^"((?:[^"\\]|\\.)*)"=(.*)$')
HEX_VALUE = re.compile(r"^hex(?:\(([0-9a-fA-F]+)\))?:(.*)$")


def parse_reg(text: str, source: str = "", skipped: list[str] | None = None) -> list[Expected]:
	"""Every value a `.reg` file sets. Deleted keys and values are not read. A line it cannot read raises `ValueError`, or, when
	`skipped` is given, is added to it and left unchecked."""
	found = []
	current = None
	for line in _join_continuations(text):
		if not line or line.startswith(";") or line.startswith("Windows Registry Editor"):
			continue
		if line.startswith("["):
			current = None if line.startswith("[-") else line.strip("[]")
			continue
		if current is None:
			continue
		if line.startswith("@="):
			name, raw = "", line[2:]
		elif matched := NAMED_VALUE.match(line):
			name, raw = _unescape(matched.group(1)), matched.group(2).strip()
		else:
			if skipped is None:
				raise ValueError(f"{source}: cannot read the line {line!r}")
			skipped.append(f"{source}: {line[:60]}")
			continue
		if raw == "-":
			continue
		if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
			found.append(Expected(current, name, REG_SZ, _utf16(_unescape(raw[1:-1])), source))
		elif raw.lower().startswith("dword:"):
			found.append(Expected(current, name, REG_DWORD, struct.pack("<I", int(raw[6:], 16)), source))
		elif matched := HEX_VALUE.match(raw):
			kind = int(matched.group(1), 16) if matched.group(1) else REG_BINARY
			digits = [part.strip() for part in matched.group(2).split(",") if part.strip()]
			found.append(Expected(current, name, kind, bytes(int(part, 16) for part in digits), source))
		elif skipped is None:
			raise ValueError(f"{source}: cannot read the value {raw!r} of {name!r}")
		else:
			skipped.append(f"{source}: {line[:60]}")
	return found


def merge(values: list[Expected]) -> list[Expected]:
	"""The values that stand after every file has been applied in order: a later file's value for the same key and name wins."""
	last: dict[tuple[str, str], Expected] = {}
	for value in values:
		last[(value.key.lower(), value.name.lower())] = value
	return list(last.values())


def _normal(kind: int, data: bytes):
	"""A value in the form that is compared: text for strings (without the end marker), a list of text for a multi-string."""
	if kind in (REG_SZ, REG_EXPAND_SZ):
		return data.decode("utf-16-le", errors="replace").split("\0", 1)[0]
	if kind == REG_MULTI_SZ:
		return [part for part in data.decode("utf-16-le", errors="replace").split("\0") if part]
	if kind == REG_DWORD and len(data) == 4:
		return struct.unpack("<I", data)[0]
	return data


def describe(kind: int, data: bytes) -> str:
	value = _normal(kind, data)
	if kind in (REG_SZ, REG_EXPAND_SZ):
		return f'"{value}"'
	if kind == REG_MULTI_SZ:
		return "multi " + "; ".join(f'"{part}"' for part in value)
	if kind == REG_DWORD and isinstance(value, int):
		return f"dword:{value:08x}"
	return f"hex({kind:x}):" + ",".join(f"{byte:02x}" for byte in data[:24]) + ("..." if len(data) > 24 else "")


def active_control_set(system: Hive) -> str:
	"""The control set the machine starts with: `ControlSet00N`, N being `Select\\Current`. Raises `ControlSetError` when `Select` is
	missing, not a number, or names a set that is not in the hive."""
	select = system.open_key("Select")
	current = select.value("Current") if select is not None else None
	if current is None or current.kind != REG_DWORD or len(current.data) != 4:
		raise ControlSetError("the SYSTEM hive has no Select\\Current number")
	name = f"ControlSet{struct.unpack('<I', current.data)[0]:03d}"
	if system.open_key(name) is None:
		raise ControlSetError(f"Select\\Current names {name}, which the SYSTEM hive does not have")
	return name


class Hives:
	"""The hives of one image, each read once. `get` returns `(hive, "")` or `(None, why)`."""

	def __init__(self, image: FatImage):
		self.image = image
		self._cache: dict[str, tuple[Hive | None, str]] = {}

	def get(self, path: str) -> tuple[Hive | None, str]:
		if path not in self._cache:
			if not self.image.exists(path):
				self._cache[path] = (None, "the hive is not on the disk")
			else:
				try:
					self._cache[path] = (Hive(self.image.read(path)), "")
				except Exception as error:  # a failing mtools read is as unreadable as a corrupt hive
					self._cache[path] = (None, f"the hive cannot be read: {error}")
		return self._cache[path]


def locate(key: str, system: Hive | None) -> tuple[str, str] | str | None:
	"""(hive file, key path inside it) for a full key as a `.reg` file writes it. A string is the reason it cannot be placed (a
	missing control set); None is a key this check does not cover (another user's hive)."""
	root, _, rest = key.partition("\\")
	root = ROOTS.get(root.upper())
	if root == "HKLM":
		area, _, inner = rest.partition("\\")
		if area.upper() == "SOFTWARE":
			return SOFTWARE_HIVE, inner
		if area.upper() == "SYSTEM":
			first, _, tail = inner.partition("\\")
			if first.lower() == "currentcontrolset":
				if system is None:
					return "the SYSTEM hive is not readable"
				try:
					return SYSTEM_HIVE, f"{active_control_set(system)}\\{tail}".rstrip("\\")
				except ControlSetError as error:
					return str(error)
			return SYSTEM_HIVE, inner
		return None
	if root == "HKCU":
		return USER_HIVE, rest
	if root == "HKU":
		profile, _, inner = rest.partition("\\")
		return (DEFAULT_HIVE, inner) if profile.lower() == ".default" else None
	if root == "HKCR":
		return SOFTWARE_HIVE, f"Classes\\{rest}".rstrip("\\")
	return None


def _open(hive: Hive, path: str) -> Key | None:
	return hive.open_key(path) if path else hive.root()


def check_values(image: FatImage, expected: list[Expected], limit: int = 0) -> list[Mismatch]:
	"""Read each expected value back from the image's hives. A missing hive, key or value, a value of another type and a value with
	other data are each a `Mismatch` that names the expected and the found value."""
	hives = Hives(image)
	system, _ = hives.get(SYSTEM_HIVE)
	problems: list[Mismatch] = []
	reported_hives: set[str] = set()
	for item in expected:
		where = f"{item.key}\\{item.name or '(default)'}"
		placed = locate(item.key, system)
		if placed is None:
			continue
		if isinstance(placed, str):
			problems.append(Mismatch(where, describe(item.kind, item.data), placed))
			continue
		path, inner = placed
		hive, why = hives.get(path)
		if hive is None:
			if path not in reported_hives:
				reported_hives.add(path)
				problems.append(Mismatch(path, "a readable hive", why))
			continue
		if len(item.data) > BIG_DATA:
			continue
		try:
			key = _open(hive, inner)
			value = key.value(item.name) if key is not None else None
		except HiveError as error:
			problems.append(Mismatch(where, describe(item.kind, item.data), f"the hive is damaged: {error}"))
			continue
		wanted = describe(item.kind, item.data)
		if key is None:
			problems.append(Mismatch(where, wanted, "no such key"))
		elif value is None:
			problems.append(Mismatch(where, wanted, "no such value"))
		elif value.kind != item.kind or _normal(value.kind, value.data) != _normal(item.kind, item.data):
			problems.append(Mismatch(where, wanted, describe(value.kind, value.data)))
		if limit and len(problems) >= limit:
			break
	return problems
