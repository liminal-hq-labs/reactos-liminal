# The parity check end to end, in QEMU: an install from the unattended install CD against the `rl image` disk of the same recipe.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
# Skipped unless asked for (pytest -m qemu) with RL_TEST_WORK naming a work directory that already holds the recipe's `rl image` disk
# and its payload manifest. The flow, as run for real on 2026-12-03:
#
#   1. `rl iso --install-cd` makes the install CD from the recipe (WORK/iso/NAME-install-cd.iso).
#   2. QEMU boots an empty disk from it. Text-mode Setup and GUI Setup run unattended, each ending in a restart.
#   3. The first boot logs on by itself, the RunOnce entry starts `AGSETUP.CMD`, which writes `C:\Afterglow\agsetup.log`, then
#      `C:\Afterglow\agsetup.done` (the nonce, when every action reported 0), and restarts the machine.
#   4. The guest's restart ends QEMU (`-no-reboot`). The disk is read with mtools: the done file must hold the build's nonce.
#   5. `rl compare WORK/images/NAME.img INSTALLED.img --manifest NAME.img.payload.json --report REPORT.json` must exit 0.
import os
import re
import shutil
from pathlib import Path

import pytest

from reactos_liminal import vm as vm_module
from reactos_liminal.cli import main
from reactos_liminal.mtools import FatImage
from reactos_liminal.recipe import load

REPO = Path(__file__).resolve().parent.parent
WORK = os.environ.get("RL_TEST_WORK")
STAGE_TIMEOUT = 1800  # seconds per stage; each takes about a minute with KVM

pytestmark = [
	pytest.mark.qemu,
	pytest.mark.skipif(shutil.which("qemu-system-i386") is None, reason="needs QEMU"),
]


def test_an_installed_disk_matches_the_rl_image_disk(tmp_path):
	if not WORK:
		pytest.skip("needs RL_TEST_WORK, a work folder that holds the recipe's `rl image` disk")
	recipe = load(REPO / "recipes" / "afterglow.toml")
	work = Path(WORK)
	reference = work / "images" / f"{recipe.name}.img"
	manifest = reference.with_name(reference.name + ".payload.json")
	assert reference.is_file() and manifest.is_file(), "run `rl image` for the recipe in RL_TEST_WORK first"
	assert main(["iso", str(REPO / "recipes" / "afterglow.toml"), "--install-cd", "--work", str(work)]) == 0
	install_cd = work / "iso" / f"{recipe.name}-install-cd.iso"
	installed = work / "images" / f"{recipe.name}-installed.img"
	machine = vm_module.PrivateVm(tmp_path / "vm")
	machine.directory.mkdir(parents=True, exist_ok=True)
	with installed.open("wb") as blank:
		blank.truncate(reference.stat().st_size)
	installed.with_name(installed.name + ".rl-owned").write_text("written by rl\n")
	# Each stage ends when the guest restarts itself (`allow_reboot` is off). The VM is started and stopped through its own monitor
	# and pid, never by name. Stage 1 is text-mode Setup from the CD, stage 2 GUI Setup from the disk, stage 3 the first logon.
	for boot_order in ("d", "c", "c"):
		machine.start(vm_module.VmSpec(disk=installed, cdrom=install_cd, boot_order=boot_order))
		if not machine.wait_exit(STAGE_TIMEOUT):
			machine.stop()
			pytest.fail(f"the guest did not restart within {STAGE_TIMEOUT} seconds (boot order {boot_order})")
	disk = FatImage(installed)
	log = disk.read("Afterglow/agsetup.log").decode("ascii", errors="replace")
	nonce = re.search(r"agsetup: start ([0-9a-f]+)", log)
	assert nonce, f"the first-logon script did not start:\n{log}"
	assert disk.read("Afterglow/agsetup.done").decode("ascii").split() == [nonce.group(1)], f"no clean first-logon run:\n{log}"
	report = tmp_path / "parity.json"
	arguments = ["compare", str(reference), str(installed), "--manifest", str(manifest), "--report", str(report), "--work", str(work)]
	assert main(arguments) == 0, report.read_text() if report.exists() else "no report"
