# An exclusive lock on a shared path (a disk, a cache folder), held by an open file description so it ends with the process. A lock
# file records who holds it, so a refusal can say so.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import fcntl
import json
import os
import time
from pathlib import Path

from .procinfo import ProcTable, describe_start
from .vm import VmError


class LockBusyError(VmError):
	"""Another process holds the lock."""


class PathLock:
	"""`with PathLock(path, "what it protects"):`. The lock file stays on disk; only the flock matters."""

	def __init__(self, path: Path, purpose: str, procs: ProcTable | None = None):
		self.path = Path(path)
		self.purpose = purpose
		self.procs = procs or ProcTable()
		self._handle = None

	def holder(self) -> dict:
		try:
			return json.loads(self.path.read_text())
		except (OSError, ValueError):
			return {}

	def acquire(self) -> "PathLock":
		self.path.parent.mkdir(parents=True, exist_ok=True)
		handle = open(self.path, "a+")  # noqa: SIM115 (held until release)
		try:
			fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
		except OSError as error:
			handle.close()
			held = self.holder()
			who = f"pid {held['pid']}, started {describe_start(held.get('started_at'))}, for {held.get('purpose', 'something')}"
			raise LockBusyError(f"{self.path} is in use by {who if 'pid' in held else 'another process'}") from error
		pid = os.getpid()
		handle.seek(0)
		handle.truncate()
		handle.write(json.dumps({"pid": pid, "started_at": self.procs.started_at(pid) or time.time(), "purpose": self.purpose}))
		handle.flush()
		self._handle = handle
		return self

	def release(self) -> None:
		if self._handle is not None:
			self._handle.close()  # closing drops the flock
			self._handle = None

	def __enter__(self) -> "PathLock":
		return self.acquire()

	def __exit__(self, *_exc) -> None:
		self.release()
