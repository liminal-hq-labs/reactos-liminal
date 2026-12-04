# The `afterglow.setup-art` patcher: Setup's wizard art, the status box and the live disc's first-page logo.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""`syssetup.dll` draws the second stage of Setup (the watermark of the Welcome and Finish pages, the mark at the top right of every
interior page, and the "Please wait" status banner and bar) and `userinit.exe` draws the logo of the live disc's language and start
pages (a colour bitmap and the 8-bit mask that is its alpha). Each bitmap is written by `afterglow.dialog-bitmaps`' own functions:
art of the stock depth goes over the old DIB, and the 24-bit watermark over its 8-bit slot goes in a new section the resource's entry
points at. The list (module, id, size, depth, which Afterglow art) is the `bitmaps` list of Afterglow's map.json; this repository holds
only the files, each guarded by the stock file's SHA-256, and a bitmap whose stock size or depth differs from what the map says is
refused (`stock_bits` in `setup_art.json` names the one bitmap the map records at its art's depth).

Graphical Setup, `i386/reactos.exe`, is on the disc only. It carries the same wizard watermark and header as `syssetup.dll`, so the
disc takes them from the image's patched `syssetup.dll` (`setup_program_bytes`, run by `rl iso` and `rl pin`) and the result is pinned
beside the other two files. Results are checked against `pins/icon-families.json`, family `setup-art`, keyed by a digest of the art
used, and stay in the work directory, never in git (ReactOS code).
"""

import hashlib
import json
from pathlib import Path

from . import pe_resources
from .fetch import sha256_file
from .icon_map import load_bitmaps
from .isobuild import freeldr_lookup
from .log import log
from .mtools import FatImage
from .patch_base import PatchedFile, PatchError, active_recorder, is_trimmed, latest_patched
from .patch_bitmaps import PINS_FILE
from .patch_dialog_bitmaps import render_bitmaps, write_bitmaps
from .patch_family import module_name
from .patch_icons import icon_set_digest, require_pin, settle_result
from .pe_resource import PeError, PeFile, dib_info

SPEC_FILE = Path(__file__).resolve().parent / "setup_art.json"
FAMILY = "setup-art"
PATCHER = "afterglow.setup-art"
SYSSETUP = "ReactOS/system32/syssetup.dll"


def load_spec() -> dict:
	return json.loads(SPEC_FILE.read_text())


def pinned_family() -> dict[str, dict[str, str]]:
	"""The `setup-art` results of `pins/icon-families.json`, `{art digest: {file: SHA-256}}`."""
	return json.loads(PINS_FILE.read_text())["families"].get(FAMILY, {})


def own_resources(source_tree: Path, spec: dict) -> list[dict]:
	"""The map's bitmaps of the modules this patcher writes, with the stock depth where the map records the art's own."""
	modules = {module_name(file_spec) for file_spec in spec["files"]}
	stock_bits = spec.get("stock_bits", {})
	return [{**item, "bits": stock_bits.get(item["name"], item["bits"])} for item in load_bitmaps(source_tree) if item["module"] in modules]


def setup_art(golden: FatImage, source_tree: Path, files: Path, scratch: Path) -> list[PatchedFile]:
	"""Write the Setup and live first-page bitmaps into `syssetup.dll` and `userinit.exe`."""
	spec = load_spec()
	pins = pinned_family()
	resources = own_resources(source_tree, spec)
	rendered = render_bitmaps(source_tree, scratch, resources)
	sums = {f"bitmap/{name}": sha for name, (_bytes, sha) in rendered.items()}
	inputs = {file_spec["path"]: latest_patched(scratch, file_spec["path"]) for file_spec in spec["files"]}
	for image_path, earlier in inputs.items():
		if earlier is not None:
			sums[f"base/{image_path}"] = sha256_file(earlier)
	digest = icon_set_digest(sums)
	expected_by_file = pins.get(digest)
	require_pin(digest, expected_by_file, FAMILY, PINS_FILE.name)
	results = []
	for file_spec in spec["files"]:
		image_path = file_spec["path"]
		mine = [resource for resource in resources if resource["module"] == module_name(file_spec)]
		if not mine:
			continue
		if is_trimmed(image_path):
			log("patch", f"   {FAMILY}: {image_path} is removed by the trim, so it is left alone")
			continue
		flat = image_path.replace("/", "_")
		stock_file = scratch / f"{FAMILY}-{flat}"
		golden.copy_out(image_path, stock_file)
		actual = sha256_file(stock_file)
		if actual != file_spec["stock_sha256"]:
			raise PatchError(
				f"{image_path} is not the stock file of ReactOS 0.4.16 i386 (SHA-256 {actual}, expected {file_spec['stock_sha256']}); "
				"its bitmap ids were checked against that one file only"
			)
		try:
			patched_bytes, report = write_bitmaps((inputs[image_path] or stock_file).read_bytes(), mine, rendered)
		except PatchError as error:
			raise PatchError(f"{image_path}: {error}") from error
		patched = scratch / f"{FAMILY}-{flat}.patched"
		patched.write_bytes(patched_bytes)
		result = sha256_file(patched)
		try:
			settle_result(FAMILY, digest, image_path, result, (expected_by_file or {}).get(image_path), PINS_FILE.name)
		except PatchError:
			patched.unlink(missing_ok=True)
			raise
		for line in report:
			log("patch", f"   {image_path}: {line}")
		log("patch", f"   {FAMILY}: {image_path} patched, {len(report)} bitmaps ({result})")
		results.append(PatchedFile(image_path, patched))
	return results


# --- the graphical Setup program, which only the disc holds ---


def setup_program_bytes(stock_exe: bytes, patched_syssetup: bytes) -> bytes:
	"""The disc's `i386/reactos.exe` with the wizard bitmaps of the image's patched `syssetup.dll`. The stock program must be the
	0.4.16 file, each bitmap must be the same size in both files and have the stock program's depth, or the one `syssetup.dll`'s art
	has (the watermark is 24-bit in a new section over the stock 8-bit slot). Nothing else in the program changes."""
	program = load_spec()["program"]
	actual = _sha(stock_exe)
	if actual != program["stock_sha256"]:
		raise PatchError(
			f"{program['path']} is not the stock file of ReactOS 0.4.16 i386 (SHA-256 {actual}, expected {program['stock_sha256']})"
		)
	resources = []
	rendered: dict[str, tuple[bytes, str]] = {}
	try:
		source = PeFile(patched_syssetup)
		program_file = PeFile(stock_exe)
		for resource_id in program["bitmaps"]:
			slot = source.bitmap(resource_id)
			dib = patched_syssetup[slot.data_offset : slot.data_offset + slot.size]
			stock_slot = program_file.bitmap(resource_id)
			old = dib_info(stock_exe[stock_slot.data_offset : stock_slot.data_offset + stock_slot.size])
			name = f"{resource_id}.bmp"
			resources.append(
				{
					"bitmap": name,
					"resource": resource_id,
					"name": f"bitmap {resource_id}",
					"size": [old.width, old.height],
					"bits": old.bits_per_pixel,
				}
			)
			rendered[name] = (b"BM" + bytes(12) + dib, _sha(dib))
	except (PeError, pe_resources.PeError) as error:
		raise PatchError(f"{program['path']} cannot take syssetup.dll's bitmaps: {error}") from error
	try:
		data, _report = write_bitmaps(stock_exe, resources, rendered)
	except PatchError as error:
		raise PatchError(f"{program['path']}: {error}") from error
	return data


def _sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def pinned_program_result(syssetup_sha256: str) -> str | None:
	"""The pinned SHA-256 of `i386/reactos.exe` for the art whose `syssetup.dll` has `syssetup_sha256`, or None when no pinned art has
	that `syssetup.dll`. The pin is keyed by the art, which the disc build does not render, so it is found by the file it comes with."""
	program_path = load_spec()["program"]["path"]
	for results in pinned_family().values():
		if results.get(SYSSETUP) == syssetup_sha256:
			return results.get(program_path)
	return None


def program_from_iso(iso: Path) -> bytes:
	"""The stock `i386/reactos.exe`, read from the official disc."""
	path = load_spec()["program"]["path"]
	record = freeldr_lookup(iso, path)
	if record is None:
		raise PatchError(f"{path} is not on {iso}")
	with open(iso, "rb") as handle:
		handle.seek(record.extent * 2048)
		return handle.read(record.size)


def settle_program(iso: Path, patched: list[PatchedFile]) -> None:
	"""Compute `i386/reactos.exe` from the official disc and the patched `syssetup.dll` and check it against the pin, or, under
	`rl pin`, record it beside the other two results. Nothing is done when `syssetup.dll` was not patched in this run."""
	syssetup = next((item for item in patched if item.image_path == SYSSETUP), None)
	if syssetup is None:
		return
	program_path = load_spec()["program"]["path"]
	result = _sha(setup_program_bytes(program_from_iso(iso), syssetup.local_file.read_bytes()))
	syssetup_sha = sha256_file(syssetup.local_file)
	recorder = active_recorder()
	if recorder is not None:
		digest = next((key for key, results in recorder.results.get(FAMILY, {}).items() if results.get(SYSSETUP) == syssetup_sha), None)
		if digest is None:
			raise PatchError("no recorded setup-art result for the patched syssetup.dll")
		recorder.record(FAMILY, digest, program_path, result)
		return
	expected = pinned_program_result(syssetup_sha)
	if result != expected:
		raise PatchError(f"patched {program_path} is {result}, expected {expected} (pins/icon-families.json, {FAMILY})")
