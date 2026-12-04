# Tests for who owns a private machine: identity checks before any signal, stop escalation, locks and QEMU path escaping. Every process
# is a fake; nothing here signals, starts or looks for a real process.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import json
import os
import signal
from pathlib import Path

import pytest

from reactos_liminal.vm import PrivateVm, VmError, VmIdentityError, VmSpec, VmStopError
from reactos_liminal.vmlock import LockBusyError, PathLock

BOOT = "boot-1"


class FakeChild:
	def __init__(self, pid):
		self.pid = pid
		self.returncode = None

	def poll(self):
		return self.returncode


class FakeHost:
	"""A process table and clock in one. `processes` maps pid to (start ticks, command line)."""

	def __init__(self, ignores=()):
		self.processes = {}
		self.sent = []
		self.ignores = set(ignores)  # signals the fake QEMU does not obey
		self.boot = BOOT
		self.unreadable = set()
		self.now = 0.0
		self.child = None
		self.exit_status = 0
		self.next_pid = 4000

	def boot_id(self):
		return self.boot

	def start_ticks(self, pid):
		if pid in self.unreadable:
			raise PermissionError(pid)
		return self.processes[pid][0] if pid in self.processes else None

	def command_line(self, pid):
		return self.processes[pid][1] if pid in self.processes else None

	def started_at(self, pid):
		return 1_700_000_000.0

	def signal(self, pid, number):
		self.sent.append((pid, number))
		if number not in self.ignores and pid in self.processes:
			self.die(pid, -number)

	def die(self, pid, status):
		self.processes.pop(pid, None)
		if self.child is not None and self.child.pid == pid:
			self.child.returncode = status

	def launch(self, argv, stderr_path):
		pid = self.next_pid
		self.next_pid += 1
		self.processes[pid] = (777, argv)
		self.child = FakeChild(pid)
		next(Path(part[5 : -len(",server,nowait")]) for part in argv if part.startswith("unix:")).touch()
		return self.child

	def qemu_version(self, binary):
		return "QEMU emulator version 9.9.9"

	def clock(self):
		return self.now

	def sleep(self, seconds):
		self.now += seconds


@pytest.fixture
def host():
	return FakeHost()


@pytest.fixture
def qemu(tmp_path, monkeypatch):
	binary = tmp_path / "bin" / "qemu-system-i386"
	binary.parent.mkdir()
	binary.write_text("")
	monkeypatch.setattr("reactos_liminal.vm.shutil.which", lambda name: str(binary))
	return binary


def machine(tmp_path, host, name="vm"):
	return PrivateVm(tmp_path / name, procs=host, clock=host.clock, sleep=host.sleep)


def started(tmp_path, host, qemu, name="vm", **spec):
	vm = machine(tmp_path, host, name)
	vm.start(VmSpec(disk=tmp_path / "d.img", accel="tcg", **spec))
	return vm


def quit_ignored(vm):
	vm.monitor = lambda commands, pause=0.15: ""


def test_start_records_identity_machine_and_version(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	meta = json.loads(vm.meta_path.read_text())
	assert meta["pid"] == vm.pid() == 4000 and meta["start_ticks"] == 777 and meta["boot_id"] == BOOT
	assert meta["marker"] == str(vm.socket_path)
	assert (meta["machine"], meta["cpu"]) == ("pc", "pentium3,vendor=GenuineIntel")
	assert meta["qemu_version"] == "QEMU emulator version 9.9.9"
	assert vm.running()


def test_a_stale_pid_with_a_different_start_time_is_never_signalled(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	host.processes[4000] = (999, ["bash", "-c", "something unrelated"])  # the pid was reused
	host.child.returncode = None
	assert not vm.running()
	vm.stop()
	assert host.sent == []
	assert vm.exit_record.reason == "gone"


def test_a_reused_pid_with_the_same_start_time_but_another_command_is_not_ours(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	host.processes[4000] = (777, ["sleep", "100"])
	assert vm.verdict() == "not-ours"
	vm.stop()
	assert host.sent == []


def test_a_reboot_of_the_host_makes_the_record_stale(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	host.boot = "boot-2"
	assert not vm.running()
	vm.stop()
	assert host.sent == []


def test_an_identity_that_cannot_be_checked_fails_safe(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	host.unreadable.add(4000)
	with pytest.raises(VmIdentityError):
		vm.running()
	with pytest.raises(VmIdentityError):
		vm.stop()
	assert host.sent == []


def test_a_machine_that_a_fresh_object_never_started_is_not_signalled(tmp_path, host):
	(tmp_path / "vm").mkdir()
	(tmp_path / "vm" / "vm.pid").write_text("4000")
	host.processes[4000] = (1, ["anything"])
	vm = machine(tmp_path, host)
	assert not vm.running()
	vm.stop()
	assert host.sent == []


def test_stop_asks_the_monitor_first(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	asked = []

	def monitor(commands, pause=0.15):
		asked.extend(commands)
		host.die(4000, 0)
		return ""

	vm.monitor = monitor
	vm.stop()
	assert asked == ["quit"] and host.sent == []
	assert vm.exit_record.reason == "stopped"


def test_stop_escalates_to_sigterm_then_sigkill(tmp_path, qemu):
	host = FakeHost(ignores={signal.SIGTERM})
	vm = started(tmp_path, host, qemu)
	quit_ignored(vm)
	vm.stop()
	assert host.sent == [(4000, signal.SIGTERM), (4000, signal.SIGKILL)]
	assert vm.exit_record.reason == "stopped"


def test_stop_fails_loudly_when_the_process_will_not_die(tmp_path, qemu):
	host = FakeHost(ignores={signal.SIGTERM, signal.SIGKILL})
	vm = started(tmp_path, host, qemu)
	quit_ignored(vm)
	with pytest.raises(VmStopError, match="still alive"):
		vm.stop()
	assert [number for _, number in host.sent] == [signal.SIGTERM, signal.SIGKILL]
	assert vm.serial_path.parent.exists()  # logs and screenshots stay where they were


def test_a_pid_taken_over_during_the_wait_is_not_killed(tmp_path, qemu):
	host = FakeHost(ignores={signal.SIGTERM})
	vm = started(tmp_path, host, qemu)
	quit_ignored(vm)
	real_signal = host.signal

	def signal_then_swap(pid, number):
		real_signal(pid, number)
		host.processes[4000] = (4242, ["unrelated"])

	host.signal = signal_then_swap
	vm.stop()
	assert host.sent == [(4000, signal.SIGTERM)]  # SIGKILL was never sent to the new owner of the pid


def test_a_guest_shutdown_is_told_from_a_qemu_failure(tmp_path, host, qemu):
	vm = started(tmp_path, host, qemu)
	host.die(4000, 0)
	assert not vm.running()
	assert vm.exit_record.reason == "guest-shutdown-or-reboot" and not vm.exit_record.unexpected
	assert json.loads(vm.meta_path.read_text())["exit"] == {"status": 0, "reason": "guest-shutdown-or-reboot"}
	other = started(tmp_path, host, qemu, name="vm2")
	host.die(other.pid(), 1)
	assert not other.running()
	assert other.exit_record.reason == "qemu-error" and other.exit_record.unexpected
	third = started(tmp_path, host, qemu, name="vm3")
	host.die(third.pid(), -11)
	assert not third.running() and third.exit_record.reason == "killed-by-signal"
	fourth = started(tmp_path, host, qemu, name="vm4", allow_reboot=True)
	host.die(fourth.pid(), 0)
	assert not fourth.running() and fourth.exit_record.reason == "guest-shutdown"


def test_a_machine_that_dies_at_start_reports_why(tmp_path, host, qemu):
	vm = machine(tmp_path, host)
	original = host.launch

	def failing(argv, stderr_path):
		child = original(argv, stderr_path)
		stderr_path.write_text("qemu: could not open disk")
		host.die(child.pid, 1)
		return child

	host.launch = failing
	host.start_ticks = lambda pid: None
	with pytest.raises(VmError, match="could not open disk"):
		vm.start(VmSpec(disk=tmp_path / "d.img", accel="tcg"))


def test_fresh_runs_do_not_collide(tmp_path, host, qemu):
	base = machine(tmp_path, host, "build-vm")
	first, second = base.fresh_run(), base.fresh_run()
	assert first.directory != second.directory
	assert first.socket_path.parent != second.socket_path.parent
	for run in (first, second):
		assert run.directory.parent == base.directory
	first.start(VmSpec(disk=tmp_path / "d.img", accel="tcg"))
	second.start(VmSpec(disk=tmp_path / "d.img", accel="tcg"))
	assert first.pid() != second.pid() and first.running() and second.running()
	host.die(first.pid(), 0)
	assert not first.running() and second.running()


def test_a_fresh_run_directory_is_removed_only_when_it_has_ended(tmp_path, host, qemu):
	base = machine(tmp_path, host, "build-vm")
	run = base.fresh_run()
	run.start(VmSpec(disk=tmp_path / "d.img", accel="tcg"))
	with pytest.raises(VmError, match="still running"):
		run.discard()
	host.die(run.pid(), 0)
	run.discard()
	assert not run.directory.exists()
	with pytest.raises(VmError, match="not removed"):
		base.discard()


def test_commas_in_disk_paths_are_escaped(tmp_path):
	vm = PrivateVm(tmp_path / "vm")
	command = vm.command(VmSpec(disk=Path("/data/a,b.img"), cdrom=Path("/data/x,y,z.iso"), accel="kvm"))
	drives = [argument for argument in command if argument.startswith("file=")]
	assert drives[0].startswith("file=/data/a,,b.img,format=raw")
	assert drives[1].startswith("file=/data/x,,y,,z.iso,media=cdrom")


def test_spaces_stay_one_argument_and_commas_in_the_machine_directory_are_refused(tmp_path):
	spaced = PrivateVm(tmp_path / "my vm")
	command = spaced.command(VmSpec(disk=Path("/data/my disk.img"), accel="kvm"))
	assert "file=/data/my disk.img,format=raw,if=ide,index=0,cache=writeback" in command
	assert f"unix:{tmp_path / 'my vm' / 'mon.sock'},server,nowait" in command
	with pytest.raises(VmError, match="comma"):
		PrivateVm(tmp_path / "a,b").command(VmSpec(disk=Path("d.img"), accel="kvm"))
	with pytest.raises(VmError, match="control character"):
		PrivateVm(tmp_path / "vm").command(VmSpec(disk=Path("d\n.img"), accel="kvm"))


def test_the_machine_definition_is_unchanged(tmp_path):
	command = PrivateVm(tmp_path).command(VmSpec(disk=Path("d.img"), memory_mb=64, accel="kvm"))
	assert command[command.index("-machine") : command.index("-machine") + 5] == [
		"-machine",
		"pc",
		"-cpu",
		"pentium3,vendor=GenuineIntel",
		"-m",
	]


def test_a_second_holder_of_a_lock_is_refused_with_who_has_it(tmp_path, host):
	path = tmp_path / "locks" / "golden.lock"
	with PathLock(path, "rl install demo", procs=host):
		with pytest.raises(LockBusyError) as refused:
			PathLock(path, "rl install other").acquire()
		message = str(refused.value)
		assert (
			"golden.lock" in message and f"pid {os.getpid()}" in message and "started 2023-11-1" in message and "rl install demo" in message
		)
	with PathLock(path, "rl install other"):  # released, so free again
		pass


def test_two_locks_on_different_paths_do_not_collide(tmp_path):
	with PathLock(tmp_path / "a.lock", "a"), PathLock(tmp_path / "b.lock", "b"):
		pass


def test_a_second_install_in_one_work_directory_is_refused(fake_iso_recipe, tmp_path):
	from reactos_liminal.install import run_install

	recipe, _, _ = fake_iso_recipe
	work = tmp_path / "work"
	with PathLock(work / "locks" / "install.lock", "rl install first"), pytest.raises(LockBusyError, match="rl install first"):
		run_install(recipe, work)
