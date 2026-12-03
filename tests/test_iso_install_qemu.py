# The parity check end to end, in QEMU: an install from the unattended install CD against the `rl image` disk of the same recipe.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Skipped unless asked for (pytest -m qemu) with RL_TEST_ISO naming the official ISO and RL_TEST_WORK a work directory that already
# holds the recipe's `rl image` disk. It also skips, with a stated reason, until the two steps it needs exist: `rl iso --install-cd`
# (the install CD that carries the unattended answers) and the first-logon step that writes the `agsetup: done` marker to the serial
# port. The flow, once both are there:
#
#   1. `rl iso --install-cd` makes the install CD from the recipe (WORK/iso/NAME-install.iso).
#   2. QEMU boots an empty disk from it, with a serial file. Text-mode Setup and GUI Setup run unattended, each ending in a restart.
#   3. The first logon runs the settings step, which writes `agsetup: done` to the serial port and restarts the machine.
#   4. When the marker and the restart have been seen, QEMU is stopped through its own monitor and the disk is kept.
#   5. `rl compare WORK/images/NAME.img INSTALLED.img --manifest NAME.payload.json --report REPORT.json` must exit 0.
import inspect
import os
import shutil
from pathlib import Path

import pytest

from reactos_liminal import iso as iso_module
from reactos_liminal import vm as vm_module
from reactos_liminal.cli import main
from reactos_liminal.recipe import load

REPO = Path(__file__).resolve().parent.parent
ISO = os.environ.get("RL_TEST_ISO")
WORK = os.environ.get("RL_TEST_WORK")
DONE_MARKER = "agsetup: done"
FIRST_LOGON_TIMEOUT = 3600  # seconds per stage; the whole install and first logon take about 25 minutes with KVM

pytestmark = [
	pytest.mark.qemu,
	pytest.mark.skipif(shutil.which("qemu-system-i386") is None, reason="needs QEMU"),
]


def install_cd_supported() -> bool:
	"""`rl iso --install-cd` exists once `build_iso` takes it as an argument."""
	return "install_cd" in inspect.signature(iso_module.build_iso).parameters


def first_logon_supported() -> bool:
	"""The first-logon step exists once the disc tree carries its marker."""
	return DONE_MARKER in (REPO / "docs" / "iso.md").read_text() and hasattr(iso_module, "FIRST_LOGON_MARKER")


def test_an_installed_disk_matches_the_rl_image_disk(tmp_path):
	if not install_cd_supported():
		pytest.skip("`rl iso --install-cd` does not exist yet (WP-ISO-3)")
	if not first_logon_supported():
		pytest.skip("the first-logon step and its `agsetup: done` marker do not exist yet (WP-ISO-4)")
	if not ISO or not WORK:
		pytest.skip("needs RL_TEST_ISO and RL_TEST_WORK")
	recipe = load(REPO / "recipes" / "afterglow.toml")
	work = Path(WORK)
	reference = work / "images" / f"{recipe.name}.img"
	assert reference.is_file(), "run `rl image` for the recipe in RL_TEST_WORK first"
	assert main(["iso", str(REPO / "recipes" / "afterglow.toml"), "--install-cd", "--work", str(work)]) == 0
	install_cd = work / "iso" / f"{recipe.name}-install.iso"
	installed = work / "images" / f"{recipe.name}-installed.img"
	machine = vm_module.PrivateVm(tmp_path / "vm")
	machine.directory.mkdir(parents=True, exist_ok=True)
	installed.parent.mkdir(parents=True, exist_ok=True)
	with installed.open("wb") as blank:
		blank.truncate(reference.stat().st_size)
	installed.with_name(installed.name + ".rl-owned").write_text("written by rl\n")
	# Each stage ends when the guest restarts itself (`allow_reboot` is off). The VM is started and stopped through its own monitor
	# and pid, never by name. Stage 1 is text-mode Setup from the CD, stage 2 GUI Setup from the disk, stage 3 the first logon.
	for boot_order in ("d", "c", "c"):
		machine.start(vm_module.VmSpec(disk=installed, cdrom=install_cd, boot_order=boot_order))
		if not machine.wait_exit(FIRST_LOGON_TIMEOUT):
			machine.stop()
			pytest.fail(f"the guest did not restart within {FIRST_LOGON_TIMEOUT} seconds (boot order {boot_order})")
	assert DONE_MARKER in machine.serial_path.read_text(errors="replace"), f"no `{DONE_MARKER}` on the serial port"
	report = tmp_path / "parity.json"
	manifest = work / "images" / f"{recipe.name}.payload.json"
	arguments = ["compare", str(reference), str(installed), "--report", str(report), "--work", str(work)]
	if manifest.is_file():
		arguments += ["--manifest", str(manifest)]
	assert main(arguments) == 0, report.read_text() if report.exists() else "no report"
