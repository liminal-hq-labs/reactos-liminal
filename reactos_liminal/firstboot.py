# The first-logon script of the install disc: `AGSETUP.CMD`, the files it needs in the second Setup cabinet and the RunOnce command that
# starts it. The behaviour is described in `docs/iso.md` ("First logon").
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Setup writes the registry hives, the user profiles and the installed `freeldr.ini` itself, so the registry settings, the desktop
# shortcuts and the boot menu cannot ship as files. `agreg.inf` adds one HKLM `RunOnce` entry (`isotree.agreg_inf`); at the first logon
# that runs `%SystemRoot%\Afterglow\AGSETUP.CMD`, which applies the same registry files `settings.settings_files` gives the settings VM,
# copies the shortcuts and notices, replaces a stock boot menu with Afterglow's and restarts. The script reports with the nonce protocol of
# the settings run (`settings.guest_problems`, prefix `agsetup`).
import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import patch_boot, settings
from .cabinet_payload import PayloadFile, validate
from .isobuild import IsoBuildError
from .lnk import make_lnk
from .patch_base import PatchError
from .payload import Manifest
from .recipe import Recipe, shortcut_place

TEMPLATE = settings.REPO / "guest" / "cmd" / "agsetup.cmd.in"
PREFIX = "agsetup"
FOLDER = "Afterglow"  # under the installation folder: %SystemRoot%\Afterglow
LNK_FOLDER = "Afterglow\\lnk"
OUTSIDE_FOLDER = "Afterglow\\outside"
SCRIPT_NAME = "AGSETUP.CMD"
GUEST_DIR = "C:\\Afterglow"
LOG_PATH = GUEST_DIR + "\\agsetup.log"
DONE_PATH = GUEST_DIR + "\\agsetup.done"
RUN_ONCE_COMMAND = "cmd /c %SystemRoot%\\Afterglow\\" + SCRIPT_NAME
# Setup's `.inf` reader takes `%` as the start of a string key, so a literal one is written twice.
RUN_ONCE_INF_COMMAND = RUN_ONCE_COMMAND.replace("%", "%%")
# The folders `image.py` puts the recipe's shortcuts in (the Administrator profile); a test keeps the two equal.
PROFILE_ENTRY_DIR = "Documents and Settings/Administrator"
DESKTOP_ENTRY_DIR = f"{PROFILE_ENTRY_DIR}/Desktop"
ROOT_NOTICES = ("NOTICE.txt", "CHANGES.txt")
LOCALES = ("0409", "1009")  # the locales `regional-canada` is meant for: US and Canadian English
LOCALE_FILES = ("regional-canada",)
# The files the cabinet cannot hold the stock menu variants of, by the SHA-256 of the stock text and of the Afterglow text made from it.
# `unattended` is the golden disk's file, with the default entry and delay put back; `setup` is the file Setup writes, which a disc
# install leaves (the Afterglow text is the same). The interactive install's file has not been captured: add its pair here when it has.
STOCK_MENUS = {
	"unattended": (patch_boot.MENU_STOCK_SHA256[0], patch_boot.MENU_RESULT_SHA256),
	"setup": (patch_boot.MENU_SETUP_SHA256[0], patch_boot.MENU_RESULT_SHA256),
}
TIED_TO_ROOT = re.compile(r"C:\\{1,2}ReactOS", re.IGNORECASE)
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]*$")
# What the script logs for each outcome of the boot menu decision, in the order it decides.
FREELDR_LOG = {
	"path": "freeldr.ini skipped, the system folder is not C:\\ReactOS",
	"kernel": "freeldr.ini skipped, agntoskr.exe is not installed",
	"missing": "freeldr.ini missing",
	"already": "freeldr.ini already has the Afterglow entry",
	"unexpected": "freeldr.ini unexpected",
}


class FirstBootError(Exception):
	"""A first-logon script or payload that cannot be made."""


@dataclass(frozen=True)
class FirstBootFiles:
	"""What the ISO builder adds for the first logon: the cabinet's files, the RunOnce command for `isotree.agreg_inf` and the section
	of the payload manifest the compare tool reads."""

	payload: list[PayloadFile]
	run_once_command: str
	script: str
	nonce: str
	actions: list[str]
	manifest_section: dict
	notes: list[str] = field(default_factory=list)


def _crlf(text: str) -> bytes:
	return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")


def _safe(name: str, what: str) -> str:
	if not SAFE_NAME.match(name):
		raise FirstBootError(f"{what} {name!r} holds a character the script cannot carry (use letters, digits, spaces and . _ ( ) -)")
	return name


def status_lines(action: str, nonce: str) -> list[str]:
	"""The errorlevel report for the command just before it, in the shape the settings script uses."""
	return [
		"if errorlevel 1 (",
		"\tset FAILED=1",
		f"\techo {PREFIX}: status {action} {nonce} 1 >> %LOG%",
		") else (",
		"\tif errorlevel 0 (",
		f"\t\techo {PREFIX}: status {action} {nonce} 0 >> %LOG%",
		"\t) else (",
		"\t\tset FAILED=1",
		f"\t\techo {PREFIX}: status {action} {nonce} -1 >> %LOG%",
		"\t)",
		")",
	]


def _indent(lines: list[str]) -> list[str]:
	return ["\t" + line for line in lines]


def guarded(action: str, nonce: str, conditions: list[tuple[str, str]], run: list[str]) -> list[str]:
	"""`run` when every named variable is defined, else a status of 0 and a line saying why it was skipped. `conditions` are
	`(variable, reason)`."""
	if not conditions:
		return run
	lines = ["set GO=1"]
	for variable, reason in conditions:
		lines.append(f"if not defined {variable} set GO=")
		lines.append(f"if not defined {variable} echo {PREFIX}: skip {action} {reason} >> %LOG%")
	lines.append("if defined GO (")
	lines += _indent(run)
	lines.append(") else (")
	lines.append(f"\techo {PREFIX}: status {action} {nonce} 0 >> %LOG%")
	lines.append(")")
	return lines


def reg_file_names(recipe: Recipe, afterglow_files: Path | None = None) -> dict[str, str]:
	"""The settings files AGSETUP applies, `{name: text}`: `settings.settings_files` without the files `[iso] exclude_reg` names."""
	excluded = set(recipe.section("iso", "exclude_reg"))
	return {name: text for name, text in settings.settings_files(recipe, afterglow_files).items() if name not in excluded}


def locale_probe() -> list[str]:
	"""Sets `LOCALE_OK` when the installed locale is one of `LOCALES`, read from the system's default locale and the user's."""
	lines = [
		"set LOCALE_OK=",
		f'reg query "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Nls\\Locale" /ve > {GUEST_DIR}\\locale.txt',
		f'reg query "HKCU\\Control Panel\\International" /v Locale >> {GUEST_DIR}\\locale.txt',
	]
	for locale in LOCALES:
		lines += [f'find "{locale}" {GUEST_DIR}\\locale.txt > nul', "if not errorlevel 1 set LOCALE_OK=1"]
	lines += [f"del {GUEST_DIR}\\locale.txt", f"echo {PREFIX}: locale ok=%LOCALE_OK% >> %LOG%"]
	return lines


def menu_variants(stock_menus: Mapping[str, bytes]) -> list[tuple[str, bytes, bytes]]:
	"""`(name, stock bytes, Afterglow bytes)` for each captured stock menu, or an error: a menu that is not one of `STOCK_MENUS` is
	refused, because its Afterglow text would be a guess."""
	variants = []
	for name, stock in stock_menus.items():
		stock_sha256 = hashlib.sha256(stock).hexdigest()
		known = STOCK_MENUS.get(name)
		if known is None or known[0] != stock_sha256:
			raise FirstBootError(f"the {name!r} freeldr.ini ({stock_sha256}) is not a captured stock menu: refused")
		try:
			result = patch_boot.afterglow_menu(stock)
		except PatchError as error:
			raise FirstBootError(str(error)) from error
		if hashlib.sha256(result).hexdigest() != known[1]:
			raise FirstBootError(f"the Afterglow menu made from the {name!r} stock menu is not the pinned one")
		variants.append((name, stock, result))
	return variants


def freeldr_outcome(
	installed: bytes | None, variants: list[tuple[str, bytes, bytes]], kernel_present: bool = True, root_ok: bool = True
) -> str:
	"""The decision `AGSETUP.CMD` makes about the installed `freeldr.ini`, on bytes: `path`, `kernel`, `missing`, `already`, `unexpected`,
	or `replace:NAME` when the file equals that stock variant byte for byte. Only an exact match is replaced."""
	if not root_ok:
		return "path"
	if not kernel_present:
		return "kernel"
	if installed is None:
		return "missing"
	for _, _, result in variants:
		if installed == result:
			return "already"
	for name, stock, _ in variants:
		if installed == stock:
			return f"replace:{name}"
	return "unexpected"


def cmd_freeldr_table(script: str) -> list[tuple[str, str | None]]:
	"""The decision order `script` carries, as `(outcome, file it compares C:\\freeldr.ini with)`; read back from the text so a test can
	hold it against `freeldr_outcome`."""
	lines = [line.strip() for line in script.splitlines()]
	table: list[tuple[str, str | None]] = []
	compared: str | None = None
	for line in lines:
		if matched := re.match(r'^fc /b C:\\freeldr\.ini "%AG%\\(\S+)" > nul$', line):
			compared = matched.group(1)
		elif matched := re.search(r"set FL=(\S+)$", line):
			if matched.group(1) != "":
				table.append((matched.group(1), compared))
			compared = None
	return table


def freeldr_lines(variants: list[tuple[str, bytes, bytes]], nonce: str) -> tuple[list[str], list[PayloadFile]]:
	"""The boot menu block and the stock and Afterglow menus it compares with and copies. Menu files are `FLSn.INI` (stock) and
	`FLAn.INI` (Afterglow)."""
	files: list[PayloadFile] = []
	lines = [
		"set FL=",
		"if not defined ROOTOK set FL=path",
		'if not defined FL if not exist "%SystemRoot%\\system32\\agntoskr.exe" set FL=kernel',
		"if not defined FL if not exist C:\\freeldr.ini set FL=missing",
	]
	for number, (_, stock, result) in enumerate(variants, 1):
		files += [PayloadFile(FOLDER, f"FLS{number}.INI", stock), PayloadFile(FOLDER, f"FLA{number}.INI", result)]
	for number, _ in enumerate(variants, 1):
		lines += [
			"if not defined FL (",
			f'\tfc /b C:\\freeldr.ini "%AG%\\FLA{number}.INI" > nul',
			"\tif not errorlevel 1 set FL=already",
			")",
		]
	for number, _ in enumerate(variants, 1):
		lines += [
			"if not defined FL (",
			f'\tfc /b C:\\freeldr.ini "%AG%\\FLS{number}.INI" > nul',
			f"\tif not errorlevel 1 set FL=replace{number}",
			")",
		]
	lines.append("if not defined FL set FL=unexpected")
	for outcome, message in FREELDR_LOG.items():
		lines.append(f'if "%FL%"=="{outcome}" echo {PREFIX}: {message} >> %LOG%')
	for number, (name, _, _) in enumerate(variants, 1):
		lines += [
			f'if "%FL%"=="replace{number}" (',
			f"\techo {PREFIX}: freeldr.ini is the stock {name} menu, replacing it >> %LOG%",
			f"\tcopy /y C:\\freeldr.ini {GUEST_DIR}\\freeldr.bak > nul",
			"\tattrib -r -h -s C:\\freeldr.ini",
			f'\tcopy /y "%AG%\\FLA{number}.INI" C:\\freeldr.ini > nul',
			"\tif errorlevel 1 (",
			f"\t\tcopy /y {GUEST_DIR}\\freeldr.bak C:\\freeldr.ini > nul",
			"\t\tattrib +h +s C:\\freeldr.ini",
			"\t\tset FAILED=1",
			f"\t\techo {PREFIX}: status freeldr {nonce} 1 >> %LOG%",
			"\t) else (",
			"\t\tattrib +h +s C:\\freeldr.ini",
			f"\t\techo {PREFIX}: status freeldr {nonce} 0 >> %LOG%",
			"\t)",
			")",
		]
	replaced = " ".join(f'if not "%FL%"=="replace{number}"' for number, _ in enumerate(variants, 1))
	lines.append(f"{replaced} echo {PREFIX}: status freeldr {nonce} 0 >> %LOG%")
	return lines, files


def _with_serial(script: str) -> str:
	"""Every line the script reports is written to COM1 as well."""
	out = []
	for line in script.split("\n"):
		out.append(line)
		if f"echo {PREFIX}: " in line and line.endswith(">> %LOG%"):
			out.append(line[: -len(">> %LOG%")] + ">> COM1")
	return "\n".join(out)


def _manifest_hash(manifest: Manifest | None, path: str) -> str | None:
	entry = manifest.entry(path) if manifest is not None else None
	return entry.sha256 if entry is not None else None


def build_agsetup(
	recipe: Recipe,
	manifest: Manifest | None,
	nonce: str,
	*,
	read: Callable[[str], bytes] | None = None,
	afterglow_files: Path | None = None,
	stock_menus: Mapping[str, bytes] | None = None,
	serial: bool = False,
	outside: Sequence[PayloadFile] = (),
) -> FirstBootFiles:
	"""Everything the first logon needs. `manifest` is the payload manifest of the image (None for a recipe with no image), `read(path)`
	gives a file of the image by its manifest path (the root notices come from it), `stock_menus` holds the captured stock `freeldr.ini`
	files by `STOCK_MENUS` name (the boot menu step is left out without them), and `serial` writes the report to COM1 as well as to
	`C:\\Afterglow\\agsetup.log`, for a machine that has one. `outside` holds the files for folders outside the installation folder
	(`\\Sounds`, `\\LICENSES`), which Setup 0.4.16 creates but copies nothing into: they travel in the cabinet under `Afterglow\\outside`
	and the script copies each to its folder."""
	if not re.fullmatch(r"[0-9a-f]{8,64}", nonce):
		raise FirstBootError("the nonce must be 8 to 64 lowercase hex digits")
	files: list[PayloadFile] = []
	actions: list[str] = []
	notes: list[str] = []
	blocks: list[str] = []
	root = [("ROOTOK", "the system folder is not C:\\ReactOS")]

	regs = reg_file_names(recipe, afterglow_files)
	if any(name in LOCALE_FILES for name in regs):
		blocks += locale_probe()
	for index, (name, text) in enumerate(settings.settings_files(recipe, afterglow_files).items(), 1):
		if name not in regs:
			continue
		cd_name = settings.cd_file_name(index, name)
		data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")  # as on the settings CD
		files.append(PayloadFile(FOLDER, cd_name, data))
		action = f"reg:{cd_name}"
		actions.append(action)
		conditions = list(root) if TIED_TO_ROOT.search(text) else []
		if name in LOCALE_FILES:
			conditions.append(("LOCALE_OK", f"the locale is not {' or '.join(LOCALES)}"))
		run = [f'regedit /s "%AG%\\{cd_name}"', *status_lines(action, nonce)]
		blocks += guarded(action, nonce, conditions, run)

	page_file = recipe.section("settings", "page_file")
	paging = "HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Memory Management"
	blocks += [
		f'reg add "{paging}" /v PagingFiles /t REG_MULTI_SZ /d "C:\\pagefile.sys {page_file}" /f >> %LOG%',
		*status_lines("pagefile", nonce),
	]
	actions.append("pagefile")

	shortcuts = recipe.data["shortcuts"]
	removals = [_safe(name, "remove_desktop_shortcuts entry") for name in recipe.section("settings", "remove_desktop_shortcuts")]
	if shortcuts or removals:
		blocks += ['if defined USERPROFILE if not exist "%USERPROFILE%\\Desktop" mkdir "%USERPROFILE%\\Desktop"']
		for name in removals:
			for profile in ("USERPROFILE", "ALLUSERSPROFILE"):
				link = f"%{profile}%\\Desktop\\{name}.lnk"
				blocks.append(f'if defined {profile} if exist "{link}" del /q "{link}"')
			blocks.append(f"echo {PREFIX}: stock shortcut {name} removed if present >> %LOG%")
	for number, shortcut in enumerate(shortcuts, 1):
		_safe(shortcut["name"], "shortcut name")
		folder = shortcut.get("folder", "") if shortcut.get("place", "desktop") == "programs" else ""
		if folder:
			_safe(folder, "shortcut folder")
		place = shortcut_place(shortcut)
		profile_folder = "%USERPROFILE%\\" + place.replace("/", "\\")
		try:
			link = make_lnk(
				shortcut["target"],
				shortcut["arguments"],
				shortcut["working_dir"],
				shortcut["description"],
				shortcut["show"],
				shortcut["icon"],
				shortcut["icon_index"],
			)
		except UnicodeEncodeError as error:
			raise FirstBootError(f"shortcut {shortcut['name']!r} is not plain ASCII: {error}") from error
		held = _manifest_hash(manifest, f"{PROFILE_ENTRY_DIR}/{place}/{shortcut['name']}.lnk")
		if held is not None and held != hashlib.sha256(link).hexdigest():
			raise FirstBootError(f"shortcut {shortcut['name']!r} differs from the one in the payload manifest")
		lnk_name = f"LNK{number:02d}.LNK"
		files.append(PayloadFile(LNK_FOLDER, lnk_name, link))
		action = f"shortcut:{lnk_name}"
		actions.append(action)
		conditions = [("USERPROFILE", "there is no user profile")]
		if TIED_TO_ROOT.search(" ".join(str(shortcut[key]) for key in ("target", "arguments", "working_dir", "icon"))):
			conditions.append(root[0])
		run = []
		if place != "Desktop":  # the Desktop folder is made above; a menu folder may not exist yet
			run.append(f'if not exist "{profile_folder}" mkdir "{profile_folder}"')
		run += [f'copy /y "%AG%\\lnk\\{lnk_name}" "{profile_folder}\\{shortcut["name"]}.lnk" > nul', *status_lines(action, nonce)]
		blocks += guarded(action, nonce, conditions, run)

	for notice in ROOT_NOTICES:
		held = _manifest_hash(manifest, notice)
		if held is None or read is None:
			notes.append(f"{notice} is not copied to C:\\: the {'image' if read is None else 'manifest'} does not hold it")
			continue
		data = read(notice)
		if hashlib.sha256(data).hexdigest() != held:
			raise FirstBootError(f"{notice} does not match the payload manifest's SHA-256")
		cab_name = notice.upper()
		files.append(PayloadFile(FOLDER, cab_name, data))
		action = f"notice:{cab_name}"
		actions.append(action)
		blocks += [f'copy /y "%AG%\\{cab_name}" C:\\{notice} > nul', *status_lines(action, nonce)]

	for number, item in enumerate(sorted(outside, key=lambda entry: (entry.directory.casefold(), entry.name.casefold())), 1):
		for part in [*item.directory.strip("\\").split("\\"), item.name]:
			_safe(part, "outside file name or folder")
		target_dir = "C:" + item.directory
		files.append(PayloadFile(OUTSIDE_FOLDER, item.name, item.data))
		action = f"outside:{number:03d}"
		actions.append(action)
		blocks += [
			f'if not exist "{target_dir}" mkdir "{target_dir}"',
			f'copy /y "%AG%\\outside\\{item.name}" "{target_dir}\\{item.name}" > nul',
			*status_lines(action, nonce),
		]

	if stock_menus:
		menu_lines, menu_files = freeldr_lines(menu_variants(stock_menus), nonce)
		blocks += menu_lines
		files += menu_files
		actions.append("freeldr")
	else:
		notes.append("freeldr.ini is not replaced: no captured stock menu was given")

	text = TEMPLATE.read_text(encoding="utf-8").replace("@NONCE@", nonce).replace("@ACTIONS@", "\n".join(blocks))
	if serial:
		text = _with_serial(text)
	script_bytes = _crlf(text)
	files.append(PayloadFile(FOLDER, SCRIPT_NAME, script_bytes))
	try:
		payload = validate(files)
	except IsoBuildError as error:
		raise FirstBootError(str(error)) from error
	section = {
		"nonce": nonce,
		"prefix": PREFIX,
		"actions": actions,
		"log": LOG_PATH.replace("\\", "/"),
		"marker": DONE_PATH.replace("\\", "/"),
		"serial": serial,
		"files": [{"folder": entry.directory, "name": entry.name, "sha256": hashlib.sha256(entry.data).hexdigest()} for entry in payload],
	}
	return FirstBootFiles(payload, RUN_ONCE_INF_COMMAND, text, nonce, actions, section, notes)


def check_report(report: str, nonce: str, actions: list[str]) -> list[str]:
	"""What is wrong with the log `AGSETUP.CMD` left (from the serial port or `C:\\Afterglow\\agsetup.log`); empty when it is complete
	and clean. The same check as the settings run, with the `agsetup` prefix."""
	return settings.guest_problems(report, nonce, actions, PREFIX)
