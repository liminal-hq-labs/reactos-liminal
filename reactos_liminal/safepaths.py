# Safe outputs: check every input and output path before anything is written, build into a fresh sibling staging folder, and promote
# it only when every step has finished, so a failed run leaves the previous complete output and the input untouched.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Ownership: a folder is RL-owned when it is empty, holds the marker file `.rl-owned`, or holds the `manifest.json` that `rl parts`
# writes (parts folders carry no marker, so a published folder holds only the parts and the manifest). A file is RL-owned when it
# sits in `WORK/images`, or has a sidecar `NAME.rl-owned` beside it. Replacing anything else needs `--overwrite`, which still refuses
# the protected paths (the repository, the work directory and its golden folder, and every ancestor of them).
#
# Promotion: a lock file `.NAME.rl-lock` (holding the pid) in the output's parent stops two runs from writing one output. A file is
# promoted with one atomic rename. A folder is promoted in two renames (the old one to `.NAME.rl-previous`, then the staging folder
# to NAME), and the recovery rule, applied under the lock at the start of the next run, makes an interruption between them harmless:
# when `.NAME.rl-previous` exists and NAME does not, the previous output is moved back; when both exist the promotion finished and
# the leftover is removed.
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .log import log
from .paths import DEFAULT_WORK, REPO

MARKER = ".rl-owned"
PARTS_MANIFEST = "manifest.json"
SIDECAR_SUFFIXES = (".settings.json", ".payload.json")
_PARTS_MANIFEST_KEYS = {"image", "size", "chunk", "parts", "sha256"}


class UnsafePathError(Exception):
	"""A path that must not be read from, written to or replaced."""


def _is_within(path: Path, root: Path) -> bool:
	return path == root or root in path.parents


def _same_file(first: Path, second: Path) -> bool:
	try:
		return os.path.samefile(first, second)
	except OSError:
		return False


def _golden_roots(work: Path) -> list[Path]:
	return [(work / "golden").resolve(), (DEFAULT_WORK / "golden").resolve()]


def _cache_roots(work: Path) -> list[Path]:
	return [work.resolve(), DEFAULT_WORK.resolve()]


def _golden_entries(work: Path) -> list[Path]:
	entries = []
	for root in _golden_roots(work):
		if root.is_dir():
			entries += [path for path in root.rglob("*") if path.is_file()]
	return entries


def reject_golden_alias(path: Path, work: Path, what: str = "the image") -> None:
	"""Refuse a path that is a golden disk or a symlink or hard link to one."""
	resolved = path.resolve()
	for root in _golden_roots(work):
		if _is_within(resolved, root):
			raise UnsafePathError(f"refusing to change a golden disk ({resolved}); make an image with `rl image` first")
	if path.is_file() and path.stat().st_nlink > 1:
		for entry in _golden_entries(work):
			if _same_file(path, entry):
				raise UnsafePathError(f"{what} {path} is a hard link to the golden disk {entry}")


def is_owned_directory(path: Path) -> bool:
	if not path.is_dir():
		return False
	if (path / MARKER).is_file():
		return True
	if not any(path.iterdir()):
		return True
	try:
		manifest = json.loads((path / PARTS_MANIFEST).read_text())
	except (OSError, ValueError):
		return False
	return isinstance(manifest, dict) and manifest.keys() >= _PARTS_MANIFEST_KEYS


def _sidecar(path: Path) -> Path:
	return path.with_name(path.name + MARKER)


def is_owned_file(path: Path, work: Path) -> bool:
	if not path.is_file():
		return False
	return _is_within(path.resolve(), (work / "images").resolve()) or _sidecar(path).is_file()


def validate_output(out: Path, inputs: list[Path], work: Path, kind: str, overwrite: bool = False) -> Path:
	"""Check an output (`kind` is "dir" or "file") against its inputs and the protected paths before anything is written. Returns
	the resolved output path, which is the one to write."""
	resolved = out.expanduser().resolve()
	for protected in (REPO, *_golden_roots(work)):
		if _is_within(resolved, protected) or _is_within(protected, resolved):
			raise UnsafePathError(f"the output {resolved} overlaps the protected path {protected}")
	for root in _cache_roots(work):
		if _is_within(root, resolved):
			raise UnsafePathError(f"the output {resolved} is, or holds, the work directory {root}")
	for source in inputs:
		resolved_source = source.expanduser().resolve()
		if resolved == resolved_source:
			raise UnsafePathError(f"the output and the input are the same path: {resolved}")
		if _is_within(resolved_source, resolved) or _is_within(resolved, resolved_source):
			raise UnsafePathError(f"the output {resolved} and the input {resolved_source} overlap")
		if resolved.exists() and _same_file(resolved, resolved_source):
			raise UnsafePathError(f"the output {resolved} is a link to the input {resolved_source}")
	if kind == "file":
		if resolved.is_dir():
			raise UnsafePathError(f"the output {resolved} is a directory, not a file")
		if resolved.exists():
			if resolved.stat().st_nlink > 1:
				for other in [*inputs, *_golden_entries(work)]:
					if _same_file(resolved, other):
						raise UnsafePathError(f"the output {resolved} is a hard link to {other}")
			if not resolved.is_file():
				raise UnsafePathError(f"the output {resolved} is not a regular file")
			if not is_owned_file(resolved, work) and not overwrite:
				raise UnsafePathError(
					f"{resolved} exists and was not made by rl (no `{_sidecar(resolved).name}` beside it); pass --overwrite to replace it"
				)
	else:
		if resolved.exists() and not resolved.is_dir():
			raise UnsafePathError(f"the output {resolved} exists and is not a directory")
		if resolved.is_dir():
			for source in inputs:
				for current, _, names in os.walk(resolved):
					for name in names:
						if _same_file(Path(current) / name, source):
							raise UnsafePathError(f"{Path(current) / name} inside the output is a link to the input {source}")
			if not is_owned_directory(resolved) and not overwrite:
				raise UnsafePathError(
					f"{resolved} exists and is not a folder of rl parts (no `{MARKER}` or `{PARTS_MANIFEST}`); "
					"pass --overwrite to replace it"
				)
	return resolved


def copy_sparse(source: Path, destination: Path) -> None:
	"""Copy a disk image sparsely to a path that does not exist yet. Never replaces or unlinks anything."""
	if destination.exists() or destination.is_symlink():
		raise UnsafePathError(f"refusing to copy over an existing path: {destination}")
	if destination.parent.exists() and destination.parent.resolve() == source.resolve().parent and destination.name == source.name:
		raise UnsafePathError("the copy would be its own source")
	done = subprocess.run(
		["cp", "--sparse=always", "--reflink=auto", str(source), str(destination)], capture_output=True, text=True, check=False
	)
	if done.returncode != 0:
		raise UnsafePathError(f"cannot copy {source}: {done.stderr.strip()}")
	destination.chmod(0o644)


class StagedOutput:
	"""Hold the lock, recover an interrupted promotion, and give a fresh staging path beside the output.

	`path` is the staging folder (kind "dir") or the file to write inside one (kind "file"). Call `promote()` once every step has
	finished. When the block raises, the staging folder is kept for diagnosis, the previous output is left as it was and the error
	carries on."""

	def __init__(self, out: Path, kind: str):
		self.out = out
		self.kind = kind
		self.lock = out.with_name(f".{out.name}.rl-lock")
		self.previous = out.with_name(f".{out.name}.rl-previous")
		self.stage: Path | None = None
		self.path: Path | None = None
		self._locked = False

	def __enter__(self) -> "StagedOutput":
		self.out.parent.mkdir(parents=True, exist_ok=True)
		self._acquire()
		try:
			self._recover()
			self.stage = Path(tempfile.mkdtemp(prefix=f".{self.out.name}.rl-stage-", dir=self.out.parent))
			self.path = self.stage if self.kind == "dir" else self.stage / self.out.name
		except BaseException:
			self._release()
			raise
		return self

	def __exit__(self, exc_type, exc, traceback) -> bool:
		if exc_type is not None and self.stage is not None and self.stage.exists():
			log("safe", f"the run failed; {self.out} is unchanged and the partial work is kept in {self.stage} for diagnosis")
		self._release()
		return False

	def _acquire(self) -> None:
		for _ in range(2):
			try:
				descriptor = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
			except FileExistsError:
				if self._lock_is_live():
					raise UnsafePathError(f"another run is writing {self.out} (lock {self.lock}); remove the lock if it is not") from None
				self.lock.unlink(missing_ok=True)  # the run that took it is gone
				continue
			with os.fdopen(descriptor, "w") as handle:
				handle.write(str(os.getpid()))
			self._locked = True
			return
		raise UnsafePathError(f"cannot take the lock {self.lock}")

	def _lock_is_live(self) -> bool:
		try:
			pid = int(self.lock.read_text().strip())
			os.kill(pid, 0)
		except (OSError, ValueError):
			return False
		return True

	def _release(self) -> None:
		if self._locked:
			self.lock.unlink(missing_ok=True)
			self._locked = False

	def _recover(self) -> None:
		if not self.previous.exists():
			return
		if self.out.exists():
			shutil.rmtree(self.previous, ignore_errors=True)  # the promotion finished; only the old copy was left
		else:
			os.rename(self.previous, self.out)
			log("safe", f"restored the previous output {self.out} after an interrupted promotion")

	def _promote_file(self) -> None:
		"""Replace the file, then carry its sidecars (`NAME.settings.json`, `NAME.payload.json`, `NAME.rl-owned`) from the staging
		folder, so they always describe the image beside them. A known sidecar the new build did not write is removed, because it belongs
		to the old image."""
		assert self.stage is not None and self.path is not None
		os.replace(self.path, self.out)
		carried = sorted(path for path in self.stage.iterdir())
		for suffix in SIDECAR_SUFFIXES:
			if self.stage / (self.out.name + suffix) not in carried:
				self.out.with_name(self.out.name + suffix).unlink(missing_ok=True)
		for path in carried:
			os.replace(path, self.out.with_name(path.name))
		self.stage.rmdir()

	def promote(self) -> None:
		assert self.stage is not None and self.path is not None
		if self.kind == "file":
			self._promote_file()
			return
		had_previous = self.out.exists()
		if had_previous:
			os.rename(self.out, self.previous)
		try:
			os.rename(self.stage, self.out)
		except BaseException:
			if had_previous:
				os.rename(self.previous, self.out)
			raise
		if had_previous:
			shutil.rmtree(self.previous, ignore_errors=True)


def mark_owned_file(final: Path, work: Path, staging: Path) -> None:
	"""Write the sidecar that lets the next run replace `final` into its staging folder, so promotion carries it with the image. An
	image in `WORK/images` is owned already."""
	if _is_within(final.resolve(), (work / "images").resolve()):
		return
	(staging / (final.name + MARKER)).write_text("written by rl\n")
