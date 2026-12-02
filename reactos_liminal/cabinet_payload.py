# What goes in the second Setup cabinet: a list of files, each with the folder Setup copies it to.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# A payload entry is `(directory, name, data)`. The directory is spelled as in a Setup `.inf` `[Directories]` line: relative to the
# installation folder (`system32\drivers`), `\` for the installation folder itself, or a name starting with `\` for a folder taken from
# the drive's root (`\Sounds`). The cabinet is flat, so a name is one file: the same file may be listed under several directories, but
# two different files may not share a name. `load_payload` reads the JSON form:
#
#     {"files": [{"directory": "\\Sounds", "name": "tune.wav", "source": "media/tune.wav"}]}
#
# where `source` is relative to the JSON file.
import json
from dataclasses import dataclass
from pathlib import Path

from .isobuild import IsoBuildError

FORBIDDEN_NAME = set('"\\/:*?<>|\r\n\t\0')


@dataclass(frozen=True)
class PayloadFile:
	directory: str
	name: str
	data: bytes


def _check_text(value: str, what: str) -> None:
	if not value or any(ord(char) < 32 for char in value) or '"' in value:
		raise IsoBuildError(f"payload {what} {value!r} is empty or holds a control character or a double quote")


def validate(files: list[PayloadFile]) -> list[PayloadFile]:
	"""The entries without repeats, sorted by directory and name, or an error: a bad name or folder, a folder spelled two ways, or two
	different files with one name."""
	if not files:
		raise IsoBuildError("a cabinet needs at least one file")
	spellings: dict[str, str] = {}
	contents: dict[str, bytes] = {}
	unique: dict[tuple[str, str], PayloadFile] = {}
	for entry in files:
		_check_text(entry.directory, "folder")
		_check_text(entry.name, "file name")
		if any(char in FORBIDDEN_NAME for char in entry.name) or entry.name.startswith(("-", ".")) or entry.name != entry.name.strip():
			raise IsoBuildError(f"payload file name {entry.name!r} is not a plain file name")
		if any(part == ".." for part in entry.directory.split("\\")) or "/" in entry.directory:
			raise IsoBuildError(f"payload folder {entry.directory!r} must use backslashes and no '..'")
		seen = spellings.setdefault(entry.directory.casefold(), entry.directory)
		if seen != entry.directory:
			raise IsoBuildError(f"payload folder is spelled {seen!r} and {entry.directory!r}")
		held = contents.setdefault(entry.name.casefold(), entry.data)
		if held != entry.data:
			raise IsoBuildError(f"two different files are named {entry.name!r}: a cabinet holds one file of each name")
		unique[(entry.directory, entry.name.casefold())] = entry
	return sorted(unique.values(), key=lambda entry: (entry.directory, entry.name.casefold()))


def load_payload(path: Path) -> list[PayloadFile]:
	"""A payload from its JSON file (see the top of this module)."""
	document = json.loads(path.read_text(encoding="utf-8"))
	entries = document.get("files") if isinstance(document, dict) else None
	if not isinstance(entries, list):
		raise IsoBuildError(f"{path}: expected an object with a 'files' list")
	files = []
	for entry in entries:
		if not isinstance(entry, dict) or not {"directory", "name", "source"} <= entry.keys():
			raise IsoBuildError(f"{path}: each file needs 'directory', 'name' and 'source'")
		source = (path.parent / entry["source"]).resolve()
		if not source.is_file():
			raise IsoBuildError(f"{path}: source {entry['source']!r} is not a file")
		files.append(PayloadFile(entry["directory"], entry["name"], source.read_bytes()))
	return validate(files)
