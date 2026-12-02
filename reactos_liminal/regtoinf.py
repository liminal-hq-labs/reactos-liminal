# Turn `.reg` text into an `AddReg` section of an `.inf` file, which setupapi applies when the live environment registers itself.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# A `.reg` file says what to write; an `.inf` `AddReg` line says the same with a root, a key, a value name, a flags word and the data:
# `HKLM,"Software\Key","Name",0x00010001,0x00000001`. The flags are setupapi's (REG_SZ is 0, REG_BINARY 0x1, REG_DWORD 0x10001,
# REG_MULTI_SZ 0x10000, REG_EXPAND_SZ 0x20000, and 0x4 deletes the value). This converter reads the lines `regcheck.parse_reg` reads
# (string, dword and `hex(N)` values, a trailing-backslash continuation) and in addition `"name"=-`, which deletes a value. It refuses,
# with the file and the line, what an `.inf` cannot say: a deleted key, a QWORD or other exotic type, a character outside printable
# ASCII, a MULTI_SZ with an empty string, a key with no subkey.
#
# In an `.inf` string `%` starts a string key or a directory id, so a literal one is written `%%`. The one deliberate use of a directory
# id is `windir_dirid`: data that starts `C:\ReactOS\` (where the image's settings put things) is written `%10%\`, the Windows folder of
# whatever volume the system is running from, which on the live disc is not the image's `C:`.
import re
from collections.abc import Mapping
from dataclasses import dataclass

from .regcheck import HEX_VALUE, NAMED_VALUE, ROOTS, _join_continuations

REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_MULTI_SZ = 7

FLAGS = {REG_SZ: 0x00000000, REG_BINARY: 0x00000001, REG_DWORD: 0x00010001, REG_MULTI_SZ: 0x00010000, REG_EXPAND_SZ: 0x00020000}
FLAG_DELETE_VALUE = 0x00000004
# What setupapi calls each root. `HKEY_CLASSES_ROOT` and the others are written the short way.
INF_ROOTS = {"HKLM": "HKLM", "HKCU": "HKCU", "HKU": "HKU", "HKCR": "HKCR"}
IMAGE_WINDIR = "C:\\ReactOS\\"
WINDIR_DIRID = "%10%\\"
DEFAULT_USER = ".DEFAULT"


class RegConvertError(ValueError):
	"""A `.reg` file that cannot be written as `AddReg` lines. The message names the file and the line."""


@dataclass(frozen=True)
class RegOp:
	"""One write or one value deletion. `kind` is a registry type (`REG_*`) for a write and 0 for a deletion; `value` is a `str` (SZ,
	EXPAND_SZ), an `int` (DWORD), `bytes` (BINARY), a `list[str]` (MULTI_SZ), or None for a deletion."""

	root: str
	key: str
	name: str
	kind: int
	value: str | int | bytes | list[str] | None
	source: str = ""

	def identity(self) -> tuple[str, str, str]:
		return (self.root, self.key.casefold(), self.name.casefold())


def _fail(source: str, line: str, why: str) -> RegConvertError:
	return RegConvertError(f"{source or 'registry text'}: {why}: {line[:80]!r}")


def _split_key(text: str, source: str, line: str, hkcu: str) -> tuple[str, str]:
	root, _, key = text.partition("\\")
	short = ROOTS.get(root.upper())
	if short is None:
		raise _fail(source, line, f"unknown registry root {root!r}")
	if not key:
		raise _fail(source, line, "a key with no subkey cannot be written")
	if short == "HKCU" and hkcu == "HKU.DEFAULT":
		return "HKU", f"{DEFAULT_USER}\\{key}"
	return short, key


def _text(raw: bytes, source: str, line: str) -> str:
	if len(raw) % 2:
		raise _fail(source, line, "a string value has an odd number of bytes")
	return raw.decode("utf-16-le", errors="strict")


def _hex_value(kind: int, digits: bytes, source: str, line: str) -> tuple[int, object]:
	try:
		if kind in (REG_SZ, REG_EXPAND_SZ):
			text = _text(digits, source, line)
			if not text.endswith("\0") or "\0" in text[:-1]:
				raise _fail(source, line, "a string value must be one string ended by one NUL")
			return kind, text[:-1]
		if kind == REG_MULTI_SZ:
			text = _text(digits, source, line)
			if not text.endswith("\0\0") and text != "\0":
				raise _fail(source, line, "a MULTI_SZ value must end in two NULs")
			parts = text[:-2].split("\0") if text != "\0" else []
			if not parts or any(not part for part in parts):
				raise _fail(source, line, "an .inf cannot say an empty MULTI_SZ or an empty string inside one")
			return kind, parts
	except UnicodeDecodeError as error:
		raise _fail(source, line, f"a string value is not UTF-16 ({error.reason})") from None
	if kind == REG_DWORD:
		if len(digits) != 4:
			raise _fail(source, line, "a DWORD written as hex(4) must be four bytes")
		return kind, int.from_bytes(digits, "little")
	if kind == REG_BINARY:
		return kind, digits
	raise _fail(source, line, f"registry type {kind} (hex({kind:x})) cannot be written in an AddReg section")


def parse_reg_ops(text: str, source: str = "", hkcu: str = "HKCU") -> list[RegOp]:
	"""Every write and value deletion in a `.reg` text, in order. A deleted key, an unreadable line, or a type an `.inf` cannot say
	raises `RegConvertError`."""
	if hkcu not in ("HKCU", "HKU.DEFAULT"):
		raise ValueError("hkcu must be 'HKCU' or 'HKU.DEFAULT'")
	ops: list[RegOp] = []
	current: tuple[str, str] | None = None
	for line in _join_continuations(text):
		if not line or line.startswith(";") or line.startswith("Windows Registry Editor"):
			continue
		if line.startswith("["):
			if not line.endswith("]"):
				raise _fail(source, line, "a key header is not closed")
			if line.startswith("[-"):
				raise _fail(source, line, "deleting a key cannot be written as an AddReg line")
			current = _split_key(line[1:-1], source, line, hkcu)
			continue
		if current is None:
			raise _fail(source, line, "a value before any key")
		if line.startswith("@="):
			name, raw = "", line[2:].strip()
		elif matched := NAMED_VALUE.match(line):
			name, raw = re.sub(r"\\(.)", r"\1", matched.group(1)), matched.group(2).strip()
		else:
			raise _fail(source, line, "cannot read the line")
		root, key = current
		if raw == "-":
			ops.append(RegOp(root, key, name, 0, None, source))
		elif len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
			ops.append(RegOp(root, key, name, REG_SZ, re.sub(r"\\(.)", r"\1", raw[1:-1]), source))
		elif raw.lower().startswith("dword:"):
			try:
				number = int(raw[6:], 16)
			except ValueError:
				raise _fail(source, line, "a DWORD is not hexadecimal") from None
			if not 0 <= number <= 0xFFFFFFFF:
				raise _fail(source, line, "a DWORD does not fit in 32 bits")
			ops.append(RegOp(root, key, name, REG_DWORD, number, source))
		elif matched := HEX_VALUE.match(raw):
			kind = int(matched.group(1), 16) if matched.group(1) else REG_BINARY
			parts = [part.strip() for part in matched.group(2).split(",") if part.strip()]
			try:
				digits = bytes(int(part, 16) for part in parts)
			except ValueError:
				raise _fail(source, line, "a hex value holds a byte that is not hexadecimal") from None
			kind, value = _hex_value(kind, digits, source, line)
			ops.append(RegOp(root, key, name, kind, value, source))  # type: ignore[arg-type]
		else:
			raise _fail(source, line, "cannot read the value")
	return ops


def _quote(text: str, source: str, windir_dirid: bool = False) -> str:
	"""An `.inf` quoted string: `"` doubled, `%` doubled, printable ASCII only. With `windir_dirid` the image's Windows folder prefix
	becomes the directory id that names the running system's own."""
	for char in text:
		if not 0x20 <= ord(char) <= 0x7E:
			raise RegConvertError(f"{source or 'registry text'}: {text[:60]!r} holds a character an .inf string cannot carry")
	head = ""
	if windir_dirid and text.upper().startswith(IMAGE_WINDIR.upper()):
		head, text = WINDIR_DIRID, text[len(IMAGE_WINDIR) :]
	return '"' + head + text.replace("%", "%%").replace('"', '""') + '"'


def addreg_line(op: RegOp, windir_dirid: bool = False) -> str:
	"""The `AddReg` line for one operation."""
	where = f"{INF_ROOTS[op.root]},{_quote(op.key, op.source)},{_quote(op.name, op.source) if op.name else ''}"
	if op.kind == 0:
		return f"{where},0x{FLAG_DELETE_VALUE:08x}"
	flags = f"0x{FLAGS[op.kind]:08x}"
	value = op.value
	if op.kind == REG_SZ or op.kind == REG_EXPAND_SZ:
		assert isinstance(value, str)
		return f"{where},{flags},{_quote(value, op.source, windir_dirid and op.kind == REG_SZ)}"
	if op.kind == REG_MULTI_SZ:
		assert isinstance(value, list)
		return f"{where},{flags}," + ",".join(_quote(part, op.source) for part in value)
	if op.kind == REG_DWORD:
		assert isinstance(value, int)
		return f"{where},{flags},0x{value:08x}"
	assert isinstance(value, bytes)
	return f"{where},{flags}" + "".join(f",{byte:02x}" for byte in value)


def reg_ops(texts: Mapping[str, str] | str, hkcu: str = "HKCU") -> list[RegOp]:
	"""The operations of one `.reg` text, or of several (`{name: text}`) applied in order, where a later write or deletion of the same
	key and value replaces an earlier one. The first occurrence keeps its place."""
	named = {"": texts} if isinstance(texts, str) else texts
	final: dict[tuple[str, str, str], RegOp] = {}
	for source, text in named.items():
		for op in parse_reg_ops(text, source, hkcu):
			final[op.identity()] = op
	return list(final.values())


def reg_to_addreg(
	texts: Mapping[str, str] | str,
	section: str = "AfterglowLive",
	hkcu: str = "HKCU",
	windir_dirid: bool = True,
) -> str:
	"""An `.inf` section called `section` holding the `AddReg` lines for `.reg` text (one string, or `{name: text}` applied in order).
	Lines end in CR LF. `hkcu` is `HKCU` (written as such) or `HKU.DEFAULT` (written under `HKU\\.DEFAULT`, the hive a process running as
	the system sees as its own)."""
	if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*", section):
		raise ValueError(f"{section!r} is not a section name")
	lines = [f"[{section}]"] + [addreg_line(op, windir_dirid) for op in reg_ops(texts, hkcu)]
	return "\r\n".join(lines) + "\r\n"


__all__ = ["RegConvertError", "RegOp", "addreg_line", "parse_reg_ops", "reg_ops", "reg_to_addreg"]
