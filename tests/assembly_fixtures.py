# A small synthetic world for `rl iso`: an official-disc-like tree with the live files, a FAT image holding the manifest's files and the
# notices, the image's payload manifest and a recipe. No ReactOS file is used.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
from pathlib import Path

from iso_fixtures import REACTOS_INF, stock_sums
from live_fixtures import ADDED, PATCHED, entry, make_live_tree, sha, stock_constants

from reactos_liminal import isolive, isotree, patch_textmode
from reactos_liminal.iso import recipe_digest
from reactos_liminal.licences import ChangeRecord, write_licence_files
from reactos_liminal.lock import build_lock
from reactos_liminal.mtools import FatImage
from reactos_liminal.payload import canonical, sha256_bytes
from reactos_liminal.recipe import load

KERNEL = b"MZ" + b"agntoskr" * 60
INF_WITH_WALLPAPERS = REACTOS_INF.replace("2 = system32\r\n", "2 = system32\r\n3 = Web\\Wallpaper\r\n").replace(
	"wallpaper.bmp=1\r\n", "wallpaper.bmp=1\r\nNebula.bmp=3\r\nREADME.txt=3\r\n"
)
STOCK_WALLPAPERS = ("ReactOS/Web/Wallpaper/Nebula.bmp", "ReactOS/Web/Wallpaper/README.txt")
RECIPE_TEXT = """[recipe]
name = "test"

[inputs.reactos_iso]
name = "TEST.iso"
url = "file:///nowhere"
zip_sha256 = "{zero}"
sha256 = "{digest}"

[iso]
volume = "Afterglow"

[patchers]
list = ["afterglow.textmode"]

[[shortcuts]]
name = "Command shell"
target = "C:\\\\ReactOS\\\\explorer.exe"
"""


def make_official_tree(root: Path) -> Path:
	"""The synthetic live tree with a `reactos.inf` that lists a wallpaper folder."""
	tree = make_live_tree(root)
	(tree / "i386" / "reactos.inf").write_bytes(INF_WITH_WALLPAPERS.encode())
	return tree


def synthetic_constants(monkeypatch) -> None:
	"""The sums of the synthetic stock files stand in for the real disc's, and the synthetic `blue.sys` for the patcher's."""
	sums = stock_sums()
	sums["i386/reactos.inf"] = hashlib.sha256(INF_WITH_WALLPAPERS.encode()).hexdigest()
	monkeypatch.setattr(isotree, "STOCK_SUMS", sums)
	for name, value in stock_constants().items():
		monkeypatch.setattr(isolive, name, value)
	patched, stock = PATCHED["ReactOS/system32/drivers/blue.sys"]
	monkeypatch.setattr(patch_textmode, "STOCK_SHA256", sha(stock))
	monkeypatch.setattr(patch_textmode, "RESULT_SHA256", sha(patched))


def write_recipe(path: Path, digest: str) -> object:
	path.write_text(RECIPE_TEXT.format(zero="0" * 64, digest=digest))
	return load(path)


def put(disk: FatImage, scratch: Path, path: str, data: bytes) -> None:
	"""Write `data` to `path` on the image, making its folders."""
	parts = path.split("/")
	for count in range(1, len(parts)):
		disk.make_directory("/".join(parts[:count]))
	local = scratch / "put.bin"
	local.write_bytes(data)
	disk.copy_in(local, path)


def make_image(recipe, fat, scratch: Path, extra_removals=(), trim: bool = False, patched=None, added=None) -> dict[str, bytes]:
	"""Write the manifest's files, the notices and the payload manifest into the FAT image `fat`. Returns the files by path."""
	patched = PATCHED if patched is None else patched
	added = {**ADDED, "ReactOS/system32/agntoskr.exe": KERNEL} if added is None else added
	write_licence_files(fat, recipe, ChangeRecord(), scratch)
	files: list[dict] = []
	contents: dict[str, bytes] = {}
	for path, (data, stock) in patched.items():
		files.append(entry(path, data, "patched", stock))
		contents[path] = data
	for path, data in added.items():
		files.append(entry(path, data, "added"))
		contents[path] = data
	for name in ("NOTICE.txt", "CHANGES.txt"):
		data = fat.read(name)
		files.append(entry(name, data, "generated"))
	for path, data in contents.items():
		put(fat, scratch, path, data)
	removals = [{"path": path, "kind": "file", "by": "stock-wallpapers"} for path in STOCK_WALLPAPERS]
	removals += [{"path": path, "kind": "file", "by": "trim"} for path in extra_removals]
	document = {
		"schema": 1,
		"recipe": recipe_digest(recipe),
		"lock": {"sha256": sha256_bytes(canonical(build_lock(recipe)))},
		"files": files,
		"removals": removals,
		"registry": {"applied": False, "files": [], "values": []},
	}
	fat.image.with_name(fat.image.name + ".payload.json").write_text(json.dumps(document))
	return contents
