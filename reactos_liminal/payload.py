# The payload manifest: what `rl image` wrote, patched and removed, read back from the finished image, and the reader that turns it into
# the second Setup cabinet's file list. The file format is described in `docs/pipeline.md` ("The payload manifest").
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# The writer takes claims (a path, its kind and where its bytes came from) in the order the build made them, reads each file back from
# the image so a later write that replaced an earlier one shows its own hash, and gives canonical JSON: sorted keys, a fixed indent,
# one final newline and nothing that depends on the machine or the clock, so equal inputs give equal bytes.
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .cabinet_payload import PayloadFile, validate
from .isobuild import IsoBuildError
from .mtools import FatImage

SCHEMA = 1
SUFFIX = ".payload.json"
KINDS = ("patched", "added", "generated", "shortcut")
CABINET_KINDS = ("patched", "added", "generated")  # a shortcut sits in a profile folder that does not exist until the first logon
REMOVAL_KINDS = ("file", "folder")
REMOVED_BY = ("trim", "stock-wallpapers", "shortcut-removal")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class PayloadError(Exception):
	"""A manifest that cannot be written, read or checked."""


def sha256_bytes(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def stock_hash(before: str) -> str | None:
	"""The stock SHA-256 a patcher recorded, or None when the file was not on the stock disk."""
	return before if HEX64.match(before) else None


@dataclass
class Claim:
	"""One write the build made, before it is read back. A later claim for a path replaces an earlier one."""

	path: str
	kind: str  # patched, added, generated or shortcut
	source: dict
	stock_sha256: str | None = None
	known_sha256: str | None = None  # what the writer says it produced, kept when a later write replaces it


@dataclass
class Removal:
	path: str
	kind: str
	by: str


def _source(kind: str, name: str, pin: str | None = None) -> dict:
	source = {"kind": kind, "name": name}
	if pin:
		source["pin"] = pin
	return source


def patcher_source(name: str) -> dict:
	return _source("patcher", name)


def recipe_source(name: str, pin: str | None = None) -> dict:
	return _source("recipe", name, pin)


def afterglow_source(name: str, pin: str | None = None) -> dict:
	return _source("afterglow", name, pin)


def generated_source(name: str) -> dict:
	return _source("generated", name)


def canonical(document: dict) -> bytes:
	"""The document as the bytes written to disk."""
	return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def _names_in(disk: FatImage, folder: str, listings: dict[str, list[str]]) -> list[str]:
	"""The names in a folder as the disk spells them, hidden and system files included (`freeldr.ini` is both)."""
	key = folder.casefold()
	if key not in listings:
		target = f"::/{folder}" if folder else "::/"
		done = disk.run("mdir", "-a", "-b", target, check=False)
		prefix = f"::/{folder}/" if folder else "::/"
		lines = done.stdout.decode(errors="replace").splitlines() if done.returncode == 0 else []
		names = [line[len(prefix) :].rstrip("/") for line in lines if line.startswith(prefix)]  # a folder is listed with a trailing slash
		listings[key] = [name for name in names if name and "/" not in name]
	return listings[key]


def resolve_path(disk: FatImage, path: str, listings: dict[str, list[str]] | None = None) -> str | None:
	"""The path as the disk spells it, found by matching each component against its folder's listing without regard to case, or None
	when a component is not there."""
	listings = {} if listings is None else listings
	found: list[str] = []
	for part in path.split("/"):
		match = next((name for name in _names_in(disk, "/".join(found), listings) if name.casefold() == part.casefold()), None)
		if match is None:
			return None
		found.append(match)
	return "/".join(found)


def build_manifest(
	disk: FatImage,
	claims: list[Claim],
	removals: list[Removal],
	registry: dict,
	recipe_info: dict,
	lock_sha256: str,
) -> dict:
	"""The manifest document. Every claimed file is read back from `disk`; a claimed file that is not there is an error, because the
	manifest would describe something the image does not hold."""
	latest: dict[str, Claim] = {}
	superseded: dict[str, list[dict]] = {}
	for claim in claims:
		key = claim.path.casefold()
		earlier = latest.get(key)
		if earlier is not None and earlier.known_sha256 and earlier.source["kind"] == "patcher":
			superseded.setdefault(key, []).append({"sha256": earlier.known_sha256, "source": earlier.source})
		latest[key] = claim
	files = []
	listings: dict[str, list[str]] = {}
	for key, claim in sorted(latest.items()):
		spelled = resolve_path(disk, claim.path, listings)
		if spelled is None:
			raise PayloadError(f"{claim.path} was written by {claim.source['name']} but is not on the finished image")
		data = disk.read(spelled)
		entry = {
			"path": spelled,
			"sha256": sha256_bytes(data),
			"size": len(data),
			"kind": claim.kind,
			"source": claim.source,
		}
		if claim.kind == "patched":
			entry["stock_sha256"] = claim.stock_sha256
		history = [item for item in superseded.get(key, []) if item["sha256"] != entry["sha256"] or item["source"] != claim.source]
		if history:
			entry["superseded"] = history
		files.append(entry)
	final = {entry["path"].casefold() for entry in files}
	gone = sorted(
		{(item.path.casefold(), item.by): item for item in removals if item.kind == "folder" or item.path.casefold() not in final}.values(),
		key=lambda item: (item.path.casefold(), item.by),
	)
	return {
		"schema": SCHEMA,
		"recipe": recipe_info,
		"lock": {"sha256": lock_sha256},
		"files": files,
		"removals": [{"path": item.path, "kind": item.kind, "by": item.by} for item in gone],
		"registry": registry,
	}


def write_manifest(path: Path, document: dict) -> None:
	path.write_bytes(canonical(document))


# --- the reader ---


@dataclass(frozen=True)
class FileEntry:
	path: str
	sha256: str
	size: int
	kind: str
	source: dict
	stock_sha256: str | None = None
	superseded: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Manifest:
	schema: int
	recipe: dict
	lock_sha256: str
	files: tuple[FileEntry, ...]
	removals: tuple[Removal, ...]
	registry: dict

	def entry(self, path: str) -> FileEntry | None:
		for item in self.files:
			if item.path.casefold() == path.casefold():
				return item
		return None


def _require(condition: bool, where: str, what: str) -> None:
	if not condition:
		raise PayloadError(f"payload manifest {where}: {what}")


def _hex(value: object, where: str) -> str:
	_require(isinstance(value, str) and bool(HEX64.match(value)), where, "expected 64 lowercase hex digits (a SHA-256)")
	return value  # type: ignore[return-value]


def _source_of(value: object, where: str) -> dict:
	_require(isinstance(value, dict), where, "expected an object")
	assert isinstance(value, dict)
	_require(isinstance(value.get("kind"), str) and isinstance(value.get("name"), str), where, "needs a string 'kind' and 'name'")
	_require("pin" not in value or isinstance(value["pin"], str), where, "'pin' must be a string")
	return value


def parse(document: object) -> Manifest:
	"""Check a decoded manifest and return it. Unknown keys are ignored, so a later version may add them; a different `schema` number is
	refused."""
	_require(isinstance(document, dict), "", "expected a JSON object")
	assert isinstance(document, dict)
	schema = document.get("schema")
	_require(isinstance(schema, int) and not isinstance(schema, bool), "schema", "a number is required")
	_require(schema == SCHEMA, "schema", f"version {schema} is not supported (this reader reads version {SCHEMA})")
	recipe = document.get("recipe")
	_require(isinstance(recipe, dict) and isinstance(recipe.get("name"), str), "recipe", "needs a string 'name'")
	_hex(recipe.get("sha256"), "recipe.sha256")
	lock = document.get("lock")
	_require(isinstance(lock, dict), "lock", "expected an object")
	lock_sha256 = _hex(lock.get("sha256"), "lock.sha256")
	raw_files = document.get("files")
	_require(isinstance(raw_files, list), "files", "expected a list")
	files = []
	seen: set[str] = set()
	for number, raw in enumerate(raw_files):
		where = f"files[{number}]"
		_require(isinstance(raw, dict), where, "expected an object")
		path = raw.get("path")
		_require(isinstance(path, str) and bool(path), where, "needs a 'path'")
		_require(
			not path.startswith("/") and "\\" not in path and ".." not in path.split("/"),
			where,
			f"path {path!r} must use forward slashes, no leading slash and no '..'",
		)
		_require(path.casefold() not in seen, where, f"path {path!r} is listed twice")
		seen.add(path.casefold())
		size = raw.get("size")
		_require(isinstance(size, int) and not isinstance(size, bool) and size >= 0, where, "'size' must be a whole number")
		kind = raw.get("kind")
		_require(kind in KINDS, where, f"'kind' must be one of {', '.join(KINDS)}")
		stock = raw.get("stock_sha256")
		if kind == "patched":
			stock = _hex(stock, f"{where}.stock_sha256")
		else:
			_require(stock is None, where, "only a patched file has a 'stock_sha256'")
		history = raw.get("superseded", [])
		_require(isinstance(history, list), where, "'superseded' must be a list")
		for position, item in enumerate(history):
			_require(isinstance(item, dict), f"{where}.superseded[{position}]", "expected an object")
			_hex(item.get("sha256"), f"{where}.superseded[{position}].sha256")
			_source_of(item.get("source"), f"{where}.superseded[{position}].source")
		files.append(
			FileEntry(
				path,
				_hex(raw.get("sha256"), f"{where}.sha256"),
				size,
				kind,
				_source_of(raw.get("source"), f"{where}.source"),
				stock,
				tuple(history),
			)
		)
	raw_removals = document.get("removals")
	_require(isinstance(raw_removals, list), "removals", "expected a list")
	removals = []
	for number, raw in enumerate(raw_removals):
		where = f"removals[{number}]"
		_require(isinstance(raw, dict) and isinstance(raw.get("path"), str), where, "needs a 'path'")
		_require(raw.get("kind") in REMOVAL_KINDS, where, f"'kind' must be one of {', '.join(REMOVAL_KINDS)}")
		_require(raw.get("by") in REMOVED_BY, where, f"'by' must be one of {', '.join(REMOVED_BY)}")
		removals.append(Removal(raw["path"], raw["kind"], raw["by"]))
	registry = document.get("registry")
	_require(isinstance(registry, dict), "registry", "expected an object")
	assert isinstance(registry, dict)
	_require(isinstance(registry.get("applied"), bool), "registry.applied", "expected true or false")
	for list_name, needed in (("files", ("name", "cd_name", "sha256")), ("values", ("key", "name", "type", "data", "source"))):
		items = registry.get(list_name)
		_require(isinstance(items, list), f"registry.{list_name}", "expected a list")
		for number, item in enumerate(items):
			where = f"registry.{list_name}[{number}]"
			_require(isinstance(item, dict) and all(name in item for name in needed), where, f"needs {', '.join(needed)}")
			if list_name == "files":
				_hex(item["sha256"], f"{where}.sha256")
	return Manifest(schema, recipe, lock_sha256, tuple(files), tuple(removals), registry)


def load(path: Path) -> Manifest:
	"""Read and check a manifest file."""
	try:
		document = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, ValueError) as error:
		raise PayloadError(f"cannot read the payload manifest {path}: {error}") from error
	return parse(document)


# --- the cabinet split ---


@dataclass(frozen=True)
class Refused:
	path: str
	reason: str


@dataclass(frozen=True)
class CabinetSplit:
	files: list[PayloadFile] = field(default_factory=list)
	refused: list[Refused] = field(default_factory=list)  # files that belong in the cabinet and cannot go
	skipped: list[Refused] = field(default_factory=list)  # files whose kind does not go in the cabinet
	outside: list[PayloadFile] = field(default_factory=list)  # files for a folder outside the install folder, when asked for apart


def _directory(path: str, install_dir: str) -> tuple[str, str] | str:
	"""`(directory, name)` as Setup spells them, or the reason the cabinet cannot hold the path."""
	*folders, name = path.split("/")
	if not folders:
		return "the cabinet has no folder for the root of the drive"
	if folders[0].casefold() == install_dir.casefold():
		return ("\\".join(folders[1:]) or "\\", name)
	return ("\\" + "\\".join(folders), name)


def to_cabinet_payload(
	manifest: Manifest, read: Callable[[str], bytes], install_dir: str = "ReactOS", absolute_folders: bool = True
) -> CabinetSplit:
	"""The files of `manifest` that belong in `i386/afterglow.cab`, each with its Setup folder. `read(path)` gives a file's bytes, from the
	image or from a tree built from it; the bytes are checked against the manifest's SHA-256. A path the cabinet cannot carry is listed in
	`refused` with the reason; a shortcut is listed in `skipped`. With `absolute_folders` off, a file for a folder outside the install
	folder (`\\Sounds`) is returned in `outside` instead, because Setup 0.4.16 makes such a folder and copies nothing into it."""
	accepted: list[PayloadFile] = []
	outside: list[PayloadFile] = []
	refused: list[Refused] = []
	skipped: list[Refused] = []
	spellings: dict[str, str] = {}
	by_name: dict[str, tuple[str, bytes]] = {}
	for entry in sorted(manifest.files, key=lambda item: item.path.casefold()):
		if entry.kind not in CABINET_KINDS:
			skipped.append(Refused(entry.path, f"a {entry.kind} stays out of the cabinet"))
			continue
		place = _directory(entry.path, install_dir)
		if isinstance(place, str):
			refused.append(Refused(entry.path, place))
			continue
		directory, name = place
		directory = spellings.setdefault(directory.casefold(), directory)
		try:
			data = read(entry.path)
		except (OSError, KeyError) as error:
			refused.append(Refused(entry.path, f"its bytes cannot be read ({error})"))
			continue
		if sha256_bytes(data) != entry.sha256:
			refused.append(Refused(entry.path, "its bytes do not match the manifest's SHA-256"))
			continue
		held = by_name.get(name.casefold())
		if held is not None and held[1] != data:
			refused.append(
				Refused(entry.path, f"a different file named {name!r} is already in the cabinet ({held[0]}); the cabinet is flat")
			)
			continue
		candidate = PayloadFile(directory, name, data)
		try:
			validate([candidate])
		except IsoBuildError as error:
			refused.append(Refused(entry.path, str(error)))
			continue
		by_name.setdefault(name.casefold(), (entry.path, data))
		if not absolute_folders and directory.startswith("\\") and directory != "\\":
			outside.append(candidate)
			continue
		accepted.append(candidate)
	return CabinetSplit(validate(accepted) if accepted else [], refused, skipped, outside)


# --- CHANGES.txt against the manifest ---

SECTION = re.compile(r"^(\d)\. ")


def _changes_sections(text: str) -> dict[int, list[str]]:
	sections: dict[int, list[str]] = {}
	current = 0
	for line in text.replace("\r\n", "\n").split("\n"):
		if match := SECTION.match(line):
			current = int(match.group(1))
			sections[current] = []
		elif current:
			sections[current].append(line)
	return sections


def check_changes(manifest: Manifest, changes: bytes) -> list[str]:
	"""Problems where `CHANGES.txt` and the manifest disagree, as sentences; empty when they agree. Compared: the patched files with
	their reported "after" sums, the added files, the removals and whether the settings were applied."""
	problems: list[str] = []
	sections = _changes_sections(changes.decode("ascii", errors="replace"))
	listed: dict[str, str | None] = {}
	patched_lines = sections.get(2, [])
	for position, line in enumerate(patched_lines):
		if line.startswith("  ") and not line.startswith("    ") and line.strip() != "none":
			after = None
			for follow in patched_lines[position + 1 :]:
				if not follow.startswith("    "):
					break
				if follow.strip().startswith("after:"):
					after = follow.split(":", 1)[1].strip()
			listed[line.strip()] = after
	for line in sections.get(4, []):
		text = line.strip()
		if line.startswith("  ") and text != "none" and not text.startswith("LICENSES,"):
			listed.setdefault(text, None)
	keyed = {path.casefold(): (path, after) for path, after in listed.items()}
	for path, after in listed.items():
		entry = manifest.entry(path)
		if entry is None:
			problems.append(f"CHANGES.txt lists {path}, which the manifest does not hold")
		elif after is not None and after != entry.sha256 and all(item["sha256"] != after for item in entry.superseded):
			problems.append(f"CHANGES.txt reports {path} as {after}, but the manifest has {entry.sha256}")
	for entry in manifest.files:
		if entry.kind in ("patched", "added") and entry.path.casefold() not in keyed:
			problems.append(f"the manifest holds {entry.path}, which CHANGES.txt does not list")
	final = {entry.path.casefold() for entry in manifest.files}
	removed = {item.path.casefold() for item in manifest.removals}
	written: set[str] = set()
	for line in sections.get(3, []):
		match = re.match(r"^  (?:folder|file  ) (.+)$", line)
		if match:
			written.add(match.group(1).strip().casefold())
			if match.group(1).strip().casefold() not in removed and match.group(1).strip().casefold() not in final:
				problems.append(f"CHANGES.txt lists {match.group(1).strip()} as removed, which the manifest does not")
	for item in manifest.removals:
		if item.by in ("trim", "stock-wallpapers") and item.path.casefold() not in written:
			problems.append(f"the manifest removes {item.path}, which CHANGES.txt does not list")
	says_not_applied = any("not applied in this build" in line for line in sections.get(5, []))
	if says_not_applied == manifest.registry["applied"]:
		problems.append("CHANGES.txt and the manifest disagree on whether the settings were applied")
	return problems
