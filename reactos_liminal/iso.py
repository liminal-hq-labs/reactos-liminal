# `rl iso`: assemble the Afterglow disc from the official install CD and the finished image.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# The finished image is the source of the disc's files: `rl image` writes `NAME.payload.json` beside it, and this module reads that
# manifest (refusing one that belongs to another recipe or lock), takes each file's bytes from the image and puts them where the disc
# can use them. The steps run in a fixed order, each guarded by the module that does it (`docs/iso.md`, "Assembly"):
#
#   1. the official tree     extracted with xorriso and checked against the stock sums
#   2. the second cabinet    the manifest's patched and added files, plus the first-logon script and its files, `agreg.inf` RunOnce
#   3. reactos.inf           the stock wallpapers the image removed are no longer copied by Setup
#   4. unattend.inf [Shell]  the Afterglow visual style (the published disc and, in its answers, the install CD)
#   5. the menu              Afterglow text and colours, the live boot's logo kernel and its stock fallback entry
#   6. the live environment  `isolive.apply_live`: style, registry, patched loose files (`blue.sys` in both places), wallpapers, links
#   6a. graphical Setup      `i386/reactos.exe` takes the wizard bitmaps of the image's patched `syssetup.dll` (RL-93.2)
#   7. the notices           `LICENSES/`, `NOTICE.txt` and `CHANGES.txt` from the image, with a "Disc changes" section added
#   8. the checks and the write; for the published disc, `check_no_answers` first and a read-back of the written disc after
#
# The install CD (`--install-cd`) is the same tree plus the unattended answers, Setup as the default entry and Setup's debugger off, and
# it stays in the work folder. No patcher runs here: a patched file is the image's file, so nothing is patched twice.
import dataclasses
import hashlib
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import isolive, patch_boot, patch_setup_art, patch_textmode
from .cabinet_payload import PayloadFile, validate
from .fetch import FetchError, has_hash
from .firstboot import FirstBootError, build_agsetup
from .isobuild import IsoBuildError, check_tree_names, freeldr_lookup, read_primary_tree, remove_tree, write_iso
from .isotree import (
	REACTOS_INF,
	TXTSETUP,
	UNATTEND,
	apply_install,
	apply_live_kernel,
	apply_menu,
	apply_second_cabinet,
	check_no_answers,
	check_stock_files,
	edit_shell,
	insert_at_section_end,
	pinned_writer,
	remove_source_files,
	section_bounds,
	source_epoch,
	stock_tree,
)
from .licences import IMAGE_CHANGES, IMAGE_LICENCE_FOLDER, IMAGE_NOTICE, disc_notice_text, to_ascii
from .lock import build_lock
from .log import log
from .mtools import FatImage, MtoolsError
from .paths import ensure
from .payload import SUFFIX, Manifest, PayloadError, canonical, check_changes, load, sha256_bytes, to_cabinet_payload
from .recipe import Recipe

DISC_FOLDER = IMAGE_LICENCE_FOLDER
INSTALL_DIR = "ReactOS"
WALLPAPER_PREFIX = f"{INSTALL_DIR}/Web/Wallpaper/"
STYLE_PATH = f"{INSTALL_DIR}/Resources/Themes/Afterglow/afterglow.msstyles"
ROOT_REASON = "the cabinet has no folder for the root of the drive"
DISC_FILES = ("i386/afterglow.cab", "i386/afterglow.inf", "i386/agreg.inf", "freeldr.ini", "i386/unattend.inf", "i386/txtsetup.sif")
CHANGES_HEADING = "6. Disc changes (the remastered install disc)"
NOTICE_HEADING = "On this install disc"


class IsoError(IsoBuildError):
	"""The disc could not be assembled."""


@dataclass
class Assembly:
	"""What the assembly did, for the "Disc changes" section of `CHANGES.txt` and for the tests."""

	notes: list[str] = field(default_factory=list)
	cabinet: list[PayloadFile] = field(default_factory=list)
	live: isolive.LiveReport | None = None
	root_files: list[str] = field(default_factory=list)  # manifest files the cabinet cannot hold at the root of the drive
	outside: list[PayloadFile] = field(default_factory=list)  # files for folders outside the install folder, copied at the first logon
	removed_from_setup: list[str] = field(default_factory=list)
	textmode: bool = False
	setup_program: str = ""  # SHA-256 of the disc's `i386/reactos.exe` when it carries the Setup art
	theme: bool = False
	kernel: bool = False
	nonce: str = ""


# --- the image and its manifest ---


def manifest_path(image: Path) -> Path:
	return image.with_name(image.name + SUFFIX)


def recipe_digest(recipe: Recipe) -> dict:
	"""The recipe's name and one SHA-256 over its files, as `rl image` records them."""
	from .image import _recipe_digest

	return _recipe_digest(recipe)


def load_image_manifest(recipe: Recipe, image: Path) -> Manifest:
	"""The payload manifest `rl image` wrote beside `image`, refused when it is missing or was made for another recipe or lock."""
	path = manifest_path(image)
	if not image.is_file():
		raise IsoError(f"{image} is not there; run `rl image` first")
	if not path.is_file():
		raise IsoError(f"{path} is not there: `rl iso` takes its files from the finished image, so run `rl image` first")
	try:
		manifest = load(path)
	except PayloadError as error:
		raise IsoError(str(error)) from error
	if manifest.recipe != recipe_digest(recipe):
		raise IsoError(f"{path.name} was made for another recipe (or another version of this one); run `rl image` again")
	if manifest.lock_sha256 != sha256_bytes(canonical(build_lock(recipe))):
		raise IsoError(f"{path.name} was made for another lock (a pin or an input changed); run `rl image` again")
	return manifest


def image_reader(image: Path) -> Callable[[str], bytes]:
	disk = FatImage(image)
	return disk.read


def stock_menus_from_golden(golden: Path | None) -> dict[str, bytes]:
	"""The stock `freeldr.ini` files, read from the build's own golden disk (never committed): the file an unattended install leaves
	there, and the file Setup wrote before `install` put the default entry and delay back, which a disc install leaves. Empty when
	the golden disk is missing or holds another file, which leaves the boot menu step out of the first-logon script."""
	if golden is None or not golden.is_file():
		return {}
	try:
		data = FatImage(golden).read(patch_boot.MENU_PATH)
	except MtoolsError:
		return {}
	if hashlib.sha256(data).hexdigest() not in patch_boot.MENU_STOCK_SHA256:
		log("iso", "warning: the golden disk's freeldr.ini is not the pinned stock menu; the first logon will not replace the boot menu")
		return {}
	return {"unattended": data, "setup": patch_boot.setup_written_menu(data)}


# --- the steps ---


def check_not_trimmed(recipe: Recipe, manifest: Manifest) -> None:
	"""The disc does not carry a trim yet: a trimmed image would give a disc that installs files the image does not have."""
	trimmed = [item for item in manifest.removals if item.by == "trim"]
	if trimmed or recipe.section("trim", "profile") != "none" or recipe.section("trim", "extra"):
		raise IsoError(
			f"the recipe trims the system ({len(trimmed)} removals): the remastered ISO does not carry a trim yet, so only a recipe "
			'with trim.profile = "none" can be assembled'
		)


def nonce_for(recipe: Recipe, manifest: Manifest) -> str:
	"""The first-logon run's nonce, from the recipe and the manifest so that two builds of the same inputs agree."""
	digest = hashlib.sha256()
	for part in (manifest.recipe["sha256"], manifest.lock_sha256, recipe.name):
		digest.update(part.encode())
		digest.update(b"\0")
	for entry in manifest.files:
		digest.update(f"{entry.path}\0{entry.sha256}\0".encode())
	return digest.hexdigest()[:16]


def directory_id(tree: Path, folder: str) -> int:
	"""The id `reactos.inf`'s `[Directories]` gives `folder` (spelled with backslashes, as `Web\\Wallpaper`)."""
	lines = (tree / "i386" / "reactos.inf").read_bytes().splitlines(keepends=True)
	start, end = section_bounds(lines, b"[Directories]")
	found = []
	for line in lines[start + 1 : end]:
		text = line.decode("latin-1").strip()
		if "=" in text and not text.startswith(";"):
			number, value = (part.strip() for part in text.split("=", 1))
			if number.isdigit() and value.strip('"').casefold() == folder.casefold():
				found.append(int(number))
	if len(found) != 1:
		raise IsoError(f"reactos.inf names the folder {folder!r} {len(found)} times, not once")
	return found[0]


def remove_stock_wallpapers(tree: Path, manifest: Manifest, assembly: Assembly) -> None:
	"""Setup no longer copies the stock wallpapers the image removed (`reactos.inf`, `[SourceFiles]`)."""
	names: list[str] = []
	check_stock_files(tree, (REACTOS_INF,))
	for removal in manifest.removals:
		if removal.by != "stock-wallpapers" or removal.kind != "file":
			continue
		folders = removal.path.split("/")
		if len(folders) < 3 or folders[0].casefold() != INSTALL_DIR.casefold():
			raise IsoError(f"{removal.path} is not a file under {INSTALL_DIR}; Setup cannot stop copying it")
		identifier = directory_id(tree, "\\".join(folders[1:-1]))
		names.append(f"{folders[-1]}={identifier}")
	if names:
		remove_source_files(tree, names)
		assembly.removed_from_setup = names
		listed = ", ".join(name.split("=")[0] for name in names)
		assembly.notes.append(f"i386/reactos.inf: Setup no longer copies {len(names)} stock wallpaper files the image removed ({listed})")


def apply_theme(tree: Path, recipe: Recipe, manifest: Manifest, assembly: Assembly) -> None:
	"""`unattend.inf`'s `[Shell]` names the Afterglow style, which the cabinet carries (the published disc; the install CD's answers
	carry the same line)."""
	if recipe.section("iso", "setup_theme") != "afterglow":
		return
	if manifest.entry(STYLE_PATH) is None:
		raise IsoError(f"iso.setup_theme is afterglow, but the image holds no {STYLE_PATH}")
	edit_shell(tree, [(isolive.THEME_KEY, isolive.AFTERGLOW_THEME_LINE)])
	assembly.theme = True
	assembly.notes.append("i386/unattend.inf: [Shell] CustomDefaultThemeFile names the Afterglow style; [Unattend] is as shipped")


def split_cabinet(manifest: Manifest, read: Callable[[str], bytes], assembly: Assembly) -> list[PayloadFile]:
	"""The manifest's cabinet files. A file the cabinet cannot hold at the root of the drive is listed (the first-logon script copies
	the notices there); any other refusal stops the build. Files for folders outside the install folder (`\\Sounds`) are kept apart in
	`assembly.outside`: Setup 0.4.16 creates such a folder and copies nothing into it, so the first-logon script copies them."""
	split = to_cabinet_payload(manifest, read, INSTALL_DIR, absolute_folders=False)
	assembly.outside = split.outside
	other = [item for item in split.refused if item.reason != ROOT_REASON]
	if other:
		raise IsoError("these files cannot go in the second cabinet:\n  " + "\n  ".join(f"{item.path}: {item.reason}" for item in other))
	assembly.root_files = sorted(item.path for item in split.refused)
	return split.files


def apply_logo_kernel(tree: Path, manifest: Manifest, read: Callable[[str], bytes], assembly: Assembly) -> None:
	"""The live boot's Afterglow logo, when the image has the logo kernel."""
	entry = manifest.entry(patch_boot.PATCHED_KERNEL_PATH)
	if entry is None:
		assembly.notes.append("freeldr.ini: the live entry keeps the stock kernel (the image has no agntoskr.exe)")
		return
	data = read(entry.path)
	if sha256_bytes(data) != entry.sha256:
		raise IsoError(f"{entry.path}: its bytes do not match the manifest's SHA-256")
	apply_live_kernel(tree, data)
	assembly.kernel = True
	assembly.notes.append("freeldr.ini: [LiveImg] starts reactos/system32/agntoskr.exe; the stock entry stays as LiveImg_Stock")


def check_textmode(tree: Path, manifest: Manifest, assembly: Assembly) -> None:
	"""When the image carries the text-mode palette, both of the disc's `blue.sys` files are exactly that file (`isolive.apply_live`
	wrote each as a new file, so the other name was never changed through a hard link), and are not one file."""
	entry = manifest.entry(patch_textmode.PATH)
	if entry is None or entry.kind != "patched":
		assembly.notes.append("blue.sys: text-mode Setup keeps its stock colours (the image has no afterglow.textmode)")
		return
	if entry.stock_sha256 != patch_textmode.STOCK_SHA256 or entry.sha256 != patch_textmode.RESULT_SHA256:
		raise IsoError("the image's blue.sys is not the one afterglow.textmode makes from the 0.4.16 file")
	inodes = set()
	for name in patch_textmode.DISC_PATHS:
		path = tree / name
		if not path.is_file() or sha256_bytes(path.read_bytes()) != entry.sha256:
			raise IsoError(f"{name} is not the Afterglow text-mode blue.sys")
		inodes.add((path.stat().st_dev, path.stat().st_ino))
	if len(inodes) != len(patch_textmode.DISC_PATHS):
		raise IsoError("the disc's two blue.sys files are one file; a write through one would change the other")
	assembly.textmode = True
	assembly.notes.append("blue.sys: the Afterglow text-mode palette, in " + " and ".join(patch_textmode.DISC_PATHS))


def apply_setup_program(tree: Path, manifest: Manifest, read: Callable[[str], bytes], assembly: Assembly) -> None:
	"""Graphical Setup's `i386/reactos.exe` (the first stage; it is only on the disc) takes the two wizard bitmaps of the image's
	patched `syssetup.dll`, when `afterglow.setup-art` patched it. The stock program must be the 0.4.16 file, the image's file must be
	the manifest's and a pinned result of that art, and the result must be the pinned `i386/reactos.exe`; it is written as a new file
	over the name (RL-84.5). A rerun on a tree that already holds the result changes nothing."""
	spec = patch_setup_art.load_spec()
	program = spec["program"]
	entry = manifest.entry(patch_setup_art.SYSSETUP)
	if entry is None or entry.kind != "patched" or entry.source.get("name") != patch_setup_art.PATCHER:
		assembly.notes.append(f"{program['path']}: graphical Setup keeps its stock art (the image has no afterglow.setup-art)")
		return
	if entry.stock_sha256 != next(item["stock_sha256"] for item in spec["files"] if item["path"] == entry.path):
		raise IsoError(f"the image's {entry.path} was not made from the stock file afterglow.setup-art is written for")
	patched = read(entry.path)
	if sha256_bytes(patched) != entry.sha256:
		raise IsoError(f"{entry.path}: its bytes do not match the manifest's SHA-256")
	expected = patch_setup_art.pinned_program_result(entry.sha256)
	if expected is None:
		raise IsoError(f"the image's {entry.path} is not a pinned result of afterglow.setup-art (run `rl pin`)")
	target = isolive.find_path(tree, program["path"])
	if target is None:
		raise IsoError(f"{program['path']} is not on the official disc")
	held = target.read_bytes()
	if sha256_bytes(held) != expected:
		try:
			result = patch_setup_art.setup_program_bytes(held, patched)
		except patch_setup_art.PatchError as error:
			raise IsoError(str(error)) from error
		if sha256_bytes(result) != expected:
			raise IsoError(f"{program['path']} would be {sha256_bytes(result)}, the pin says {expected}")
		isolive.write_replacing(target, result)
	assembly.setup_program = expected
	assembly.notes.append(
		f"{program['path']}: graphical Setup's wizard watermark and header are Afterglow's, copied from the image's {entry.path} "
		f"(SHA-256 before {program['stock_sha256']}, after {expected})"
	)


def check_setup_program(tree: Path, assembly: Assembly) -> None:
	"""The tree's `i386/reactos.exe` is the pinned result when the assembly wrote it."""
	if not assembly.setup_program:
		return
	path = tree / patch_setup_art.load_spec()["program"]["path"]
	if not path.is_file() or sha256_bytes(path.read_bytes()) != assembly.setup_program:
		raise IsoError(f"{path.relative_to(tree).as_posix()} is not the Afterglow Setup program")


def disc_notices(image: Path, destination: Path) -> list[str]:
	"""Copy `LICENSES/`, `NOTICE.txt` and `CHANGES.txt` out of the image into the tree. Returns the names on the disc. A missing file
	means `rl image` has not written them, and a remaster without the notices is not published."""
	disk = FatImage(image)
	names: list[str] = []
	for name in (IMAGE_NOTICE, IMAGE_CHANGES):
		if not disk.exists(name):
			raise IsoError(f"{name} is not in the image {image}; run `rl image` first")
		disk.copy_out(name, destination / name)
		names.append(name)
	folder = destination / DISC_FOLDER
	folder.mkdir(parents=True, exist_ok=True)
	listing = disk.run("mdir", "-b", f"::/{DISC_FOLDER}", check=False)
	if listing.returncode != 0:
		raise IsoError(f"{DISC_FOLDER} is not in the image {image}; run `rl image` first")
	for line in listing.stdout.decode(errors="replace").splitlines():
		file_name = line.strip().rsplit("/", 1)[-1]
		if file_name and file_name not in (".", ".."):
			disk.copy_out(f"{DISC_FOLDER}/{file_name}", folder / file_name)
			names.append(f"{DISC_FOLDER}/{file_name}")
	if len(names) < 3:
		raise IsoError(f"{DISC_FOLDER} in the image {image} holds no licence texts")
	return names


def disc_changes_text(assembly: Assembly) -> str:
	"""The "Disc changes" section: every edit to the official disc and the second cabinet's contents."""
	lines = ["", CHANGES_HEADING, "-" * len(CHANGES_HEADING)]
	lines += ["The disc is the official ReactOS 0.4.16 install CD with these edits; reactos.cab is as shipped."]
	lines += [f"  {note}" for note in assembly.notes]
	live = assembly.live
	if live is not None:
		lines += [
			f"  live environment: {len(live.replaced)} loose files replaced, {len(live.added)} added, {len(live.wallpapers)} wallpapers, "
			f"{len(live.shortcuts)} desktop shortcuts, {live.registry_values} registry values"
		]
		lines += [f"    replaced {name}" for name in sorted(live.replaced)]
	lines += [f"i386/afterglow.cab holds {len(assembly.cabinet)} files that Setup copies after reactos.cab (a later copy of a file wins):"]
	lines += [f"  {entry.directory}\\{entry.name}" for entry in assembly.cabinet]
	if assembly.root_files:
		lines += ["Image files at the root of the drive, which the first logon copies instead: " + ", ".join(assembly.root_files) + "."]
	if assembly.outside:
		names = sorted(f"{entry.directory}\\{entry.name}" for entry in assembly.outside)
		lines += ["Image files in folders outside the system folder, which the first logon copies instead: " + ", ".join(names) + "."]
	return to_ascii("\n".join(lines) + "\n").replace("\n", "\r\n")


def add_disc_changes(tree: Path, assembly: Assembly) -> None:
	path = tree / IMAGE_CHANGES
	data = path.read_bytes()
	if CHANGES_HEADING.encode() in data:
		raise IsoError(f"{IMAGE_CHANGES} already has a disc changes section")
	path.write_bytes(data.rstrip(b"\r\n") + b"\r\n" + disc_changes_text(assembly).encode("ascii"))


def add_disc_notice(tree: Path) -> None:
	"""Append what `reactos.cab` carries to the disc's `NOTICE.txt`: the stock wallpapers' credits, Wine Gecko and the WineVDM build."""
	path = tree / IMAGE_NOTICE
	data = path.read_bytes()
	if NOTICE_HEADING.encode() in data:
		raise IsoError(f"{IMAGE_NOTICE} already has an install disc section")
	text = disc_notice_text().replace("\n", "\r\n").encode("ascii")
	path.write_bytes(data.rstrip(b"\r\n") + b"\r\n" + text)


# --- the assembly ---


def assemble_tree(
	tree: Path,
	recipe: Recipe,
	manifest: Manifest,
	read: Callable[[str], bytes],
	image: Path,
	scratch: Path,
	*,
	stock_menus: Mapping[str, bytes] | None = None,
	afterglow_files: Path | None = None,
	nonce: str | None = None,
) -> Assembly:
	"""Edit `tree`, the official disc's extracted tree, into the Afterglow disc (the published disc's content; the install CD adds the
	answers to it). Every guard in the modules it calls stays in force: a stock file that is not the 0.4.16 one, a line that is not
	there exactly once or a manifest file that disagrees with its sum stops the build."""
	assembly = Assembly()
	check_not_trimmed(recipe, manifest)
	assembly.nonce = nonce or nonce_for(recipe, manifest)
	epoch = source_epoch(recipe)
	cabinet_files = split_cabinet(manifest, read, assembly)
	try:
		first = build_agsetup(
			recipe, manifest, assembly.nonce, read=read, afterglow_files=afterglow_files, stock_menus=stock_menus, outside=assembly.outside
		)
	except FirstBootError as error:
		raise IsoError(str(error)) from error
	try:
		assembly.cabinet = validate([*cabinet_files, *first.payload])
	except IsoBuildError as error:
		raise IsoError(str(error)) from error
	apply_second_cabinet(tree, assembly.cabinet, epoch, scratch, first.run_once_command)
	assembly.notes += [
		"i386/afterglow.cab and i386/afterglow.inf added; i386/txtsetup.sif lists the cabinet",
		"i386/agreg.inf: a RunOnce entry starts the first-logon script (Afterglow\\AGSETUP.CMD under the system folder)",
		*[f"first logon: {note}" for note in first.notes],
	]
	remove_stock_wallpapers(tree, manifest, assembly)
	apply_theme(tree, recipe, manifest, assembly)
	apply_menu(tree)
	assembly.notes.append("freeldr.ini: Afterglow menu text and colours; the default entry stays the live environment")
	apply_logo_kernel(tree, manifest, read, assembly)
	live_manifest = manifest
	if not recipe.section("iso", "live_wallpapers"):
		kept = tuple(item for item in manifest.files if not item.path.casefold().startswith(WALLPAPER_PREFIX.casefold()))
		live_manifest = dataclasses.replace(manifest, files=kept)
		assembly.notes.append("reactos/Web/Wallpaper: the live environment keeps the stock wallpapers (iso.live_wallpapers is false)")
	assembly.live = isolive.apply_live(tree, live_manifest, read, recipe, afterglow_files=afterglow_files)
	check_textmode(tree, manifest, assembly)
	apply_setup_program(tree, manifest, read, assembly)
	check_setup_program(tree, assembly)
	names = disc_notices(image, tree)
	assembly.notes.append(f"{', '.join(names[:2])} and {DISC_FOLDER}/ added from the image; CHANGES.txt carries this section")
	add_disc_changes(tree, assembly)
	add_disc_notice(tree)
	check_tree_names(tree)
	return assembly


def install_answers(recipe: Recipe, theme: bool) -> bytes:
	"""The install CD's unattended answers, with the same `[Shell]` style line as the published disc."""
	from .install import render_unattend

	answers = render_unattend(recipe).replace("\r\n", "\n").encode()
	if theme:
		answers = insert_at_section_end(answers, b"[Shell]", isolive.AFTERGLOW_THEME_LINE)
	return answers


def read_disc_file(iso: Path, path: str) -> bytes:
	record = freeldr_lookup(iso, path)
	if record is None:
		raise IsoError(f"{path} is not on the written disc")
	with open(iso, "rb") as handle:
		handle.seek(record.extent * 2048)
		return handle.read(record.size)


def check_written_disc(iso: Path, assembly: Assembly, published: bool) -> None:
	"""Read the written disc back: the files the assembly added are on it, and a published disc still refuses the answers."""
	names = read_primary_tree(iso)
	expected = [*DISC_FILES, IMAGE_NOTICE, IMAGE_CHANGES, f"{DISC_FOLDER}/GPL-2.0.txt"]
	if assembly.kernel:
		expected.append("reactos/system32/agntoskr.exe")
	for name in expected:
		if name not in names:
			raise IsoError(f"{name} is not on the written disc")
	if assembly.textmode:
		blues = {read_disc_file(iso, name) for name in patch_textmode.DISC_PATHS}
		if len({sha256_bytes(data) for data in blues}) != 1 or sha256_bytes(blues.pop()) != patch_textmode.RESULT_SHA256:
			raise IsoError("the written disc's blue.sys files are not the Afterglow text-mode file")
	if assembly.setup_program:
		program = patch_setup_art.load_spec()["program"]["path"]
		if sha256_bytes(read_disc_file(iso, program)) != assembly.setup_program:
			raise IsoError(f"the written disc's {program} is not the Afterglow Setup program")
	if published:
		check_disc_has_no_answers(iso, names)


def check_disc_has_no_answers(iso: Path, names: Iterable[str] | None = None) -> None:
	"""Read the answers files back from a written disc and refuse one that would install unattended (`check_no_answers`)."""
	names = list(read_primary_tree(iso) if names is None else names)
	with tempfile.TemporaryDirectory() as folder:
		probe = Path(folder)
		for name in ("freeldr.ini", UNATTEND, TXTSETUP, "reactos/unattend.inf"):
			if name in names:
				(probe / name).parent.mkdir(parents=True, exist_ok=True)
				(probe / name).write_bytes(read_disc_file(iso, name))
		if UNATTEND not in names:
			raise IsoError(f"{UNATTEND} is not on the disc: it is not an install disc this tool can check")
		check_no_answers(probe)


def check_published_disc(iso: Path) -> list[str]:
	"""The checks a release makes on the ISO it attaches, from the file alone: no unattended answers, and the notice that carries the
	credits for what `reactos.cab` holds. Returns what was checked."""
	check_disc_has_no_answers(iso)
	notice = read_disc_file(iso, IMAGE_NOTICE).decode("ascii", errors="replace")
	for needle in (NOTICE_HEADING, "CC-BY-NC-3.0", "Wine Gecko", "WineVDM"):
		if needle not in notice:
			raise IsoError(f"{IMAGE_NOTICE} on the disc does not mention {needle!r}")
	return ["no unattended answers (check_no_answers)", f"{IMAGE_NOTICE} carries the wallpaper, Gecko and WineVDM notices"]


def build_iso(
	recipe: Recipe,
	work: Path,
	image: Path,
	out: Path,
	official_iso: Path | None = None,
	*,
	install_cd: bool = False,
	afterglow_files: Path | None = None,
	stock_menus: Mapping[str, bytes] | None = None,
	scratch_dir: Path | None = None,
) -> Path:
	"""Assemble the disc from the official ISO and `image` (with its payload manifest) and write it to `out`. The published disc has no
	unattended answers and is checked for that; `install_cd` writes the test install CD instead, which must stay in `work`. The official
	ISO is only read, and the result is never the official ISO's own path. The tree is assembled under `scratch_dir` (default
	`work/scratch`); the release build gives a folder on another filesystem to check the disc does not depend on where its tree was."""
	pin = recipe.section("inputs", "reactos_iso")
	official = official_iso or work / "dl" / pin["name"]
	if not has_hash(official, pin["sha256"]):
		raise FetchError(f"{official} is not the pinned ISO (expected SHA-256 {pin['sha256']}); run `rl fetch` first")
	if out.resolve() == official.resolve():
		raise IsoError("the output must not be the official ISO")
	if install_cd and not out.resolve().is_relative_to(work.resolve()):
		raise IsoError("the install CD carries the unattended answers, which format disk 0: it stays in the work folder")
	manifest = load_image_manifest(recipe, image)
	read = image_reader(image)
	disk = FatImage(image)
	for name in (IMAGE_NOTICE, IMAGE_CHANGES):
		if not disk.exists(name):
			raise IsoError(f"{name} is not in the image {image}; run `rl image` first")
	problems = check_changes(manifest, read(IMAGE_CHANGES))
	if problems:
		raise IsoError("CHANGES.txt in the image disagrees with its payload manifest:\n  " + "\n  ".join(problems))
	writer = pinned_writer(recipe)
	scratch_root = scratch_dir or ensure(work, "scratch")
	scratch_root.mkdir(parents=True, exist_ok=True)
	with tempfile.TemporaryDirectory(dir=scratch_root) as scratch_name:
		scratch = Path(scratch_name)
		tree = scratch / "tree"
		try:
			stock_tree(official, tree)
			assembly = assemble_tree(tree, recipe, manifest, read, image, scratch, stock_menus=stock_menus, afterglow_files=afterglow_files)
			if install_cd:
				apply_install(tree, install_answers(recipe, assembly.theme))
			else:
				check_no_answers(tree)
			write_iso(tree, out, scratch, writer, source_epoch(recipe), recipe.section("iso")["volume"])
		finally:
			remove_tree(tree)
	check_written_disc(out, assembly, published=not install_cd)
	for note in assembly.notes:
		log("iso", note)
	log("iso", f"wrote {out} ({'install CD' if install_cd else 'published disc'}) with {writer.identity}")
	return out
