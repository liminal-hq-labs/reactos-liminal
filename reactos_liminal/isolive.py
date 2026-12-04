# Dress the live environment: the files the disc's live system reads loose from `reactos/`, edited in place in the disc's file tree.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# The disc boots a live system whose files are loose on the disc (not inside `reactos.cab`), so the remaster can change them in the tree
# before the ISO is written. Every boot runs syssetup's `InstallLiveCD`, which applies the visual style named by `reactos/unattend.inf`
# `[Shell] CustomDefaultThemeFile` and processes `reactos/inf/syssetup.inf` `[RegistrationPhase2]`. This module edits those two text
# files (guarded by the stock SHA-256 and by "found once"), adds the style and the other new files, overwrites loose files with the
# image patchers' outputs (each only when the disc's copy is the patcher's stock file), swaps the wallpaper folder for the Afterglow
# scenes and writes the desktop shortcuts. It never touches `reactos.cab`, the `i386/` answers or the `[Unattend]` section of
# `reactos/unattend.inf` (`isotree.check_no_answers` refuses a tree where that section changed).
#
# Hard links: on the official disc `blue.sys` and `ntoskrnl.exe` are one file under two names. A file is therefore never written
# through its name: the new bytes go to a temporary file in the same folder, which then replaces the name, so the other name keeps the
# old inode. A second run on a tree this module already changed changes nothing: each edit is undone to the stock bytes (which are
# checked against the stock sum) and made again, and a file already holding the patcher's output is left alone.
import hashlib
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import patch_textmode
from .isobuild import IsoBuildError
from .isotree import insert_at_section_end, replace_line, section_bounds
from .lnk import make_lnk
from .log import log
from .payload import FileEntry, Manifest, sha256_bytes
from .recipe import Recipe, shortcut_place
from .regtoinf import RegOp, reg_ops, reg_to_addreg

INSTALL_DIR = "ReactOS"
LIVE_DIR = "reactos"
LIVE_UNATTEND = "reactos/unattend.inf"
SYSSETUP = "reactos/inf/syssetup.inf"
WALLPAPER_FOLDER = "reactos/Web/Wallpaper"
DESKTOP_FOLDER = "Profiles/All Users/Desktop"
PROFILE_FOLDER = "Profiles/All Users"  # where a shortcut's place (Desktop, or Start Menu/Programs/FOLDER) is taken from
# The stock files of the ReactOS 0.4.16 install disc that the text edits start from.
LIVE_STOCK_SUMS = {
	LIVE_UNATTEND: "48a2e4f9437c107bb06c022e61404b669d6d39431c6781d249b95f68a451d74a",
	SYSSETUP: "2a49c14202a3d2fe99cf763edf47d0edbb3ef857c21ba4a5a36108403064778d",
}
# The stock `[Unattend]` section of `reactos/unattend.inf` (its header down to the line before `[Shell]`), held fixed by
# `isotree.check_no_answers`.
LIVE_UNATTEND_SECTION_SHA256 = "f4a05c7a84349793ce9434632179e8ede7c68aaef7cd77a7700981baba151e8d"
THEME_KEY = b"CustomDefaultThemeFile"
STOCK_THEME_LINE = b'CustomDefaultThemeFile = "%WINDIR%\\Resources\\Themes\\Lautus\\lautus.msstyles"'
AFTERGLOW_THEME_LINE = b'CustomDefaultThemeFile = "%WINDIR%\\Resources\\Themes\\Afterglow\\afterglow.msstyles"'
PHASE2 = b"[RegistrationPhase2]"
REG_SECTION = "AfterglowLive"
REG_LINE = b"AddReg = AfterglowLive"
# The settings files that name hardware: the preinstalled AC'97 devices only suit the machine the image was built for. A recipe's
# `[iso] exclude_reg` replaces this list when it has one.
DEFAULT_EXCLUDE_REG = ("ac97-preinstall", "ac97-volume-control")
# A file the registry names as the logon or the shell must be on the disc, or the live system would not start.
BOOT_VALUES = {("winlogon", "ginadll"): ("reactos/system32",), ("winlogon", "shell"): ("reactos", "reactos/system32")}
# A patched image file that also has a second name on the disc (Setup's own copy), written the same way.
SECOND_NAMES = {
	patch_textmode.DISC_PATHS[1]: (patch_textmode.DISC_PATHS[0],),
}


@dataclass
class LiveReport:
	"""What `apply_live` did, by disc path."""

	replaced: list[str] = field(default_factory=list)
	added: list[str] = field(default_factory=list)
	unchanged: list[str] = field(default_factory=list)
	in_cabinet: list[str] = field(default_factory=list)  # patched files that are not loose on the disc (they stay in reactos.cab)
	not_live: list[str] = field(default_factory=list)  # manifest files that belong to the installed disk, not the live system
	wallpapers: list[str] = field(default_factory=list)
	wallpapers_removed: list[str] = field(default_factory=list)
	shortcuts: list[str] = field(default_factory=list)
	shortcuts_skipped: list[str] = field(default_factory=list)
	registry_values: int = 0
	registry_files: list[str] = field(default_factory=list)
	edited: list[str] = field(default_factory=list)


def _sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def disc_path(image_path: str) -> str | None:
	"""Where an image path (`ReactOS/system32/msgina.dll`) is on the disc (`reactos/system32/msgina.dll`), or None for a path that is not
	under the installation folder."""
	first, _, rest = image_path.partition("/")
	if first.casefold() != INSTALL_DIR.casefold() or not rest:
		return None
	return f"{LIVE_DIR}/{rest}"


def find_path(tree: Path, relative: str) -> Path | None:
	"""The existing path under `tree` that `relative` names without regard to case, or None."""
	here = tree
	for part in relative.split("/"):
		if not here.is_dir():
			return None
		match = next((child for child in here.iterdir() if child.name.casefold() == part.casefold()), None)
		if match is None:
			return None
		here = match
	return here


def place(tree: Path, relative: str) -> Path:
	"""Where `relative` is written: an existing spelling of each folder is kept, a missing component is made as given."""
	here = tree
	for part in relative.split("/"):
		match = next((child for child in here.iterdir() if child.name.casefold() == part.casefold()), None) if here.is_dir() else None
		here = match if match is not None else here / part
	return here


def write_replacing(path: Path, data: bytes) -> None:
	"""Write `data` as a new file that takes the place of `path`. Nothing is written through the old name, so a hard link to it keeps the
	old bytes."""
	path.parent.mkdir(parents=True, exist_ok=True)
	temporary = path.with_name(f".{path.name}.rl-new")
	temporary.unlink(missing_ok=True)
	try:
		temporary.write_bytes(data)
		os.chmod(temporary, 0o644)
		os.replace(temporary, path)
	finally:
		temporary.unlink(missing_ok=True)


# --- the two text edits ---


def _ending(text: bytes) -> bytes:
	return b"\r\n" if b"\r\n" in text else b"\n"


def edit_live_unattend(current: bytes) -> bytes:
	"""`reactos/unattend.inf` with `[Shell] CustomDefaultThemeFile` naming the Afterglow style. The input is the stock file or the result
	of this edit; anything else is refused. Only the one line of `[Shell]` changes."""
	stock = _undo_unattend(current)
	if _sha(stock) != LIVE_STOCK_SUMS[LIVE_UNATTEND]:
		raise IsoBuildError(f"{LIVE_UNATTEND} is not the file ReactOS 0.4.16 ships; the edit would not be safe")
	lines = stock.splitlines(keepends=True)
	start, end = section_bounds(lines, b"[Shell]")
	section = replace_line(b"".join(lines[start:end]), THEME_KEY, AFTERGLOW_THEME_LINE)
	return b"".join(lines[:start]) + section + b"".join(lines[end:])


def _undo_unattend(current: bytes) -> bytes:
	if AFTERGLOW_THEME_LINE not in current:
		return current
	lines = current.splitlines(keepends=True)
	start, end = section_bounds(lines, b"[Shell]")
	section = replace_line(b"".join(lines[start:end]), THEME_KEY, STOCK_THEME_LINE)
	return b"".join(lines[:start]) + section + b"".join(lines[end:])


def _undo_syssetup(current: bytes) -> bytes:
	marker = f"{_ending(current).decode()}[{REG_SECTION}]".encode() + _ending(current)
	if marker not in current:
		return current
	if current.count(marker) != 1:
		raise IsoBuildError(f"{SYSSETUP} holds [{REG_SECTION}] more than once")
	body = current[: current.index(marker)]
	lines = body.splitlines(keepends=True)
	kept = [line for line in lines if line.strip() != REG_LINE]
	if len(kept) != len(lines) - 1:
		raise IsoBuildError(f"{SYSSETUP} holds [{REG_SECTION}] without the one {REG_LINE.decode()!r} line that names it")
	return b"".join(kept)


def edit_syssetup(current: bytes, section: str) -> bytes:
	"""`reactos/inf/syssetup.inf` with `AddReg = AfterglowLive` at the end of `[RegistrationPhase2]` and the generated section `section`
	(text from `reg_to_addreg`) at the end of the file. The input is the stock file or the result of this edit; anything else is
	refused, and `[RegistrationPhase2]` must occur once."""
	stock = _undo_syssetup(current)
	if _sha(stock) != LIVE_STOCK_SUMS[SYSSETUP]:
		raise IsoBuildError(f"{SYSSETUP} is not the file ReactOS 0.4.16 ships; the edit would not be safe")
	if not stock.endswith(b"\n"):
		raise IsoBuildError(f"{SYSSETUP} does not end with a line ending")
	ending = _ending(stock)
	edited = insert_at_section_end(stock, PHASE2, REG_LINE)
	if not edited.endswith(b"\n"):
		edited += ending
	return edited + ending + section.replace("\r\n", "\n").replace("\n", ending.decode()).encode("ascii")


def _selected(reg_texts: Mapping[str, str], exclude: tuple[str, ...]) -> dict[str, str]:
	return {name: text for name, text in reg_texts.items() if name not in exclude}


# --- the plan ---


@dataclass
class _Plan:
	writes: dict[str, bytes] = field(default_factory=dict)  # disc path (as spelled in the plan) -> bytes
	problems: list[str] = field(default_factory=list)
	removals: list[Path] = field(default_factory=list)


def _manifest_bytes(entry: FileEntry, read: Callable[[str], bytes], problems: list[str]) -> bytes | None:
	try:
		data = read(entry.path)
	except (OSError, KeyError) as error:
		problems.append(f"{entry.path}: its bytes cannot be read ({error})")
		return None
	if sha256_bytes(data) != entry.sha256:
		problems.append(f"{entry.path}: its bytes do not match the manifest's SHA-256")
		return None
	return data


def _plan_files(tree: Path, manifest: Manifest, read: Callable[[str], bytes], report: LiveReport, plan: _Plan) -> None:
	"""The patched files (overwritten when the disc's copy is stock) and the added ones (written when absent)."""
	wallpaper_prefix = WALLPAPER_FOLDER.casefold() + "/"
	differing: list[str] = []
	for entry in sorted(manifest.files, key=lambda item: item.path.casefold()):
		if entry.kind not in ("patched", "added"):
			continue
		target = disc_path(entry.path)
		if target is None or target.casefold().startswith(wallpaper_prefix):
			if target is None:
				report.not_live.append(entry.path)
			continue
		existing = find_path(tree, target)
		if entry.kind == "patched" and existing is None:
			report.in_cabinet.append(entry.path)
			continue
		data = _manifest_bytes(entry, read, plan.problems)
		if data is None:
			continue
		names = (target, *SECOND_NAMES.get(target, ()))
		for name in names:
			current = find_path(tree, name)
			if current is None:
				if name == target:  # an added file, or a patched file found above under another spelling
					plan.writes[name] = data
					report.added.append(name)
				continue
			held = _sha(current.read_bytes())
			if held == entry.sha256:
				report.unchanged.append(name)
			elif entry.kind == "patched" and held == entry.stock_sha256:
				plan.writes[name] = data
				report.replaced.append(name)
			else:
				differing.append(f"{name} (disc {held[:12]}, stock {(entry.stock_sha256 or 'none')[:12]})")
	if differing:
		plan.problems.append("these disc files are not the stock files the patchers started from: " + "; ".join(differing))


def _plan_wallpapers(tree: Path, manifest: Manifest, read: Callable[[str], bytes], report: LiveReport, plan: _Plan) -> None:
	"""The wallpaper folder holds the manifest's scenes and nothing else."""
	prefix = f"{INSTALL_DIR}/Web/Wallpaper/".casefold()
	scenes = [entry for entry in manifest.files if entry.kind in ("patched", "added") and entry.path.casefold().startswith(prefix)]
	if not scenes:
		return
	keep: set[str] = set()
	for entry in sorted(scenes, key=lambda item: item.path.casefold()):
		data = _manifest_bytes(entry, read, plan.problems)
		if data is None:
			continue
		name = f"{WALLPAPER_FOLDER}/{entry.path.rsplit('/', 1)[1]}"
		keep.add(name.casefold())
		current = find_path(tree, name)
		if current is None or current.read_bytes() != data:
			plan.writes[name] = data
		report.wallpapers.append(name)
	folder = find_path(tree, WALLPAPER_FOLDER)
	if folder is not None:
		for child in sorted(folder.iterdir()):
			if f"{WALLPAPER_FOLDER}/{child.name}".casefold() not in keep:
				plan.removals.append(child)
				report.wallpapers_removed.append(f"{WALLPAPER_FOLDER}/{child.name}")


def _argument_files(arguments: str) -> list[str]:
	"""The Windows paths in a shortcut's arguments (a quoted `C:\\...` path, or a bare one)."""
	found = []
	for word in arguments.replace('"', " ").split():
		if len(word) > 3 and word[1:3] == ":\\":
			found.append(word)
	return found


def _tree_name(windows_path: str) -> str:
	"""A `C:\\` path as the disc spells it: `C:\\ReactOS\\x` is `reactos/x`, `C:\\Sounds\\x` is `Sounds/x`."""
	parts = windows_path[3:].replace("\\", "/")
	disc = disc_path(parts)
	return disc if disc is not None else parts


def _plan_shortcuts(tree: Path, recipe: Recipe, report: LiveReport, plan: _Plan) -> None:
	"""The recipe's shortcuts (on the desktop, or in the Start menu's Programs), for the programs and files that are on the disc. The
	stock desktop links (Install ReactOS among them) stay as they are."""
	for shortcut in recipe.data.get("shortcuts", []):
		name = f"{PROFILE_FOLDER}/{shortcut_place(shortcut)}/{shortcut['name']}.lnk"
		missing = [
			path
			for path in [shortcut["target"], *_argument_files(shortcut["arguments"])]
			if len(path) > 3 and path[1:3] == ":\\" and find_path(tree, _tree_name(path)) is None
		]
		if missing:
			report.shortcuts_skipped.append(f"{shortcut['name']} (not on the disc: {', '.join(missing)})")
			continue
		plan.writes[name] = make_lnk(
			shortcut["target"],
			shortcut["arguments"],
			shortcut["working_dir"],
			shortcut["description"],
			shortcut["show"],
			shortcut["icon"],
			shortcut["icon_index"],
		)
		report.shortcuts.append(name)


def exclude_list(recipe: Recipe) -> tuple[str, ...]:
	"""The settings files left out of the live registry: the recipe's `[iso] exclude_reg`, else `DEFAULT_EXCLUDE_REG`."""
	table = recipe.section("iso")
	listed = table.get("exclude_reg")
	return tuple(listed) if listed is not None else DEFAULT_EXCLUDE_REG


def apply_live(
	tree: Path,
	manifest: Manifest,
	read: Callable[[str], bytes],
	recipe: Recipe,
	reg_texts: Mapping[str, str] | None = None,
	afterglow_files: Path | None = None,
	exclude_reg: tuple[str, ...] | None = None,
	hkcu: str = "HKCU",
) -> LiveReport:
	"""Dress the live environment in `tree`, the disc's file tree. `manifest` is the image's payload manifest and `read(path)` gives a
	manifest file's bytes (from the image, or a tree built from it). `reg_texts` is `{name: .reg text}` in the order the guest applies
	them (default `settings.settings_files(recipe, afterglow_files)`); the names in `exclude_reg` are left out. Everything is checked
	before anything is written: a disc file that is not the stock one, a manifest file whose bytes disagree with its sum, a registry
	value an `.inf` cannot say, or a logon or shell the disc lacks raises `IsoBuildError` naming each problem, and the tree is not
	changed. `hkcu` is how `HKEY_CURRENT_USER` is written (`HKCU`, or `HKU.DEFAULT`)."""
	report = LiveReport()
	plan = _Plan()
	for name in LIVE_STOCK_SUMS:
		if find_path(tree, name) is None:
			raise IsoBuildError(f"{name} is not on the disc; this is not the ReactOS 0.4.16 install disc")
	_plan_files(tree, manifest, read, report, plan)
	_plan_wallpapers(tree, manifest, read, report, plan)
	_plan_shortcuts(tree, recipe, report, plan)
	if reg_texts is None:
		from .settings import settings_files  # imported here: it brings in the VM runner, which the disc build otherwise does not need

		reg_texts = settings_files(recipe, afterglow_files)
	chosen = _selected(reg_texts, exclude_reg if exclude_reg is not None else exclude_list(recipe))
	ops: list[RegOp] = []
	section = ""
	try:
		ops = reg_ops(chosen, hkcu)
		section = reg_to_addreg(chosen, REG_SECTION, hkcu)
		_check_boot_files(tree, ops, plan)
	except (ValueError, IsoBuildError) as error:
		plan.problems.append(str(error))
	unattend_path = find_path(tree, LIVE_UNATTEND)
	syssetup_path = find_path(tree, SYSSETUP)
	assert unattend_path is not None and syssetup_path is not None
	try:
		plan.writes[LIVE_UNATTEND] = edit_live_unattend(unattend_path.read_bytes())
		if section:
			plan.writes[SYSSETUP] = edit_syssetup(syssetup_path.read_bytes(), section)
	except IsoBuildError as error:
		plan.problems.append(str(error))
	if plan.problems:
		raise IsoBuildError("the live environment cannot be dressed:\n  " + "\n  ".join(plan.problems))
	report.registry_values = len(ops)
	report.registry_files = list(chosen)
	for name, data in sorted(plan.writes.items()):
		path = place(tree, name)
		if path.is_file() and path.read_bytes() == data:
			if name not in report.unchanged and name not in report.wallpapers and name not in report.shortcuts:
				report.unchanged.append(name)
			continue
		write_replacing(path, data)
		if name in (LIVE_UNATTEND, SYSSETUP):
			report.edited.append(name)
	for path in plan.removals:
		path.unlink()
	log("iso", f"live environment: {len(report.replaced)} files replaced, {len(report.added)} added, {len(report.wallpapers)} wallpapers")
	return report


def _check_boot_files(tree: Path, ops: list[RegOp], plan: _Plan) -> None:
	"""`_check_boot_files` against the tree as it will be, so a DLL this same run adds counts as on the disc."""
	pending = {name.casefold() for name in plan.writes}
	for op in ops:
		folders = BOOT_VALUES.get((op.key.rsplit("\\", 1)[-1].casefold(), op.name.casefold()))
		if folders is None or not isinstance(op.value, str) or op.kind == 0:
			continue
		if "\\" in op.value or "/" in op.value or op.value.startswith("%"):
			continue
		if not any(find_path(tree, f"{folder}/{op.value}") or f"{folder}/{op.value}".casefold() in pending for folder in folders):
			raise IsoBuildError(f"the registry sets {op.name} to {op.value}, which is not on the disc ({' or '.join(folders)})")
