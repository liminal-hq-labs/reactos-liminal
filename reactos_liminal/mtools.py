# Read and write the FAT32 partition of a raw disk image with mtools, without mounting it.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import os
import re
import subprocess
from pathlib import Path

from .fatcheck import FatCheckError, check_not_running, validate_image
from .recipe import ISO_EPOCH

PARTITION_OFFSET = 1048576  # the install puts the one partition at 1 MiB


MUTATING_TOOLS = frozenset({"mcopy", "mmd", "mdel", "mdeltree", "mattrib", "mmove", "mren", "mlabel", "mformat"})


class MtoolsError(Exception):
	"""An mtools command that failed."""


class FatImage:
	"""The first partition of a raw disk image. Paths are inside the partition, with forward slashes: `ReactOS/system32/user32.dll`."""

	def __init__(self, image: Path, offset: int = PARTITION_OFFSET, epoch: int | None = None):
		self.image = Path(image)
		self.spec = f"{self.image}@@{offset}"
		self.offset = offset
		# mtools stamps every file and folder it writes with the host clock. `SOURCE_DATE_EPOCH` (read as UTC with `TZ`) makes it stamp
		# the recipe's epoch instead, so two builds write the same directory entries.
		self.epoch = epoch if epoch is not None else int(os.environ.get("SOURCE_DATE_EPOCH") or ISO_EPOCH)
		self.env = dict(os.environ, MTOOLS_SKIP_CHECK="1", SOURCE_DATE_EPOCH=str(self.epoch), TZ="UTC")
		self._validated = False

	def validate(self) -> None:
		"""Check the image and the partition offset against the MBR and the FAT32 geometry, once. `MTOOLS_SKIP_CHECK` only turns off
		mtools' own geometry comparison, which is why this runs first."""
		if self._validated:
			return
		try:
			validate_image(self.image, self.offset)
		except FatCheckError as error:
			raise MtoolsError(f"{self.image}: {error}") from error
		self._validated = True

	def run(self, tool: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
		self.validate()
		if tool in MUTATING_TOOLS:
			try:
				check_not_running(self.image)
			except FatCheckError as error:
				raise MtoolsError(f"{self.image}: {error}") from error
		# mtools asks its questions (a read-only file, a folder that exists) on /dev/tty, not on stdin, and the output is captured, so
		# from a shell it would wait for an answer nobody can see. A new session has no controlling terminal, so it cannot ask.
		size_before = self.image.stat().st_size
		done = subprocess.run(
			[tool, "-i", self.spec, *args],
			capture_output=True,
			stdin=subprocess.DEVNULL,
			start_new_session=True,
			env=self.env,
			check=False,
		)
		if tool in MUTATING_TOOLS and self.image.stat().st_size != size_before:
			raise MtoolsError(f"{tool} changed the size of {self.image} from {size_before} to {self.image.stat().st_size} bytes")
		if check and done.returncode != 0:
			message = (done.stderr or done.stdout).decode(errors="replace").strip()
			raise MtoolsError(f"{tool} {' '.join(args)}: {message}")
		return done

	def exists(self, path: str) -> bool:
		return self.run("mdir", "-a", f"::/{path}", check=False).returncode == 0

	def list_files(self) -> list[str]:
		"""Every file on the partition, as paths with forward slashes and no leading slash."""
		listing = self.run("mdir", "-s", "-b", "::/").stdout.decode(errors="replace")
		return [line[3:] for line in listing.splitlines() if line.startswith("::/")]

	def read(self, path: str) -> bytes:
		return self.run("mtype", f"::/{path}").stdout

	def copy_out(self, path: str, destination: Path) -> None:
		self.run("mcopy", "-n", f"::/{path}", str(destination))

	def copy_in(self, source: Path, path: str) -> None:
		self.run("mcopy", "-o", str(source), f"::/{path}")

	def make_directory(self, path: str) -> None:
		self.run("mmd", f"::/{path}", check=False)  # an existing folder is fine

	def delete_file(self, path: str) -> bool:
		self.run("mattrib", "-r", "-h", "-s", f"::/{path}", check=False)  # a read-only file is refused, not removed
		return self.run("mdel", f"::/{path}", check=False).returncode == 0

	def delete_tree(self, path: str) -> bool:
		self.run("mattrib", "-/", "-r", "-h", "-s", f"::/{path}/*", check=False)
		self.run("mattrib", "-r", "-h", "-s", f"::/{path}", check=False)
		return self.run("mdeltree", f"::/{path}", check=False).returncode == 0

	def set_attributes(self, path: str, flags: str) -> None:
		"""`flags` as for mattrib, for example "-r -h -s" or "+h +s"."""
		self.run("mattrib", *flags.split(), f"::/{path}", check=False)

	def free_bytes(self) -> int:
		listing = self.run("mdir", "::/").stdout.decode(errors="replace")
		match = re.search(r"([\d ,.]+) bytes free", listing)
		if not match:
			raise MtoolsError("mdir did not report the free space")
		return int(re.sub(r"\D", "", match.group(1)))
