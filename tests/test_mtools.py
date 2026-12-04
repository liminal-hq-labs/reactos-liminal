# Tests for the FAT32 helper, on a tiny FAT image made in the test.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import os
import pty
import re
import shutil
import signal
import sys
import time
from pathlib import Path

import pytest

from reactos_liminal.mtools import MtoolsError

pytestmark = pytest.mark.skipif(shutil.which("mformat") is None, reason="needs mtools")


def test_copy_read_and_delete(fat, tmp_path):
	source = tmp_path / "a.txt"
	source.write_bytes(b"hello")
	fat.make_directory("ReactOS")
	fat.make_directory("ReactOS")  # again: fine
	fat.make_directory("ReactOS/sub")
	fat.copy_in(source, "ReactOS/sub/a.txt")
	assert fat.exists("ReactOS/sub/a.txt") and not fat.exists("ReactOS/nope.txt")
	assert fat.read("ReactOS/sub/a.txt") == b"hello"
	out = tmp_path / "out.txt"
	fat.copy_out("ReactOS/sub/a.txt", out)
	assert out.read_bytes() == b"hello"
	assert fat.delete_file("ReactOS/sub/a.txt") and not fat.delete_file("ReactOS/sub/a.txt")
	assert fat.delete_tree("ReactOS") and not fat.exists("ReactOS")


def test_free_space_grows_when_a_tree_is_deleted(fat, tmp_path):
	source = tmp_path / "big.bin"
	source.write_bytes(os.urandom(200_000))
	fat.make_directory("d")
	fat.copy_in(source, "d/big.bin")
	before = fat.free_bytes()
	fat.delete_tree("d")
	assert fat.free_bytes() >= before + 200_000


def test_a_failing_command_raises(fat):
	with pytest.raises(MtoolsError, match="mtype"):
		fat.read("missing.txt")


def test_read_only_files_and_trees_are_deleted_without_a_prompt(fat, tmp_path):
	source = tmp_path / "locked.sys"
	source.write_bytes(b"locked")
	fat.make_directory("drivers")
	fat.copy_in(source, "drivers/locked.sys")
	fat.copy_in(source, "drivers/other.sys")
	fat.set_attributes("drivers/locked.sys", "+r +h +s")
	fat.set_attributes("drivers/other.sys", "+r")
	assert fat.delete_file("drivers/locked.sys")
	assert fat.delete_tree("drivers") and not fat.exists("drivers")


def test_a_controlling_terminal_that_never_answers_cannot_hang_mtools(fat, tmp_path):
	"""Run with a real controlling terminal and nobody typing: mtools asks on /dev/tty about a read-only file and about a folder
	that already exists, and used to wait for an answer forever."""
	source = tmp_path / "locked.sys"
	source.write_bytes(b"locked")
	fat.make_directory("ReactOS")
	fat.copy_in(source, "locked.sys")
	fat.set_attributes("locked.sys", "+r")
	script = (
		"import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from reactos_liminal.mtools import FatImage; "
		"disk = FatImage(Path(sys.argv[2])); disk.make_directory('ReactOS'); "
		"sys.exit(0 if disk.delete_file('locked.sys') else 1)"
	)
	repository = str(Path(__file__).resolve().parent.parent)
	child_pid, master_fd = pty.fork()
	if child_pid == 0:
		os.execv(sys.executable, [sys.executable, "-I", "-c", script, repository, str(fat.image)])
	status = None
	try:
		for _ in range(300):
			finished_pid, status = os.waitpid(child_pid, os.WNOHANG)
			if finished_pid:
				break
			time.sleep(0.1)
		else:
			os.kill(child_pid, signal.SIGKILL)
			os.waitpid(child_pid, 0)
			pytest.fail("mtools waited for an answer on the terminal")
	finally:
		os.close(master_fd)
	assert os.waitstatus_to_exitcode(status) == 0 and not fat.exists("locked.sys")


def test_files_and_folders_carry_the_epoch_not_the_host_clock(fat, tmp_path):
	source = tmp_path / "a.txt"
	source.write_bytes(b"hello")
	fat.make_directory("Sub")
	fat.copy_in(source, "Sub/a.txt")
	fat.copy_in(source, "Sub/a.txt")  # `mcopy -o` over an existing file stamps it again
	listing = fat.run("mdir", "-a", "::/Sub").stdout.decode()
	# 1756425600 is 2025-08-29 00:00 UTC; the `.` and `..` entries of the new folder carry it too
	assert len(re.findall(r"2025-08-29\s+0:00", listing)) == 3
	assert str(fat.epoch) == fat.env["SOURCE_DATE_EPOCH"] and fat.env["TZ"] == "UTC"


def test_an_explicit_epoch_wins(tmp_path):
	from tests.conftest import make_fat_image

	disk = make_fat_image(tmp_path / "disk.img")
	other = type(disk)(disk.image, epoch=1_000_000_000)
	other.make_directory("Old")
	assert "2001-09-09" in other.run("mdir", "::/").stdout.decode()
