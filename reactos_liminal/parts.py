# Split a raw disk image into zstd-compressed parts that v86's chunked async disk reads: DIR/START-END.img.zst.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Every chunk gets a file, including all-zero ones (a few bytes each), because v86 asks for any chunk the guest reads. A part is named by
# its byte range, START-END, with END the start plus the chunk size (the last part is shorter than its name says). `manifest.json`
# records the sizes and the SHA-256 of the raw image.
import hashlib
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .normalform import NORMAL_FORM_VERSION, NormalFormError, NormalFormReport, apply_normal_form
from .paths import DEFAULT_WORK
from .recipe import ISO_EPOCH, MIN_CHUNK_SIZE
from .safepaths import StagedOutput, UnsafePathError, copy_sparse, reject_golden_alias, validate_output
from .zerofree import ZeroFreeResult, dig_holes, zero_free_clusters

PART_SUFFIX = ".img.zst"


class PartsError(Exception):
	"""A parts directory that cannot be made or does not match its image."""


@dataclass(frozen=True)
class PartsResult:
	size: int
	chunk: int
	level: int
	parts: int
	zero_parts: int
	compressed_bytes: int
	sha256: str
	zero_free: ZeroFreeResult | None = None
	holes: bool = False
	normal_form: NormalFormReport | None = None


def part_name(start: int, chunk: int) -> str:
	return f"{start}-{start + chunk}{PART_SUFFIX}"


def zstd_compress(data: bytes, level: int) -> bytes:
	"""Compress one chunk with the zstd command (a single thread: the chunks are compressed side by side instead)."""
	argv = ["zstd", f"-{level}", *(["--ultra"] if level > 19 else []), "-T1", "-q", "-c"]
	done = subprocess.run(argv, input=data, capture_output=True, check=False)
	if done.returncode != 0:
		raise PartsError(f"zstd failed: {done.stderr.decode(errors='replace').strip()}")
	return done.stdout


def make_parts(
	image: Path,
	out_dir: Path,
	chunk: int,
	level: int = 19,
	workers: int = 4,
	*,
	work: Path | None = None,
	zero_free: bool = False,
	zero_in_place: bool = False,
	overwrite: bool = False,
	normalise: bool = False,
	epoch: int = ISO_EPOCH,
) -> PartsResult:
	"""Write every part and `manifest.json` into `out_dir`.

	Everything is checked before anything is written (the chunk size, the tools, the paths), the parts are built in a staging folder
	beside `out_dir` and replace it only when all of them are written, so a failure keeps the previous parts. With `zero_free` the
	free clusters are zeroed on a sparse copy of the image; `zero_in_place` zeroes the image itself, which changes the input. With
	`normalise` (which needs `zero_free` and a copy) the copy is then put into its normal form at `epoch` (`normalform.py`): the parts and
	their SHA-256 are of that copy, and the image in the work folder is unchanged."""
	if chunk < MIN_CHUNK_SIZE or chunk & (chunk - 1):
		raise PartsError(f"the chunk size must be a power of two of at least 64 KiB, not {chunk}")
	if shutil.which("zstd") is None:
		raise PartsError("zstd is not installed")
	if not image.is_file():
		raise PartsError(f"no such image: {image}")
	if normalise and (not zero_free or zero_in_place):
		raise PartsError("the normal form is applied to the zeroed copy, so it needs zero-free and not zero-in-place")
	work = work or DEFAULT_WORK
	try:
		reject_golden_alias(image, work)
		resolved_out = validate_output(out_dir, [image], work, "dir", overwrite)
		with StagedOutput(resolved_out, "dir") as staged:
			result = _build_parts(image, staged.path, chunk, level, workers, zero_free, zero_in_place, normalise, epoch)
			staged.promote()
	except UnsafePathError as error:
		raise PartsError(str(error)) from error
	return result


def _build_parts(
	image: Path, stage: Path, chunk: int, level: int, workers: int, zero_free: bool, zero_in_place: bool, normalise: bool, epoch: int
) -> PartsResult:
	source_image = image
	zeroed = None
	holes = False
	normal_form = None
	scratch_copy = stage / ".zeroed.img"
	if zero_free:
		if not zero_in_place:
			copy_sparse(image, scratch_copy)
			source_image = scratch_copy
		zeroed = zero_free_clusters(source_image)
		if normalise:
			try:
				normal_form = apply_normal_form(source_image, epoch)
			except NormalFormError as error:
				raise PartsError(f"the normal form cannot be applied: {error}") from error
		holes = dig_holes(source_image)
	size = source_image.stat().st_size
	zero_compressed = zstd_compress(bytes(chunk), level)
	digest = hashlib.sha256()
	zero_parts = 0
	compressed_bytes = 0
	pending = []
	with open(source_image, "rb") as source, ThreadPoolExecutor(max_workers=workers) as pool:
		for start in range(0, size, chunk):
			data = source.read(chunk)
			digest.update(data)
			is_zero = not any(data)
			zero_parts += is_zero
			# A short last chunk is padded with zeros for the all-zero shortcut only; its part holds exactly the bytes it covers.
			if is_zero and len(data) == chunk:
				pending.append((start, zero_compressed))
			else:
				pending.append((start, pool.submit(zstd_compress, data, level)))
			while len(pending) > workers * 4:
				compressed_bytes += _write_part(stage, chunk, *pending.pop(0))
		for item in pending:
			compressed_bytes += _write_part(stage, chunk, *item)
	scratch_copy.unlink(missing_ok=True)
	result = PartsResult(
		size, chunk, level, -(-size // chunk), zero_parts, compressed_bytes, digest.hexdigest(), zeroed, holes, normal_form
	)
	manifest = {
		"image": image.name,
		"size": result.size,
		"chunk": result.chunk,
		"level": result.level,
		"parts": result.parts,
		"zeroParts": result.zero_parts,
		"compressedBytes": result.compressed_bytes,
		"sha256": result.sha256,
	}
	if normal_form is not None:
		manifest["normalForm"] = NORMAL_FORM_VERSION
	(stage / "manifest.json").write_text(json.dumps(manifest, indent=1))
	return result


def _write_part(out_dir: Path, chunk: int, start: int, compressed) -> int:
	data = compressed if isinstance(compressed, bytes) else compressed.result()
	(out_dir / part_name(start, chunk)).write_bytes(data)
	return len(data)


def read_parts(parts_dir: Path) -> bytes:
	"""Decompress and join the parts of a directory (for checks; the whole image is held in memory)."""
	manifest = json.loads((parts_dir / "manifest.json").read_text())
	chunk = manifest["chunk"]
	image = bytearray()
	for start in range(0, manifest["size"], chunk):
		done = subprocess.run(
			["zstd", "-d", "-q", "-c"], input=(parts_dir / part_name(start, chunk)).read_bytes(), capture_output=True, check=False
		)
		if done.returncode != 0:
			raise PartsError(f"zstd could not read part {start}")
		image += done.stdout
	return bytes(image)
