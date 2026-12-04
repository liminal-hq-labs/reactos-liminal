# A small synthetic stand-in for the official install disc's file tree, with the files the ISO code looks at. No ReactOS file is used.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import random
import shutil
from pathlib import Path

from reactos_liminal import isotree
from reactos_liminal.isobuild import detect_writer

FREELDR = (
	"[FREELOADER]\r\nDefaultOS=LiveImg\r\nTimeOut=3\r\n\r\n[Display]\r\nTitleText=ReactOS Boot Media\r\nMinimalUI=Yes\r\n\r\n"
	'[Operating Systems]\r\nSetup="ReactOS Setup (Text Mode)"\r\nLiveImg="ReactOS Live Environment (Graphics Mode)"\r\n'
	'LiveImg_RamDisk="ReactOS Live Environment - RamDisk"\r\n==\r\n;; Development entries\r\n\r\n'
	"[LiveImg]\r\nBootType=Windows2003\r\nSystemPath=\\reactos\r\nOptions=/FASTDETECT /MININT\r\n\r\n"
	"[LiveImg_RamDisk]\r\nBootType=Windows2003\r\nSystemPath=ramdisk(0)\\reactos\r\nOptions=/FASTDETECT /MININT /RDPATH=\r\n"
)
TXTSETUP = (
	"[HiveInfs.Install]\r\n; Called HiveInfs.Fresh\r\nAddReg = caroots.inf,AddReg\r\nAddReg = registry.inf,AddReg\r\n\r\n"
	"[HiveInfs.Upgrade]\r\nDelReg = registry.inf,DelReg\r\nAddReg = registry.inf,AddReg\r\n\r\n"
	'[Cabinets]\r\nCabinet = reactos.cab\r\n\r\n[SetupData]\r\nSetupDebugOptions = "/DEBUG /KDSERIAL /DEBUGPORT=COM1 /FIRSTCHANCE"\r\n'
)
UNATTEND = (
	'[Unattend]\r\nSignature = "$ReactOS$"\r\n\r\nUnattendSetupEnabled = no\r\n\r\n;[GuiRunOnce]\r\n;cmd.exe\r\n\r\n'
	'[Shell]\r\nDefaultThemesOff = no\r\nCustomDefaultThemeFile = "x.msstyles"\r\n'
)
REACTOS_INF = (
	'[Version]\r\nSignature = "$Windows NT$"\r\n\r\n[Directories]\r\n1 = "\\"\r\n2 = system32\r\n\r\n'
	'[SourceFiles]\r\nreadme.txt=1\r\ncalc.exe=2\r\nwallpaper.bmp=1\r\n\r\n[Strings]\r\nname = "x"\r\n'
)
LONG_NAME = "x86_microsoft.windows.common-controls_6595b64144ccf1df_5.82.2600.2982_none_deadbeef"

FILES = {
	"loader/isoboot.bin": b"\x90" * 2048,
	"loader/isobtrt.bin": b"\x91" * 2048,
	"loader/isombr.bin": b"\xeb" * 440,
	"loader/freeldr.sys": b"freeldr" * 300,
	"freeldr.ini": FREELDR.encode(),
	"i386/txtsetup.sif": TXTSETUP.encode(),
	"i386/unattend.inf": UNATTEND.encode(),
	"i386/reactos.inf": REACTOS_INF.encode(),
	"i386/reactos.cab": b"MSCF" + b"cabinet" * 400,
	"reactos/system32/config/system": b"hive" * 100,
	"reactos/system32/ntoskrnl.exe": b"MZ" * 300,
	"reactos/system32/drivers/cdfs.sys": b"MZ" * 100,
	f"reactos/winsxs/{LONG_NAME}/a.dll": b"MZ",
	"Profiles/Default User/ntuser.dat": b"profile",
}


def make_tree(root: Path) -> Path:
	"""Write the synthetic tree under `root/tree` (with an empty folder, as `Profiles` is on the real disc) and return it."""
	tree = root / "tree"
	for name, data in FILES.items():
		path = tree / name
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_bytes(data)
	(tree / "Profiles" / "Empty").mkdir()
	return tree


def stock_sums() -> dict[str, str]:
	"""The sums of the synthetic files the edits guard (and of the synthetic `[Unattend]` section), to stand in for the real disc's."""
	sums = {name: hashlib.sha256(FILES[name]).hexdigest() for name in isotree.STOCK_SUMS if name != isotree.UNATTEND_SECTION}
	data = UNATTEND.encode()
	sums[isotree.UNATTEND_SECTION] = hashlib.sha256(data[: data.index(b"[Shell]")]).hexdigest()
	return sums


def have_writer() -> bool:
	try:
		detect_writer()
	except Exception:
		return False
	return shutil.which("xorriso") is not None


def add_many_files(tree: Path, count: int = 150, seed: int = 7) -> None:
	"""Add `count` files of varied sizes in a few folders, some with equal contents and some with spaces in the name, so that a
	writer has many files to place and ties to break."""
	rng = random.Random(seed)
	for number in range(count):
		folder = rng.choice(["reactos/system32", "reactos/Fonts", "i386", "Profiles/Default User", "media/sounds", "reactos/inf"])
		name = f"f{rng.randrange(10**6):06d}{' x' if number % 17 == 0 else ''}.{rng.choice(['dll', 'inf', 'wav', 'txt'])}"
		path = tree / folder / name
		path.parent.mkdir(parents=True, exist_ok=True)
		size = rng.choice([0, 1, 100, 2047, 2048, 2049, 5000, 30000])
		path.write_bytes(bytes([number % 256]) * size if number % 5 == 0 else rng.randbytes(size))


def copy_tree_shuffled(source: Path, destination: Path, seed: int) -> Path:
	"""Copy a tree creating its files and folders in a random order, as another filesystem's read order would differ."""
	rng = random.Random(seed)
	entries = sorted(source.rglob("*"))
	rng.shuffle(entries)
	destination.mkdir(parents=True)
	for entry in entries:
		target = destination / entry.relative_to(source)
		if entry.is_dir():
			target.mkdir(parents=True, exist_ok=True)
		else:
			target.parent.mkdir(parents=True, exist_ok=True)
			shutil.copyfile(entry, target)
	return destination
