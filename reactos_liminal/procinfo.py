# What the host says about a process, behind one small interface so identity checks can be tested with a fake. Reading is all it does
# except `signal`, which the machine code calls only for a process whose identity it has validated.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import os
import shutil
import subprocess
import time
from pathlib import Path


class ProcTable:
	"""The real /proc and `os.kill`. A pid that does not exist gives None; anything unreadable raises OSError."""

	def boot_id(self) -> str:
		return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

	def start_ticks(self, pid: int) -> int | None:
		"""The process's start time in clock ticks since boot (field 22 of /proc/PID/stat). The name field may hold spaces and
		brackets, so the fields are counted from the last closing bracket."""
		try:
			text = Path(f"/proc/{pid}/stat").read_text()
		except FileNotFoundError:
			return None
		fields = text[text.rindex(")") + 2 :].split()
		return int(fields[19])

	def command_line(self, pid: int) -> list[str] | None:
		try:
			raw = Path(f"/proc/{pid}/cmdline").read_bytes()
		except FileNotFoundError:
			return None
		return [part.decode(errors="replace") for part in raw.split(b"\0") if part]

	def started_at(self, pid: int) -> float | None:
		"""The process's start as seconds since the epoch, or None."""
		ticks = self.start_ticks(pid)
		if ticks is None:
			return None
		boot_time = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines() if line.startswith("btime "))
		return boot_time + ticks / os.sysconf("SC_CLK_TCK")

	def signal(self, pid: int, number: int) -> None:
		os.kill(pid, number)

	def launch(self, argv: list[str], stderr_path: Path):
		"""Start a foreground child in its own session (so its own process group), with output kept in `stderr_path`."""
		with open(stderr_path, "wb") as sink:
			return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True)

	def qemu_version(self, binary: str) -> str:
		"""The first line of `qemu -version`, or an empty string when it will not say."""
		try:
			done = subprocess.run([shutil.which(binary) or binary, "-version"], capture_output=True, text=True, timeout=20, check=False)
		except (OSError, subprocess.SubprocessError):
			return ""
		return (done.stdout.splitlines() or [""])[0].strip()


def describe_start(moment: float | None) -> str:
	return "an unknown time" if moment is None else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment))
