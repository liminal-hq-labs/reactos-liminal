# A small synthetic stand-in for the live half of the official disc, with a payload manifest for it. No ReactOS file is used.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
from pathlib import Path
from types import SimpleNamespace

from iso_fixtures import make_tree

from reactos_liminal import isolive
from reactos_liminal.payload import Manifest, parse

UNATTEND = (
	b'[Unattend]\r\nSignature = "$ReactOS$"\r\n\r\n; the live system\r\nUnattendSetupEnabled = no\r\n\r\n'
	b"; Enable this section to enable the default ReactOS theme.\r\n[Shell]\r\nDefaultThemesOff = no\r\n"
	b'CustomDefaultThemeFile = "%WINDIR%\\Resources\\Themes\\Lautus\\lautus.msstyles"\r\n'
)
SYSSETUP = (
	b'[Version]\r\nSignature = "$Windows NT$"\r\n\r\n[RegistrationPhase1]\r\nAddReg = Other\r\n\r\n'
	b"[RegistrationPhase2]\r\nRegisterDlls = OleControlDlls\r\nAddReg=Classes\r\n\r\n[OleControlDlls]\r\n11,,atl.dll,1\r\n"
)
STOCK_BLUE = b"stock blue.sys" * 40
STOCK_MSGINA = b"stock msgina" * 40
STOCK_EXPLORER = b"stock explorer" * 40
PATCHED = {
	"ReactOS/system32/drivers/blue.sys": (b"patched blue.sys" * 40, STOCK_BLUE),
	"ReactOS/system32/msgina.dll": (b"patched msgina" * 40, STOCK_MSGINA),
	"ReactOS/explorer.exe": (b"patched explorer" * 40, STOCK_EXPLORER),
	"ReactOS/system32/inside_cabinet.dll": (b"patched cabinet-only file", b"stock cabinet-only file"),
}
ADDED = {
	"ReactOS/Resources/Themes/Afterglow/afterglow.msstyles": b"afterglow style" * 30,
	"ReactOS/Resources/Themes/Afterglow/afterglow.png": b"style resource" * 10,
	"ReactOS/system32/agmsgina.dll": b"agmsgina" * 30,
	"ReactOS/Web/Wallpaper/Dusk.bmp": b"BM dusk" * 50,
	"ReactOS/Web/Wallpaper/Dusk Light.bmp": b"BM dusk light" * 50,
	"Sounds/Dusk melody.wav": b"RIFF" * 20,
}
LIVE_SOURCES = {
	"reactos/unattend.inf": UNATTEND,
	"reactos/inf/syssetup.inf": SYSSETUP,
	"reactos/system32/drivers/blue.sys": STOCK_BLUE,
	"i386/system32/drivers/blue.sys": STOCK_BLUE,
	"reactos/system32/msgina.dll": STOCK_MSGINA,
	"reactos/explorer.exe": STOCK_EXPLORER,
	"reactos/Resources/Themes/Lautus/lautus.msstyles": b"lautus",
	"reactos/Web/Wallpaper/Nebula.bmp": b"stock nebula",
	"reactos/Web/Wallpaper/README.txt": b"stock readme",
	"Profiles/All Users/Desktop/Install ReactOS.lnk": b"stock install link",
}
REG = {
	"quiet": '[HKEY_CURRENT_USER\\Control Panel\\Desktop]\n"ScreenSaveActive"="0"\n',
	"afterglow-logon": '[HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon]\n"GinaDLL"="agmsgina.dll"\n',
	"appearance": '[HKEY_CURRENT_USER\\Control Panel\\Desktop]\n"Wallpaper"="C:\\\\ReactOS\\\\Web\\\\Wallpaper\\\\Dusk.bmp"\n',
	"ac97-preinstall": '[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Enum\\PCI\\VEN_8086\\x]\n"Driver"="ac97"\n',
}
REG = {name: "Windows Registry Editor Version 5.00\n\n" + text for name, text in REG.items()}
SHORTCUT = {
	"name": "Command shell",
	"target": "C:\\ReactOS\\explorer.exe",
	"arguments": "",
	"working_dir": "",
	"description": "x",
	"icon": "",
	"icon_index": 0,
	"show": 1,
}
SOUND_SHORTCUT = {**SHORTCUT, "name": "Sound test", "arguments": '"C:\\Sounds\\Dusk melody.wav"'}
MISSING_SHORTCUT = {**SHORTCUT, "name": "Elsewhere", "target": "C:\\Quill\\Q.EXE"}


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def stock_constants() -> dict:
	"""The sums of the synthetic files, to stand in for the real disc's."""
	return {
		"LIVE_STOCK_SUMS": {"reactos/unattend.inf": sha(UNATTEND), "reactos/inf/syssetup.inf": sha(SYSSETUP)},
		"LIVE_UNATTEND_SECTION_SHA256": sha(UNATTEND[: UNATTEND.index(b"[Shell]")]),
	}


def make_live_tree(root: Path) -> Path:
	tree = make_tree(root)
	for name, data in LIVE_SOURCES.items():
		path = tree / name
		path.parent.mkdir(parents=True, exist_ok=True)
		if path.exists():
			path.unlink()
		path.write_bytes(data)
	return tree


def make_manifest(patched: dict | None = None, added: dict | None = None) -> tuple[Manifest, dict[str, bytes]]:
	patched = PATCHED if patched is None else patched
	added = ADDED if added is None else added
	files = []
	contents: dict[str, bytes] = {}
	for path, (data, stock) in patched.items():
		files.append(entry(path, data, "patched", stock))
		contents[path] = data
	for path, data in added.items():
		files.append(entry(path, data, "added"))
		contents[path] = data
	document = {
		"schema": 1,
		"recipe": {"name": "t", "sha256": "0" * 64},
		"lock": {"sha256": "1" * 64},
		"files": files,
		"removals": [],
		"registry": {"applied": False, "files": [], "values": []},
	}
	return parse(document), contents


def entry(path: str, data: bytes, kind: str, stock: bytes | None = None) -> dict:
	result = {"path": path, "sha256": sha(data), "size": len(data), "kind": kind, "source": {"kind": "patcher", "name": "t"}}
	if stock is not None:
		result["stock_sha256"] = sha(stock)
	return result


def make_recipe(shortcuts: list[dict] | None = None, exclude_reg: list[str] | None = None) -> SimpleNamespace:
	"""Just what `apply_live` reads of a recipe: `data["shortcuts"]` and `section("iso")`."""
	iso = {} if exclude_reg is None else {"exclude_reg": exclude_reg}
	return SimpleNamespace(
		data={"shortcuts": [SHORTCUT] if shortcuts is None else shortcuts}, section=lambda *keys: iso if keys == ("iso",) else {}
	)


__all__ = ["isolive"]
