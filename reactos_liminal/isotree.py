# The edits that turn the official install disc's file tree into Afterglow's discs: the menu text, the notices, an optional second
# cabinet, and (for the install CD only) the unattended answers.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Every text edit is guarded like a patcher: the stock file must be the exact one ReactOS 0.4.16 ships (an SHA-256 allow-list), and each
# line to change must occur exactly once. The published disc and the install CD share the menu text; they differ only in the three files
# the answers need (`i386/unattend.inf`, the default entry in `freeldr.ini` and the debugger flag in `i386/txtsetup.sif`). The answers
# partition and format disk 0, so they are never on the published disc, and `check_no_answers` refuses a tree that carries them.
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from .cabinet_payload import PayloadFile, validate
from .isobuild import IsoBuildError, Writer, check_tree_names, detect_writer, extract_tree
from .log import log
from .recipe import Recipe

UNATTEND_SECTION = "i386/unattend.inf#[Unattend]"
STOCK_SUMS = {
	"freeldr.ini": "e0d9aa807deca649dd8d84923195905cb2d40e95751eb57dd5d059bbcfba46a8",
	"i386/reactos.inf": "73daff756707e761958287645f602134aaca3b5611636ca52176d05c88aceb32",
	"i386/txtsetup.sif": "277d54ba502326e0fd8e799ae8bb2065364801211d9f61aaf68002fb9a13635c",
	"i386/unattend.inf": "e02b404161363deff28acdea94377bb9d71cc73ad6b91eff7e2bde3d2868cbaf",
	# Not a file: the stock `[Unattend]` section of `unattend.inf` (its header down to the line before `[Shell]`), which is all
	# `check_no_answers` holds fixed so that the Shell section can carry edits.
	UNATTEND_SECTION: "9f356c22a7d4eb597f28bf11f7949e067fd03add5d6b9422c8a6c7fc21285d7d",
}
FREELDR = "freeldr.ini"
TXTSETUP = "i386/txtsetup.sif"
UNATTEND = "i386/unattend.inf"
REACTOS_INF = "i386/reactos.inf"
# The second cabinet's pinned writer: `gcab VERSION`. The lock records it and `rl doctor` reports a different one.
CABINET_WRITER_PIN = "gcab 1.6"
AGREG_INF = "agreg.inf"
CABINET_LINE = "Cabinet = afterglow.cab"
HIVE_LINE = "AddReg = agreg.inf,AddReg"
RUN_ONCE_VALUE = "AfterglowSetup"

# The menu's look, shared by both discs. FreeLoader reads the `[Display]` section for colours (16 named text colours only; it never
# programs the palette in text mode), so the selection bar is the installed menu's gold on black (`patch_boot.py`: Brown is the dark
# yellow that shows as gold). The stock section holds only `TitleText` and `MinimalUI`, so these keys go at the end of the section.
DISPLAY_EDITS = (
	b"SelectedColor=Brown",
	b"SelectedTextColor=Black",
	b"TimeText=Starting the selected entry in %d s",
)
LIVE_SECTION = b"[LiveImg]"
LIVE_FALLBACK_SECTION = b"[LiveImg_Stock]"
LIVE_FALLBACK_ENTRY = b'LiveImg_Stock="ReactOS (Afterglow) Live Environment - stock boot logo"'
LIVE_KERNEL = "agntoskr.exe"
LIVE_KERNEL_PATH = "reactos/system32/" + LIVE_KERNEL

# Menu text. The installed disk's own entry ("ReactOS (Afterglow)") is the boot patcher's job; these are the disc's.
MENU_EDITS = (
	(b"TitleText=", b"TitleText=ReactOS (Afterglow) Boot Media"),
	(b'Setup="ReactOS Setup (Text Mode)"', b'Setup="ReactOS (Afterglow) Setup (Text Mode)"'),
	(b'LiveImg="ReactOS Live Environment (Graphics Mode)"', b'LiveImg="ReactOS (Afterglow) Live Environment (Graphics Mode)"'),
	(b'LiveImg_RamDisk="ReactOS Live Environment - RamDisk"', b'LiveImg_RamDisk="ReactOS (Afterglow) Live Environment - RamDisk"'),
)
DEBUG_FLAGS = b'SetupDebugOptions = "/DEBUG /KDSERIAL /DEBUGPORT=COM1 /FIRSTCHANCE"'
NO_DEBUG = b'SetupDebugOptions = "/NODEBUG"'
CABINET_NAME = "afterglow.cab"
CABINET_LIST = "afterglow.inf"


def source_epoch(recipe: Recipe) -> int:
	"""The time every file and descriptor on the disc carries: `$SOURCE_DATE_EPOCH`, else the recipe's `iso.epoch`."""
	return int(os.environ.get("SOURCE_DATE_EPOCH") or recipe.section("iso")["epoch"])


def pinned_writer(recipe: Recipe) -> Writer:
	"""The ISO writer to use, which is the recipe's pin when it is installed. Another writer works but gives different bytes, so it is
	reported."""
	pin = recipe.section("iso")["writer"]
	writer = detect_writer(pin)
	if writer.identity != pin:
		log("iso", f"warning: the recipe pins {pin} but {writer.identity} is installed; the disc will boot the same but its bytes differ")
	return writer


def sha256_of(path: Path) -> str:
	return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_line(text: bytes, start: bytes, new: bytes) -> bytes:
	"""Replace the one line that begins with `start` by `new`, keeping the line's ending."""
	lines = text.splitlines(keepends=True)
	hits = [index for index, line in enumerate(lines) if line.startswith(start)]
	if len(hits) != 1:
		raise IsoBuildError(f"expected one line starting {start.decode()!r}, found {len(hits)}")
	line = lines[hits[0]]
	ending = line[len(line.rstrip(b"\r\n")) :]
	lines[hits[0]] = new + ending
	return b"".join(lines)


def insert_after(text: bytes, line_start: bytes, new: bytes) -> bytes:
	"""Add the line `new` after the one line that begins with `line_start`, with the same line ending."""
	lines = text.splitlines(keepends=True)
	hits = [index for index, line in enumerate(lines) if line.startswith(line_start)]
	if len(hits) != 1:
		raise IsoBuildError(f"expected one line starting {line_start.decode()!r}, found {len(hits)}")
	line = lines[hits[0]]
	ending = line[len(line.rstrip(b"\r\n")) :]
	lines.insert(hits[0] + 1, new + ending)
	return b"".join(lines)


def stock_tree(iso: Path, tree: Path) -> None:
	"""Extract the official disc and refuse it unless the three files that get edited are the exact ones ReactOS 0.4.16 ships."""
	extract_tree(iso, tree)
	for name, expected in STOCK_SUMS.items():
		if name == UNATTEND_SECTION:
			continue
		path = tree / name
		if not path.is_file() or sha256_of(path) != expected:
			shutil.rmtree(tree, ignore_errors=True)
			raise IsoBuildError(f"{name} on the disc is not the file ReactOS 0.4.16 ships; the edits would not be safe")


def apply_menu(tree: Path) -> None:
	"""The Afterglow names and colours in the boot menu. The default entry stays the live environment. `freeldr.ini` must be the stock
	file, which is checked before the first edit."""
	path = tree / FREELDR
	text = _require_stock(tree, FREELDR, True)
	for start, new in MENU_EDITS:
		text = replace_line(text, start, new)
	path.write_bytes(add_display_keys(text))


def add_display_keys(text: bytes) -> bytes:
	"""`DISPLAY_EDITS` at the end of the one `[Display]` section. A key the section already holds is refused, so each line occurs
	once."""
	lines = text.splitlines(keepends=True)
	start, end = section_bounds(lines, b"[Display]")
	held = {line.split(b"=", 1)[0].strip().lower() for line in lines[start:end] if b"=" in line}
	for new in DISPLAY_EDITS:
		if new.split(b"=", 1)[0].lower() in held:
			raise IsoBuildError(f"[Display] already holds {new.split(b'=', 1)[0].decode()}")
		text = insert_at_section_end(text, b"[Display]", new)
	return text


def apply_live_kernel(tree: Path, kernel: bytes) -> None:
	"""The live boot's Afterglow logo: `kernel` (`afterglow.boot`'s `agntoskr.exe`) written as a new file in `reactos/system32`, and
	`Kernel=agntoskr.exe` in `[LiveImg]`. The stock live entry stays as `LiveImg_Stock`, a copy of `[LiveImg]` without the line, so a
	disc whose logo kernel is missing or will not start still boots. Run it after `apply_menu`. The file is created, never opened over
	an existing one: on the official disc some files (`ntoskrnl.exe`, `blue.sys`) are hard links, and a write would change both names."""
	path = tree / LIVE_KERNEL_PATH
	if not path.parent.is_dir():
		raise IsoBuildError(f"{LIVE_KERNEL_PATH} cannot be added: the tree has no {path.parent.relative_to(tree).as_posix()} folder")
	if not kernel.startswith(b"MZ"):
		raise IsoBuildError(f"{LIVE_KERNEL} is not an executable")
	if os.path.lexists(path):
		raise IsoBuildError(f"{LIVE_KERNEL_PATH} is already in the tree")
	freeldr = tree / FREELDR
	text = freeldr.read_bytes()
	lines = text.splitlines(keepends=True)
	start, end = section_bounds(lines, LIVE_SECTION)
	if any(line.lstrip().lower().startswith(b"kernel=") for line in lines[start:end]):
		raise IsoBuildError("[LiveImg] already names a kernel")
	if any(line.strip().lower() == LIVE_FALLBACK_SECTION.lower() for line in lines) or text.count(b"LiveImg_Stock=") != 0:
		raise IsoBuildError("freeldr.ini already has a LiveImg_Stock entry")
	text = insert_after(text, b"LiveImg_RamDisk=", LIVE_FALLBACK_ENTRY)
	lines = text.splitlines(keepends=True)
	start, end = section_bounds(lines, LIVE_SECTION)
	ending = b"\r\n" if b"\r\n" in text else b"\n"
	section = lines[start:end]
	last = max(index for index, line in enumerate(section) if line.strip())
	body = [line.rstrip(b"\r\n") for line in section[: last + 1]]
	rows = body + [b"Kernel=" + LIVE_KERNEL.encode(), b""] + [LIVE_FALLBACK_SECTION] + body[1:] + [b""]
	lines[start:end] = [row + ending for row in rows]
	with open(path, "xb") as handle:
		handle.write(kernel)
	freeldr.write_bytes(b"".join(lines))


def apply_install(tree: Path, answers: bytes) -> None:
	"""Turn the tree into the install CD: the answers over `i386/unattend.inf`, Setup the default entry, and Setup started without the
	kernel debugger (its serial port hangs a run when nothing is attached to it)."""
	path = tree / FREELDR
	path.write_bytes(replace_line(path.read_bytes(), b"DefaultOS=", b"DefaultOS=Setup"))
	path = tree / TXTSETUP
	path.write_bytes(replace_line(path.read_bytes(), DEBUG_FLAGS, NO_DEBUG))
	(tree / UNATTEND).write_bytes(answers.replace(b"\r\n", b"\n"))


def section_bounds(lines: list[bytes], header: bytes) -> tuple[int, int]:
	"""The line range `[start, end)` of the one section called `header` (`[Shell]`, matched without case), header included, up to the
	next line that starts a section."""
	starts = [index for index, line in enumerate(lines) if line.strip().lower() == header.lower()]
	if len(starts) != 1:
		raise IsoBuildError(f"expected one section {header.decode()}, found {len(starts)}")
	end = next((index for index in range(starts[0] + 1, len(lines)) if lines[index].lstrip().startswith(b"[")), len(lines))
	return starts[0], end


def section_bytes(text: bytes, header: bytes) -> bytes:
	lines = text.splitlines(keepends=True)
	start, end = section_bounds(lines, header)
	return b"".join(lines[start:end])


def _require_stock(tree: Path, name: str, verify: bool) -> bytes:
	data = (tree / name).read_bytes()
	if verify and hashlib.sha256(data).hexdigest() != STOCK_SUMS[name]:
		raise IsoBuildError(f"{name} is not the file ReactOS 0.4.16 ships; the edit would not be safe")
	return data


def check_stock_files(tree: Path, names: tuple[str, ...]) -> None:
	"""Refuse a tree where any of `names` is not the stock file, before any edit starts."""
	for name in names:
		_require_stock(tree, name, True)


def insert_at_section_end(text: bytes, header: bytes, new: bytes) -> bytes:
	"""Add the line `new` at the end of the one section `header`, after its last non-blank line, which must not already hold it."""
	lines = text.splitlines(keepends=True)
	start, end = section_bounds(lines, header)
	if any(line.strip() == new.strip() for line in lines[start:end]):
		raise IsoBuildError(f"{header.decode()} already holds {new.decode()!r}")
	last = max(index for index in range(start, end) if lines[index].strip())
	ending = lines[last][len(lines[last].rstrip(b"\r\n")) :] or b"\r\n"
	if not lines[last].endswith((b"\r\n", b"\n")):
		lines[last] += ending
	lines.insert(last + 1, new + ending)
	return b"".join(lines)


def add_cabinet_line(tree: Path, verify: bool = True) -> None:
	"""The `Cabinet = afterglow.cab` line after `reactos.cab` in `txtsetup.sif`'s `[Cabinets]`."""
	path = tree / TXTSETUP
	text = _require_stock(tree, TXTSETUP, verify)
	if text.count(CABINET_LINE.encode()) != 0:
		raise IsoBuildError(f"txtsetup.sif already names {CABINET_NAME}")
	path.write_bytes(insert_after(text, b"Cabinet = reactos.cab", CABINET_LINE.encode()))


def add_hive_inf(tree: Path, verify: bool = True) -> None:
	"""Text-mode Setup imports every line of `[HiveInfs.Install]` from `i386/`, its HKCU lines going to .DEFAULT; this adds the line for
	`agreg.inf`. The section is found by name because `AddReg = registry.inf,AddReg` is also in `[HiveInfs.Upgrade]`."""
	path = tree / TXTSETUP
	path.write_bytes(insert_at_section_end(_require_stock(tree, TXTSETUP, verify), b"[HiveInfs.Install]", HIVE_LINE.encode()))


def agreg_inf(run_once_command: str) -> bytes:
	"""`i386/agreg.inf`: for now one HKLM `RunOnce` entry that runs `run_once_command` at the first logon. A double quote in the command
	is doubled, as `.inf` strings need."""
	if not run_once_command or any(ord(char) < 32 for char in run_once_command):
		raise IsoBuildError("the RunOnce command is empty or holds a control character")
	quoted = run_once_command.replace('"', '""')
	lines = [
		"[Version]",
		'Signature = "$Windows NT$"',
		"",
		"[AddReg]",
		f'HKLM,"Software\\Microsoft\\Windows\\CurrentVersion\\RunOnce","{RUN_ONCE_VALUE}",0x00000000,"{quoted}"',
	]
	return ("\r\n".join(lines) + "\r\n").encode()


def remove_source_files(tree: Path, names: list[str], section: str = "SourceFiles", verify: bool = True) -> None:
	"""Take each named file out of `i386/reactos.inf`'s `section` (`[SourceFiles]` in 0.4.16), so Setup no longer copies it. A name
	(`calc.exe`) must be listed exactly once, without case; a file the list holds under several directories is named with its directory
	id (`readme.txt=1`)."""
	data = _require_stock(tree, REACTOS_INF, verify)
	lines = data.splitlines(keepends=True)
	start, end = section_bounds(lines, f"[{section}]".encode())
	drop: set[int] = set()
	for name in names:
		wanted = name.replace(" ", "").casefold()
		hits = []
		for index in range(start + 1, end):
			entry = lines[index].decode("latin-1").strip().replace('"', "")
			if "=" not in entry or entry.startswith(";"):
				continue
			if (entry.replace(" ", "") if "=" in name else entry.split("=", 1)[0].strip()).casefold() == wanted:
				hits.append(index)
		if len(hits) != 1:
			raise IsoBuildError(f"expected one {name!r} in [{section}] of reactos.inf, found {len(hits)}")
		drop.add(hits[0])
	(tree / REACTOS_INF).write_bytes(b"".join(line for index, line in enumerate(lines) if index not in drop))


def edit_shell(tree: Path, edits: list[tuple[bytes, bytes]], verify: bool = True) -> None:
	"""Replace lines of `unattend.inf`'s `[Shell]` section. Each `(start, new)` pair replaces the one line of that section that begins
	with `start`. Only that section changes: `[Unattend]` stays stock (`check_no_answers`)."""
	data = _require_stock(tree, UNATTEND, verify)
	lines = data.splitlines(keepends=True)
	start, end = section_bounds(lines, b"[Shell]")
	section = b"".join(lines[start:end])
	for begin, new in edits:
		section = replace_line(section, begin, new)
	(tree / UNATTEND).write_bytes(b"".join(lines[:start]) + section + b"".join(lines[end:]))


def apply_second_cabinet(tree: Path, payload: list[PayloadFile], epoch: int, scratch: Path, run_once_command: str | None = None) -> None:
	"""The second cabinet and the edits that go with it. `txtsetup.sif` is checked once before the first edit, so run this before
	`apply_install`, which edits that file too. `agreg.inf` is written only when there is a RunOnce command."""
	check_stock_files(tree, (TXTSETUP,))
	add_cabinet(tree, payload, epoch, scratch, verify=False)
	if run_once_command is not None:
		(tree / "i386" / AGREG_INF).write_bytes(agreg_inf(run_once_command))
		add_hive_inf(tree, verify=False)


def check_no_answers(tree: Path) -> None:
	"""Refuse a tree that would put the unattended answers on a disc people receive. `unattend.inf`'s `[Unattend]` section must be the
	stock one byte for byte (the rest of the file may carry Shell edits), `UnattendSetupEnabled` must be `no`, there must be no
	`[GuiRunOnce]` section, and Setup must not be the default entry."""
	text = (tree / UNATTEND).read_bytes()
	try:
		unattend = section_bytes(text, b"[Unattend]")
	except IsoBuildError:
		unattend = b""
	if hashlib.sha256(unattend).hexdigest() != STOCK_SUMS[UNATTEND_SECTION]:
		raise IsoBuildError("i386/unattend.inf is not the stock file: the unattended answers format disk 0 and are not published")
	enabled = [
		line.split(b"=", 1)[1].strip().lower() for line in unattend.splitlines() if line.strip().lower().startswith(b"unattendsetupenabled")
	]
	if enabled != [b"no"]:
		raise IsoBuildError("i386/unattend.inf does not set UnattendSetupEnabled = no: that is the install CD, not the published disc")
	if any(line.strip().lower() == b"[guirunonce]" for line in text.splitlines()):
		raise IsoBuildError("i386/unattend.inf has a [GuiRunOnce] section: that is the install CD, not the published disc")
	live = tree / "reactos" / "unattend.inf"
	if live.is_file():  # the live system's own answers file: its `[Unattend]` section stays stock so Setup is never started unattended
		from . import isolive

		live_text = live.read_bytes()
		try:
			live_unattend = section_bytes(live_text, b"[Unattend]")
		except IsoBuildError:
			live_unattend = b""
		if hashlib.sha256(live_unattend).hexdigest() != isolive.LIVE_UNATTEND_SECTION_SHA256:
			raise IsoBuildError("reactos/unattend.inf has an [Unattend] section that is not the stock one: it would start Setup unattended")
		if any(line.strip().lower() == b"[guirunonce]" for line in live_text.splitlines()):
			raise IsoBuildError("reactos/unattend.inf has a [GuiRunOnce] section: it would run commands at the first logon")
	if any(line.strip() == b"DefaultOS=Setup" for line in (tree / FREELDR).read_bytes().splitlines()):
		raise IsoBuildError("freeldr.ini makes Setup the default entry: that is the install CD, not the published disc")
	check_tree_names(tree)


def cabinet_writer_identity() -> str:
	"""The installed `gcab` as `gcab VERSION`, or `none`."""
	path = shutil.which("gcab")
	if path is None:
		return "none"
	done = subprocess.run([path, "--version"], capture_output=True, text=True, check=False)
	words = (done.stdout or done.stderr).split()
	return f"gcab {words[-1].lstrip('v')}" if words else "none"


def quote_inf_name(name: str) -> str:
	return f'"{name}"' if any(char in name for char in " ,;=[]") else name


def build_cabinet(files: list[PayloadFile], epoch: int, scratch: Path) -> tuple[bytes, bytes]:
	"""A second cabinet and the `.inf` beside it. The `.inf` lists each file under every directory id it is wanted in; directory ids are
	numbered from 1 in sorted order. Setup reads each `[Cabinets]` line in order and the later cabinet's copy of a file wins, so the
	stock `reactos.cab` stays byte for byte as shipped. `gcab -z` writes MSZIP blocks that each inflate on their own, which is what
	Setup's decoder needs; file times are fixed and the time zone is UTC, so the cabinet is reproducible."""
	entries = validate(files)
	if shutil.which("gcab") is None:
		raise IsoBuildError("gcab is not installed; it writes the second cabinet")
	folder = scratch / "cabinet"
	if folder.exists():
		shutil.rmtree(folder)
	folder.mkdir(parents=True)
	names: dict[str, str] = {}
	for entry in entries:
		if entry.name.casefold() not in names:
			names[entry.name.casefold()] = entry.name
			(folder / entry.name).write_bytes(entry.data)
			os.utime(folder / entry.name, (epoch, epoch))
	cabinet = scratch / CABINET_NAME
	cabinet.unlink(missing_ok=True)
	environment = {**os.environ, "TZ": "UTC"}
	command = ["gcab", "-c", "-z", str(cabinet), "--", *sorted(names.values(), key=str.casefold)]
	done = subprocess.run(command, cwd=folder, capture_output=True, text=True, check=False, env=environment)
	if done.returncode != 0:
		raise IsoBuildError(f"gcab failed: {(done.stderr or done.stdout).strip()[-300:]}")
	folders = sorted({entry.directory for entry in entries})
	ids = {directory: index for index, directory in enumerate(folders, start=1)}
	listing = ["[Version]", 'Signature = "$Windows NT$"', "", "[Directories]"]
	listing += [
		f'{ids[directory]} = "{directory}"' if directory.startswith("\\") or " " in directory else f"{ids[directory]} = {directory}"
		for directory in folders
	]
	listing += ["", "[SourceFiles]"]
	listing += [
		f"{quote_inf_name(entry.name)}={ids[entry.directory]}"
		for entry in sorted(entries, key=lambda e: (e.name.casefold(), ids[e.directory]))
	]
	return cabinet.read_bytes(), ("\r\n".join(listing) + "\r\n").encode()


def add_cabinet(tree: Path, files: list[PayloadFile], epoch: int, scratch: Path, verify: bool = True) -> None:
	"""Add `files` to the disc as a second cabinet that Setup copies after `reactos.cab`."""
	cabinet, listing = build_cabinet(files, epoch, scratch)
	add_cabinet_line(tree, verify)
	(tree / "i386" / CABINET_NAME).write_bytes(cabinet)
	(tree / "i386" / CABINET_LIST).write_bytes(listing)


def changed_files(first: Path, second: Path) -> list[str]:
	"""The paths whose bytes differ between two trees, or that only one holds, sorted."""
	names = {path.relative_to(first).as_posix() for path in first.rglob("*") if path.is_file()}
	names |= {path.relative_to(second).as_posix() for path in second.rglob("*") if path.is_file()}
	return sorted(
		name
		for name in names
		if not (first / name).is_file() or not (second / name).is_file() or (first / name).read_bytes() != (second / name).read_bytes()
	)
