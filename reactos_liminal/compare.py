# Compare two disk images that should be the same Afterglow system: the `rl image` disk and a disk installed from the install CD.
#
# Both images are only read. What must match: the set of paths, the SHA-256 of every payload file, the paths the trim removes, every
# registry value the settings files write, the Winlogon shell and GINA, the theme, the sound scheme and `freeldr.ini`. What may
# differ is a data file with a reason for each entry (`compare_allow.json`), which a caller may extend.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import fnmatch
import hashlib
import json
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .hive import REG_BINARY, REG_EXPAND_SZ, REG_MULTI_SZ, REG_SZ, HiveError, RegistryValue
from .mtools import FatImage, MtoolsError
from .regcheck import (
	REG_DWORD,
	ROOTS,
	SOFTWARE_HIVE,
	USER_HIVE,
	Expected,
	Hives,
	check_values,
	merge,
	parse_reg,
)
from .safepaths import StagedOutput, is_owned_file, validate_output

ALLOW_FILE = Path(__file__).resolve().parent / "compare_allow.json"
REPORT_SCHEMA = 1
DEFAULT_HIVE = "ReactOS/system32/config/DEFAULT"

AREAS = ("paths", "files", "removals", "registry", "winlogon", "theme", "sounds", "freeldr")

WINLOGON = "Microsoft\\Windows NT\\CurrentVersion\\Winlogon"
THEME = "Microsoft\\Windows\\CurrentVersion\\ThemeManager"
# (area, label shown, hive file, key path inside it): each key and everything below it must be the same in both images.
SUBTREES = (
	("theme", "HKLM\\SOFTWARE\\" + THEME, SOFTWARE_HIVE, THEME),
	("theme", "HKCU\\Software\\" + THEME, USER_HIVE, "Software\\" + THEME),
	("sounds", "HKCU\\AppEvents\\Schemes", USER_HIVE, "AppEvents\\Schemes"),
	("sounds", "HKU\\.DEFAULT\\AppEvents\\Schemes", DEFAULT_HIVE, "AppEvents\\Schemes"),
)
WINLOGON_VALUES = ("Shell", "GinaDLL")
KIND_NAMES = {
	"REG_SZ": REG_SZ,
	"REG_EXPAND_SZ": REG_EXPAND_SZ,
	"REG_BINARY": REG_BINARY,
	"REG_DWORD": REG_DWORD,
	"REG_MULTI_SZ": REG_MULTI_SZ,
}


class CompareError(Exception):
	"""A comparison that cannot be made: an image in use or not rl's, a bad manifest or allow-list."""


@dataclass(frozen=True)
class AllowEntry:
	applies: str  # "path" or "registry"
	pattern: str
	reason: str


@dataclass(frozen=True)
class Mismatch:
	area: str
	where: str
	expected: str
	found: str
	image: str = ""  # "a" or "b" when the difference is in one image only

	def line(self) -> str:
		side = f" [{self.image}]" if self.image else ""
		return f"{self.where}{side}: expected {self.expected}, found {self.found}"

	def as_dict(self) -> dict:
		return {"area": self.area, "where": self.where, "expected": self.expected, "found": self.found, "image": self.image}


@dataclass
class Report:
	image_a: str
	image_b: str
	counts: dict[str, int] = field(default_factory=dict)
	allowed: dict[str, int] = field(default_factory=dict)
	manifest: dict[str, str] = field(default_factory=dict)
	mismatches: list[Mismatch] = field(default_factory=list)

	@property
	def ok(self) -> bool:
		return not self.mismatches

	def sorted_mismatches(self) -> list[Mismatch]:
		order = {area: index for index, area in enumerate(AREAS)}
		return sorted(self.mismatches, key=lambda item: (order.get(item.area, len(order)), item.where.lower(), item.image, item.expected))

	def as_dict(self) -> dict:
		return {
			"schema": REPORT_SCHEMA,
			"ok": self.ok,
			"images": {"a": self.image_a, "b": self.image_b},
			"manifest": dict(sorted(self.manifest.items())),
			"counts": dict(sorted(self.counts.items())),
			"allowed": dict(sorted(self.allowed.items())),
			"mismatches": [item.as_dict() for item in self.sorted_mismatches()],
		}

	def json_text(self) -> str:
		return json.dumps(self.as_dict(), indent="\t", sort_keys=True) + "\n"

	def render(self) -> str:
		lines = [f"Parity check: a = {self.image_a}, b = {self.image_b}", ""]
		for name, value in sorted(self.counts.items()):
			lines.append(f"  {name}: {value}")
		if self.allowed:
			lines.append("  allowed to differ:")
			lines += [f"    {pattern}: {count}" for pattern, count in sorted(self.allowed.items())]
		lines.append("")
		if self.ok:
			lines.append("The two images match.")
		else:
			by_area: dict[str, list[Mismatch]] = {}
			for item in self.sorted_mismatches():
				by_area.setdefault(item.area, []).append(item)
			lines.append(f"{len(self.mismatches)} mismatch(es):")
			for area, items in by_area.items():
				lines.append(f"  {area} ({len(items)}):")
				lines += [f"    {item.line()}" for item in items]
		return "\n".join(lines) + "\n"


class Allow:
	"""The patterns that may differ. A path pattern is matched against the path inside the partition, a registry pattern against
	`HKLM\\key\\value`; both ignore case and `*` stands for any text, slashes included."""

	def __init__(self, entries: list[AllowEntry]):
		self.entries = entries
		self.used: dict[str, int] = {}

	def _match(self, applies: str, text: str) -> AllowEntry | None:
		lowered = text.lower().replace("\\", "/") if applies == "path" else text.lower()
		for entry in self.entries:
			if entry.applies != applies:
				continue
			if fnmatch.fnmatchcase(lowered, entry.pattern.lower()):
				self.used[entry.pattern] = self.used.get(entry.pattern, 0) + 1
				return entry
		return None

	def path(self, path: str) -> bool:
		return self._match("path", path) is not None

	def registry(self, text: str) -> bool:
		return self._match("registry", text) is not None


def parse_allow(text: str, source: str) -> list[AllowEntry]:
	"""The entries of an allow-list file. An entry must name what it applies to, a pattern that is not a bare wildcard and does not
	climb out (no `..`, no leading slash for a path) and a reason; anything else is refused, so a typo cannot silently allow all."""
	try:
		data = json.loads(text)
	except ValueError as error:
		raise CompareError(f"{source}: not JSON: {error}") from error
	if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
		raise CompareError(f"{source}: expected an object with an `entries` list")
	entries = []
	for index, raw in enumerate(data["entries"]):
		where = f"{source}: entry {index}"
		if not isinstance(raw, dict) or set(raw) - {"applies", "pattern", "reason"}:
			raise CompareError(f"{where}: expected only `applies`, `pattern` and `reason`")
		applies, pattern, reason = raw.get("applies", "path"), raw.get("pattern"), raw.get("reason")
		if applies not in ("path", "registry"):
			raise CompareError(f'{where}: `applies` must be "path" or "registry"')
		if not isinstance(pattern, str) or not pattern.strip("*?/\\ "):
			raise CompareError(f"{where}: the pattern must be text with more than wildcards")
		if not isinstance(reason, str) or not reason.strip():
			raise CompareError(f"{where}: every pattern needs a reason")
		if applies == "path" and (pattern.startswith("/") or "\\" in pattern or ".." in pattern.split("/")):
			raise CompareError(f"{where}: a path pattern is relative to the partition, with forward slashes and no `..`")
		entries.append(AllowEntry(applies, pattern, reason.strip()))
	return entries


def load_allow(extra: Path | None = None) -> Allow:
	"""The shipped allow-list, and the entries of `extra` after it."""
	entries = parse_allow(ALLOW_FILE.read_text(), str(ALLOW_FILE))
	if extra is not None:
		try:
			entries += parse_allow(Path(extra).read_text(), str(extra))
		except OSError as error:
			raise CompareError(f"cannot read the allow-list {extra}: {error}") from error
	return Allow(entries)


@dataclass(frozen=True)
class PayloadFile:
	path: str
	sha256: str
	size: int | None = None


@dataclass
class Payload:
	files: list[PayloadFile] = field(default_factory=list)
	removals: list[str] = field(default_factory=list)
	registry: list[Expected] = field(default_factory=list)
	info: dict[str, str] = field(default_factory=dict)


def normal_path(path: str) -> str:
	"""A guest path (`C:\\ReactOS\\x`, `/ReactOS/x`) as the partition path (`ReactOS/x`)."""
	text = path.replace("\\", "/")
	if len(text) > 1 and text[1] == ":":
		text = text[2:]
	return text.strip("/")


def _expected_from_manifest(raw: dict, where: str) -> Expected:
	kind_name = str(raw.get("type", "REG_SZ")).upper()
	kind = KIND_NAMES.get(kind_name)
	key, name, value = raw.get("key"), raw.get("name", ""), raw.get("data")
	if kind is None or not isinstance(key, str) or not isinstance(name, str):
		raise CompareError(f"{where}: needs a `key`, a `name` and a `type` of {', '.join(KIND_NAMES)}")
	try:
		if kind in (REG_SZ, REG_EXPAND_SZ):
			data = (str(value) + "\0").encode("utf-16-le")
		elif kind == REG_MULTI_SZ:
			data = ("\0".join(value) + "\0\0").encode("utf-16-le")
		elif kind == REG_DWORD:
			data = struct.pack("<I", int(value, 16) if isinstance(value, str) else int(value))
		else:
			data = bytes.fromhex(value)
	except (TypeError, ValueError, struct.error) as error:
		raise CompareError(f"{where}: the data does not fit the type {kind_name}") from error
	return Expected(key, name, kind, data, "manifest")


def load_payload(path: Path) -> Payload:
	"""A payload manifest: `files` (each with `path`, `sha256` and optionally `size`), `removals` (paths) and `registry` (each with
	`key`, `name`, `type` and `data`); `recipe` and `lock` digests are carried into the report."""
	try:
		data = json.loads(Path(path).read_text())
	except (OSError, ValueError) as error:
		raise CompareError(f"cannot read the manifest {path}: {error}") from error
	if not isinstance(data, dict):
		raise CompareError(f"{path}: expected a JSON object")
	payload = Payload()
	for index, raw in enumerate(data.get("files", [])):
		guest = raw.get("path") or raw.get("guest") if isinstance(raw, dict) else None
		digest = raw.get("sha256") if isinstance(raw, dict) else None
		if not isinstance(guest, str) or not isinstance(digest, str) or len(digest) != 64:
			raise CompareError(f"{path}: file {index} needs a `path` and a 64-digit `sha256`")
		size = raw.get("size")
		payload.files.append(PayloadFile(normal_path(guest), digest.lower(), size if isinstance(size, int) else None))
	for raw in data.get("removals", []):
		if not isinstance(raw, str):
			raise CompareError(f"{path}: a removal must be a path")
		payload.removals.append(normal_path(raw))
	for index, raw in enumerate(data.get("registry", [])):
		if not isinstance(raw, dict):
			raise CompareError(f"{path}: registry entry {index} must be an object")
		payload.registry.append(_expected_from_manifest(raw, f"{path}: registry entry {index}"))
	for name in ("recipe", "lock"):
		if isinstance(data.get(name), str):
			payload.info[name] = data[name]
	return payload


def load_reg_files(paths: list[Path]) -> list[Expected]:
	"""The values the `.reg` files write, later files winning, as `regcheck` reads them."""
	values: list[Expected] = []
	for path in paths:
		try:
			values += parse_reg(
				Path(path).read_text(encoding="utf-16" if Path(path).read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"),
				Path(path).name,
			)
		except (OSError, ValueError) as error:
			raise CompareError(f"cannot read the registry file {path}: {error}") from error
	return merge(values)


def image_in_use(image: Path, proc: Path = Path("/proc")) -> str | None:
	"""Why an image is being written, or None: an `rl` run holds its lock, or a QEMU process names it on its command line. Reads
	only; nothing is signalled."""
	resolved = image.resolve()
	lock = resolved.with_name(f".{resolved.name}.rl-lock")
	try:
		pid = int(lock.read_text().strip())
		os.kill(pid, 0)
		return f"an rl run (pid {pid}) is writing it"
	except (OSError, ValueError):
		pass
	needle = str(resolved).encode()
	try:
		entries = list(proc.iterdir())
	except OSError:
		return None
	for entry in entries:
		if not entry.name.isdigit() or int(entry.name) == os.getpid():
			continue
		try:
			arguments = (entry / "cmdline").read_bytes().split(b"\0")
		except OSError:
			continue
		program = os.path.basename(arguments[0]).lower() if arguments else b""
		if (b"qemu" in program or b"vmbox" in program) and any(needle in argument for argument in arguments[1:]):
			return f"a virtual machine (pid {entry.name}) has it open"
	return None


def check_image_usable(image: Path, work: Path, proc: Path = Path("/proc")) -> None:
	"""Refuse an image that is missing, running, or not one rl made (in `WORK/images` or with a `NAME.rl-owned` sidecar)."""
	if not image.is_file():
		raise CompareError(f"no such image: {image}")
	if (why := image_in_use(image, proc)) is not None:
		raise CompareError(f"refusing {image}: {why}")
	if not is_owned_file(image, work):
		raise CompareError(
			f"refusing {image}: rl did not make it (it is not in {work / 'images'} and has no `{image.name}.rl-owned` beside it)"
		)


def _file_digest(fat: FatImage, path: str) -> tuple[str, int] | None:
	try:
		data = fat.read(path)
	except MtoolsError:
		return None
	return hashlib.sha256(data).hexdigest(), len(data)


def _under(paths: set[str], removed: str) -> list[str]:
	"""The paths that are the removed path or lie below it."""
	prefix = removed.lower() + "/"
	return sorted(path for path in paths if path.lower() == removed.lower() or path.lower().startswith(prefix))


def _label(key: str) -> str:
	root, _, rest = key.partition("\\")
	return f"{ROOTS.get(root.upper(), root)}\\{rest}"


def _read_tree(hives: Hives, path: str, inner: str) -> dict[tuple[str, str], tuple[int, bytes]] | str | None:
	"""Every value below a key as {(key path, value name): (type, data)} with names lowered; None when the key is absent; a string
	when the hive cannot be read."""
	hive, why = hives.get(path)
	if hive is None:
		return None if why == "the hive is not on the disk" else why
	try:
		root = hive.open_key(inner)
		if root is None:
			return None
		return {(sub.lower(), value.name.lower()): (value.kind, value.data) for sub, key in root.walk() for value in key.values()}
	except HiveError as error:
		return f"the hive is damaged: {error}"


def _describe(kind_and_data: tuple[int, bytes]) -> str:
	return RegistryValue("", *kind_and_data).describe()


def compare_images(
	image_a: Path,
	image_b: Path,
	payload: Payload | None = None,
	regs: list[Expected] | None = None,
	allow: Allow | None = None,
) -> Report:
	"""Compare two images read only. `a` is the reference (the `rl image` disk), `b` the one that should match it."""
	allow = allow or load_allow()
	fat_a, fat_b = FatImage(image_a), FatImage(image_b)
	report = Report(Path(image_a).name, Path(image_b).name)
	problems = report.mismatches

	# The paths: every file and folder that is on one disk and not the other, but the allowed ones.
	try:
		paths_a, paths_b = set(fat_a.list_files()), set(fat_b.list_files())
	except MtoolsError as error:
		raise CompareError(f"cannot list an image: {error}") from error
	by_lower_a = {path.lower(): path for path in paths_a}
	by_lower_b = {path.lower(): path for path in paths_b}
	compared = 0
	for lowered in sorted(set(by_lower_a) | set(by_lower_b)):
		shown = by_lower_a.get(lowered) or by_lower_b[lowered]
		if allow.path(shown):
			continue
		compared += 1
		if lowered not in by_lower_b:
			problems.append(Mismatch("paths", shown, "present in both", "only in a"))
		elif lowered not in by_lower_a:
			problems.append(Mismatch("paths", shown, "present in both", "only in b"))
	report.counts["paths in a"], report.counts["paths in b"], report.counts["paths compared"] = len(paths_a), len(paths_b), compared

	payload = payload or Payload()
	report.manifest = dict(payload.info)

	# The payload files: the manifest's SHA-256 (and size) on each disk.
	for item in payload.files:
		for name, fat in (("a", fat_a), ("b", fat_b)):
			found = _file_digest(fat, item.path)
			if found is None:
				problems.append(Mismatch("files", item.path, item.sha256, "missing", name))
			elif found[0] != item.sha256:
				problems.append(Mismatch("files", item.path, item.sha256, found[0], name))
			elif item.size is not None and found[1] != item.size:
				problems.append(Mismatch("files", item.path, f"{item.size} bytes", f"{found[1]} bytes", name))
	report.counts["payload files"] = len(payload.files)

	# The trimmed paths: absent from both.
	for removed in payload.removals:
		for name, listing in (("a", paths_a), ("b", paths_b)):
			if left := _under(listing, removed):
				problems.append(Mismatch("removals", removed, "absent", f"present ({left[0]}{', ...' if len(left) > 1 else ''})", name))
	report.counts["removals"] = len(payload.removals)

	# The registry values the settings files write, read back from each disk.
	wanted = merge([*payload.registry, *(regs or [])])
	checked = [item for item in wanted if not allow.registry(f"{_label(item.key)}\\{item.name}")]
	for name, fat in (("a", fat_a), ("b", fat_b)):
		for found in check_values(fat, checked):
			problems.append(Mismatch("registry", found.where, found.expected, found.found, name))
	report.counts["registry values"] = len(checked)

	# Winlogon, the theme and the sound scheme: read from both disks and compared with each other.
	hives_a, hives_b = Hives(fat_a), Hives(fat_b)
	for value_name in WINLOGON_VALUES:
		where = f"HKLM\\SOFTWARE\\{WINLOGON}\\{value_name}"
		if allow.registry(where):
			continue
		found = []
		for hives in (hives_a, hives_b):
			hive, why = hives.get(SOFTWARE_HIVE)
			try:
				key = hive.open_key(WINLOGON) if hive is not None else None
				value = key.value(value_name) if key is not None else None
			except HiveError as error:
				found.append(f"the hive is damaged: {error}")
				continue
			found.append(why if hive is None else "no such value" if value is None else value.describe())
		if found[0] != found[1] or found[0] in ("no such value", "the hive is not on the disk"):
			problems.append(Mismatch("winlogon", where, found[0], found[1]))
	report.counts["winlogon values"] = len(WINLOGON_VALUES)

	subtree_values = 0
	for area, label, hive_path, inner in SUBTREES:
		tree_a, tree_b = _read_tree(hives_a, hive_path, inner), _read_tree(hives_b, hive_path, inner)
		if isinstance(tree_a, str) or isinstance(tree_b, str):
			problems.append(
				Mismatch(area, label, tree_a if isinstance(tree_a, str) else "readable", tree_b if isinstance(tree_b, str) else "readable")
			)
			continue
		tree_a, tree_b = tree_a or {}, tree_b or {}
		for sub, name in sorted(set(tree_a) | set(tree_b)):
			where = f"{label}\\{sub}\\{name or '(default)'}".replace("\\\\", "\\")
			if allow.registry(where):
				continue
			subtree_values += 1
			if (sub, name) not in tree_b:
				problems.append(Mismatch(area, where, _describe(tree_a[sub, name]), "no such value", "b"))
			elif (sub, name) not in tree_a:
				problems.append(Mismatch(area, where, "no such value", _describe(tree_b[sub, name]), "a"))
			elif tree_a[sub, name] != tree_b[sub, name]:
				problems.append(Mismatch(area, where, _describe(tree_a[sub, name]), _describe(tree_b[sub, name])))
	report.counts["theme and sound values"] = subtree_values

	# The boot menu.
	boot = []
	for fat in (fat_a, fat_b):
		try:
			boot.append(fat.read("freeldr.ini").replace(b"\r\n", b"\n"))
		except MtoolsError:
			boot.append(None)
	if boot[0] != boot[1] or boot[0] is None:
		problems.append(Mismatch("freeldr", "freeldr.ini", _boot_summary(boot[0]), _boot_summary(boot[1])))
	report.counts["freeldr.ini"] = 1

	report.allowed = dict(allow.used)
	return report


def _boot_summary(data: bytes | None) -> str:
	if data is None:
		return "missing"
	return f"sha256 {hashlib.sha256(data).hexdigest()[:16]} ({len(data.splitlines())} lines)"


def write_report(report: Report, out: Path, inputs: list[Path], work: Path, overwrite: bool = False) -> Path:
	"""Write the JSON report to a path checked against the images and the protected paths, staged and renamed into place."""
	target = validate_output(out, inputs, work, "file", overwrite=overwrite)
	with StagedOutput(target, "file") as staged:
		assert staged.path is not None
		staged.path.write_text(report.json_text())
		staged.promote()
	return target


def cmd_compare(args) -> int:
	"""`rl compare`: 0 when the images match, 1 on any mismatch, 2 when the comparison cannot be made."""
	import sys

	from .paths import resolve_work
	from .safepaths import UnsafePathError

	work = resolve_work(args.work)
	image_a, image_b = Path(args.image_a), Path(args.image_b)
	try:
		for image in (image_a, image_b):
			check_image_usable(image, work)
		payload = load_payload(Path(args.manifest)) if args.manifest else None
		regs = load_reg_files([Path(name) for name in args.reg or []])
		report = compare_images(image_a, image_b, payload, regs, load_allow(Path(args.allow) if args.allow else None))
		if args.report:
			written = write_report(report, Path(args.report), [image_a, image_b], work, overwrite=args.overwrite)
			print(f"rl: wrote the report to {written}", file=sys.stderr)
	except (CompareError, UnsafePathError) as error:
		print(f"rl: {error}", file=sys.stderr)
		return 2
	print(report.render(), end="")
	return 0 if report.ok else 1


def add_compare_parser(commands, add_work) -> None:
	sub = commands.add_parser(
		"compare", help="check that two images are the same Afterglow system (the `rl image` disk and an installed one)"
	)
	sub.add_argument("image_a", metavar="IMG_A", help="the reference image, for example from `rl image` (read only)")
	sub.add_argument(
		"image_b", metavar="IMG_B", help="the image that should match it, for example installed from the install CD (read only)"
	)
	sub.add_argument("--manifest", metavar="PAYLOAD.json", help="the payload manifest: files with SHA-256, removals and registry values")
	sub.add_argument("--reg", metavar="FILE", action="append", help="a .reg file whose values must be in both images (repeatable)")
	sub.add_argument(
		"--allow", metavar="ALLOWFILE", help="more patterns that may differ, after the shipped list (reactos_liminal/compare_allow.json)"
	)
	sub.add_argument("--report", metavar="FILE", help="write the machine-readable JSON report here")
	sub.add_argument("--overwrite", action="store_true", help="replace an existing --report file that rl did not make")
	add_work(sub)
	sub.set_defaults(func=cmd_compare)
