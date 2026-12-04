# A private QEMU machine: its own monitor socket, metadata, log and serial file in its own directory, a foreground child of this process
# in its own process group. It is stopped through its monitor or, once its identity (pid, start time, boot id and its own socket path
# on the command line) is confirmed, by signal; never by a process name. Screenshots come from the monitor's `screendump`.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import contextlib
import json
import os
import secrets
import shutil
import signal
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .log import log
from .ppm import ppm_to_png
from .procinfo import ProcTable

# Characters the monitor's `sendkey` names differently from the character itself.
KEY_NAMES = {
	" ": "spc",
	"\\": "backslash",
	".": "dot",
	":": "shift-semicolon",
	"/": "slash",
	"-": "minus",
	"_": "shift-minus",
	",": "comma",
	">": "shift-dot",
	"&": "shift-7",
	'"': "shift-apostrophe",
	"=": "equal",
	"(": "shift-9",
	")": "shift-0",
	"%": "shift-5",
	";": "semicolon",
}


# The machine definition, recorded in each VM's metadata beside the QEMU version.
MACHINE = "pc"
# The vendor is pinned because under KVM `pentium3` keeps the host's CPUID vendor: a golden disk installed on an AMD runner then sees an
# Intel runner's CPU as new hardware, installs it and grows the SYSTEM hive. A Pentium III is Intel, so every host reports the same.
CPU = "pentium3,vendor=GenuineIntel"

# What a recorded process turned out to be.
OURS, GONE, NOT_OURS, UNKNOWN = "ours", "gone", "not-ours", "unknown"


class VmError(Exception):
	"""The machine did not start, did not answer or did not stop."""


class VmStopError(VmError):
	"""The machine was still alive after the monitor, SIGTERM and SIGKILL, or could not be stopped safely."""


class VmIdentityError(VmError):
	"""A process is recorded as this machine but the host will not confirm it, so nothing was signalled."""


@dataclass
class ExitRecord:
	"""How the machine ended. A guest's own shutdown and, with the machine's `-no-reboot`, its restart both end QEMU with status 0."""

	status: int | None
	reason: str  # guest-shutdown, guest-shutdown-or-reboot, stopped, qemu-error, killed-by-signal, gone

	@property
	def unexpected(self) -> bool:
		return self.reason in ("qemu-error", "killed-by-signal")


def option_path(path: Path) -> str:
	"""A path as a QEMU option value: a comma is the option separator and `,,` is its escape. Spaces need nothing, since the command
	is an argument list and never passes through a shell."""
	return reject_control(str(path)).replace(",", ",,")


def plain_path(label: str, path: Path) -> str:
	"""A path QEMU reads whole from a legacy option (monitor, serial) where escaping is not dependable: a comma is refused."""
	text = reject_control(str(path))
	if "," in text:
		raise VmError(f"the {label} path contains a comma, which QEMU reads as an option separator: {path}")
	return text


def reject_control(text: str) -> str:
	if any(ord(character) < 32 for character in text):
		raise VmError(f"a path with a control character cannot go on a QEMU command line: {text!r}")
	return text


def default_accel() -> str:
	return "kvm" if os.access("/dev/kvm", os.W_OK) else "tcg,thread=multi"


def key_for(character: str) -> str:
	if character in KEY_NAMES:
		return KEY_NAMES[character]
	if character.isupper():
		return "shift-" + character.lower()
	return character


@dataclass
class VmSpec:
	"""What to run: one raw disk, an optional CD and how it boots."""

	disk: Path
	cdrom: Path | None = None
	boot_order: str | None = None  # "c" disk, "d" CD
	memory_mb: int = 768
	accel: str = ""
	disk_cache: str = "writeback"
	allow_reboot: bool = False  # False: a guest restart ends the run, which is how each install stage finishes


class PrivateVm:
	"""One QEMU process, kept in `directory`: mon.sock, vm.pid, vm.json (identity, machine, QEMU version, exit), vm.log, vm.err and
	serial.txt. Build and install runs take a directory of their own from `fresh_run()`, so two runs never share one."""

	def __init__(
		self,
		directory: Path,
		procs: ProcTable | None = None,
		clock: Callable[[], float] = time.monotonic,
		sleep: Callable[[float], None] = time.sleep,
	):
		self.directory = Path(directory)
		self.socket_path = self.directory / "mon.sock"
		self.pid_path = self.directory / "vm.pid"
		self.log_path = self.directory / "vm.log"
		self.error_path = self.directory / "vm.err"
		self.meta_path = self.directory / "vm.json"
		self.serial_path = self.directory / "serial.txt"
		self.executable = self.directory / "vmbox"
		self.procs = procs or ProcTable()
		self.clock = clock
		self.sleep = sleep
		self.exit_record: ExitRecord | None = None
		self._process = None
		self._requested = False
		self._fresh = False

	def fresh_run(self) -> "PrivateVm":
		"""A machine in a new, uniquely named sub-directory of this one (created on start)."""
		name = f"run-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{secrets.token_hex(3)}"
		run = PrivateVm(self.directory / name, self.procs, self.clock, self.sleep)
		run._fresh = True
		return run

	def discard(self) -> None:
		"""Remove a `fresh_run()` directory once its machine has ended. Anything else, or a machine still there, is refused."""
		if not self._fresh:
			raise VmError(f"{self.directory} was not made by fresh_run() and is not removed")
		if self.running():
			raise VmError(f"the machine in {self.directory} is still running")
		shutil.rmtree(self.directory, ignore_errors=True)

	def command(self, spec: VmSpec, qemu: str = "qemu-system-i386") -> list[str]:
		"""The full QEMU command line. A pure function, so a dry run can print it."""
		accel = spec.accel or default_accel()
		monitor = plain_path("monitor socket", self.socket_path)
		serial = plain_path("serial file", self.serial_path)
		argv = [
			str(self.executable) if self.executable.exists() else qemu,
			*["-accel", accel],
			*["-machine", MACHINE, "-cpu", CPU, "-m", str(spec.memory_mb)],
			*["-vga", "std", "-nic", "none", "-display", "none"],
			*["-drive", f"file={option_path(spec.disk)},format=raw,if=ide,index=0,cache={spec.disk_cache}"],
		]
		if spec.cdrom is not None:
			argv += ["-drive", f"file={option_path(spec.cdrom)},media=cdrom,readonly=on,index=2"]
		if spec.boot_order:
			argv += ["-boot", f"order={spec.boot_order}"]
		argv += [
			*["-monitor", f"unix:{monitor},server,nowait"],
			*["-pidfile", reject_control(str(self.pid_path)), "-D", reject_control(str(self.log_path))],
			*["-serial", f"file:{serial}"],
		]
		if not spec.allow_reboot:
			argv.append("-no-reboot")
		return argv

	def start(self, spec: VmSpec, qemu: str = "qemu-system-i386") -> int:
		"""Start the machine as a foreground child in its own process group and return its pid. The binary is reached through a link
		called `vmbox`, a name no tool that kills by process name will match. The pid, its start time, the boot id and the socket path
		the command line must carry are recorded in `vm.json`, which is what every later signal is checked against."""
		self.directory.mkdir(parents=True, exist_ok=True)
		if self.running():
			raise VmError(f"a machine is already running in {self.directory} (pid {self.pid()})")
		for stale in (self.socket_path, self.pid_path, self.serial_path, self.meta_path):
			stale.unlink(missing_ok=True)
		binary = shutil.which(qemu)
		if binary is None:
			raise VmError(f"{qemu} is not installed")
		self.executable.unlink(missing_ok=True)
		self.executable.symlink_to(binary)
		argv = self.command(spec, qemu)
		version = self.procs.qemu_version(binary)
		self.exit_record = None
		self._requested = False
		try:
			self._process = self.procs.launch(argv, self.error_path)
		except OSError as error:
			raise VmError(f"QEMU did not start: {error}") from error
		pid = self._process.pid
		ticks = self.procs.start_ticks(pid)
		if ticks is None:
			self._finish()
			raise VmError(f"QEMU did not start: {self._error_text()}")
		self.pid_path.write_text(f"{pid}\n")
		meta = {
			"pid": pid,
			"start_ticks": ticks,
			"boot_id": self.procs.boot_id(),
			"marker": str(self.socket_path),
			"directory": str(self.directory),
			"machine": MACHINE,
			"cpu": CPU,
			"accel": spec.accel or default_accel(),
			"allow_reboot": spec.allow_reboot,
			"qemu": binary,
			"qemu_version": version,
			"exit": None,
		}
		self.meta_path.write_text(json.dumps(meta, indent=2) + "\n")
		self._wait_for_monitor()
		return pid

	def _wait_for_monitor(self) -> None:
		deadline = self.clock() + 15
		while not self.socket_path.exists():
			if not self.running():
				raise VmError(f"QEMU did not start: {self._error_text()}")
			if self.clock() > deadline:
				self.stop()
				raise VmError("QEMU opened no monitor socket in 15 seconds")
			self.sleep(0.1)

	def _error_text(self) -> str:
		try:
			return self.error_path.read_text(errors="replace").strip() or "no output"
		except OSError:
			return "no output"

	def metadata(self) -> dict | None:
		try:
			return json.loads(self.meta_path.read_text())
		except (OSError, ValueError):
			return None

	def pid(self) -> int | None:
		meta = self.metadata()
		if meta is not None:
			return meta.get("pid")
		try:
			return int(self.pid_path.read_text())
		except (OSError, ValueError):
			return None

	def verdict(self) -> str:
		"""OURS (alive and confirmed), GONE (no such process), NOT_OURS (the pid now belongs to something else: a different start
		time, boot or command line) or UNKNOWN (the host will not say). Only OURS may be signalled."""
		meta = self.metadata()
		if meta is None:
			return GONE
		if self._process is not None and self._process.poll() is not None:
			return GONE
		pid = meta["pid"]
		try:
			ticks = self.procs.start_ticks(pid)
			if ticks is None:
				return GONE
			if ticks != meta["start_ticks"] or self.procs.boot_id() != meta["boot_id"]:
				return NOT_OURS
			command_line = self.procs.command_line(pid)
		except (OSError, ValueError, KeyError):
			return UNKNOWN
		if command_line is None:
			return GONE
		if not any(meta["marker"] in argument for argument in command_line):
			return NOT_OURS
		return OURS

	def running(self) -> bool:
		"""True only for a process confirmed as this machine. A recorded pid that now belongs to something else is not running and is
		never touched; one that cannot be confirmed raises."""
		verdict = self.verdict()
		if verdict == OURS:
			return True
		if verdict == UNKNOWN:
			raise VmIdentityError(f"pid {self.pid()} is recorded for the machine in {self.directory} but the host will not confirm it")
		self._finish(verdict)
		return False

	def _finish(self, verdict: str = GONE) -> None:
		"""Record how the machine ended, once."""
		if self.exit_record is not None:
			return
		status = self._process.poll() if self._process is not None else None
		if verdict == NOT_OURS:
			log("vm", f"pid {self.pid()} no longer belongs to the machine in {self.directory}; leaving it alone")
		meta = self.metadata() or {}
		if self._requested:
			reason = "stopped"
		elif status is None:
			reason = "gone"
		elif status == 0:
			reason = "guest-shutdown" if meta.get("allow_reboot") else "guest-shutdown-or-reboot"
		elif status < 0:
			reason = "killed-by-signal"
		else:
			reason = "qemu-error"
		self.exit_record = ExitRecord(status, reason)
		if meta:
			meta["exit"] = {"status": status, "reason": reason}
			self.meta_path.write_text(json.dumps(meta, indent=2) + "\n")

	def monitor(self, commands: list[str], pause: float = 0.15) -> str:
		"""Send monitor commands in order and return what the monitor printed."""
		connection = socket.socket(socket.AF_UNIX)
		connection.settimeout(0.3)
		try:
			connection.connect(str(self.socket_path))
		except OSError as error:
			raise VmError(f"cannot reach the monitor at {self.socket_path}: {error}") from error
		output = []
		try:
			with contextlib.suppress(OSError):
				output.append(connection.recv(4096).decode(errors="replace"))
			for command in commands:
				connection.sendall(command.encode() + b"\n")
				time.sleep(pause)
				with contextlib.suppress(OSError):
					output.append(connection.recv(65536).decode(errors="replace"))
		finally:
			connection.close()
		return "".join(output)

	def screenshot(self, destination: Path) -> bool:
		"""A PNG of the guest's screen from the monitor's screendump. False when the machine is not answering."""
		ppm_path = self.directory / "screen.ppm"
		ppm_path.unlink(missing_ok=True)
		try:
			self.monitor([f"screendump {ppm_path}"], pause=0.5)
			for _ in range(20):
				if ppm_path.exists() and ppm_path.stat().st_size > 0:
					break
				time.sleep(0.1)
			time.sleep(0.2)
			ppm_to_png(ppm_path, destination)
		except (VmError, ValueError, OSError):
			return False
		return True

	def type_text(self, text: str, key_pause: float = 0.12) -> None:
		"""Type a string one key at a time (a burst crashes the Run box)."""
		for character in text:
			self.monitor([f"sendkey {key_for(character)}"], pause=key_pause)

	def run_dialog(self, command: str) -> None:
		"""Win+R, the command, Enter."""
		self.monitor(["sendkey meta_l-r"])
		time.sleep(3.5)
		self.type_text(command)
		time.sleep(0.5)
		self.monitor(["sendkey ret"])

	def wait_exit(self, timeout: float) -> bool:
		"""Wait for the machine to end (the guest's own shutdown or restart, or a stop). False on timeout."""
		deadline = self.clock() + timeout
		while self.running():
			if self.clock() > deadline:
				return False
			self.sleep(1)
		return True

	def _signal(self, number: int) -> None:
		"""Signal the machine's own process, after confirming again that it is one. Never anything else."""
		verdict = self.verdict()
		if verdict == UNKNOWN:
			raise VmIdentityError(
				f"pid {self.pid()} is recorded for the machine in {self.directory} but the host will not confirm it; not signalled"
			)
		if verdict != OURS:
			return
		with contextlib.suppress(ProcessLookupError):
			self.procs.signal(self.pid(), number)

	def stop(self, grace: float = 10.0, term_grace: float = 10.0, kill_grace: float = 5.0) -> None:
		"""Quit through the monitor; then SIGTERM, then SIGKILL, each only to a process confirmed as this machine and each followed
		by a wait. Raises `VmStopError` if the machine is still alive at the end. Never by name."""
		if not self.running():
			return
		self._requested = True
		with contextlib.suppress(VmError):
			self.monitor(["quit"], pause=0.2)
		if self.wait_exit(grace):
			return
		for number, wait in ((signal.SIGTERM, term_grace), (signal.SIGKILL, kill_grace)):
			log(
				"vm", f"the machine in {self.directory} ignored the last request; sending {signal.Signals(number).name} to pid {self.pid()}"
			)
			self._signal(number)
			if self.wait_exit(wait):
				return
		raise VmStopError(f"the machine in {self.directory} (pid {self.pid()}) is still alive after quit, SIGTERM and SIGKILL")
