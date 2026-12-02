# Tests for the checks that run before anything writes to a disk image, on small synthetic FAT images made in the test.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import fcntl
import os
import shutil
import struct
import subprocess
import sys

import pytest
from conftest import write_mbr

from reactos_liminal.fatcheck import FatCheckError, validate_image
from reactos_liminal.mtools import PARTITION_OFFSET, FatImage, MtoolsError
from reactos_liminal.zerofree import ZeroFreeError, zero_free_clusters

pytestmark = pytest.mark.skipif(shutil.which("mformat") is None, reason="needs mtools")

BOOT = PARTITION_OFFSET


def poke(image, position, data):
	with open(image, "r+b") as disk:
		disk.seek(position)
		disk.write(data)


def peek(image, position, length):
	with open(image, "rb") as disk:
		disk.seek(position)
		return disk.read(length)


def geometry(image):
	"""(bytes per sector, reserved sectors, sectors per FAT) of the image's boot sector."""
	boot = peek(image, BOOT, 512)
	return struct.unpack_from("<H", boot, 11)[0], struct.unpack_from("<H", boot, 14)[0], struct.unpack_from("<I", boot, 36)[0]


def fat_entry_position(image, fat_index, cluster):
	bytes_per_sector, reserved, sectors_per_fat = geometry(image)
	return BOOT + (reserved + fat_index * sectors_per_fat) * bytes_per_sector + cluster * 4


def refused_without_a_write(fat, rule, partition_offset=PARTITION_OFFSET):
	before = fat.image.read_bytes()
	with pytest.raises(ZeroFreeError, match=rule):
		zero_free_clusters(fat.image, partition_offset)
	assert fat.image.read_bytes() == before


def test_a_good_image_zeroes_the_same_free_clusters_and_keeps_every_file(fat, tmp_path):
	contents = {"a.bin": os.urandom(30_000), "b.bin": os.urandom(70_000), "gone.bin": b"DELETED" * 9000}
	for name, content in contents.items():
		source = tmp_path / name
		source.write_bytes(content)
		fat.copy_in(source, name)
	fat.delete_file("gone.bin")
	bytes_per_sector, reserved, sectors_per_fat = geometry(fat.image)
	fat_before = peek(fat.image, BOOT + reserved * bytes_per_sector, sectors_per_fat * bytes_per_sector)
	size_before = fat.image.stat().st_size
	result = zero_free_clusters(fat.image)
	assert result.zeroed_clusters > 0
	assert b"DELETED" not in fat.image.read_bytes()
	assert fat.read("a.bin") == contents["a.bin"] and fat.read("b.bin") == contents["b.bin"]
	assert peek(fat.image, BOOT + reserved * bytes_per_sector, sectors_per_fat * bytes_per_sector) == fat_before
	assert fat.image.stat().st_size == size_before
	assert zero_free_clusters(fat.image).zeroed_clusters == 0


def test_a_good_image_validates_with_its_geometry(fat):
	volume = validate_image(fat.image, PARTITION_OFFSET)
	assert volume.mirrored and volume.active_fat == 0 and volume.fat_count == 2
	assert volume.cluster_bytes == volume.sectors_per_cluster * volume.bytes_per_sector


def test_contradictory_fat_mirrors_are_refused_before_any_write(fat):
	poke(fat.image, fat_entry_position(fat.image, 1, 9), struct.pack("<I", 0x0FFFFFFF))
	refused_without_a_write(fat, "FAT mirror")
	with pytest.raises(MtoolsError, match="FAT mirror"):
		fat.make_directory("x")


def test_only_the_active_fat_decides_what_is_free(fat):
	cluster = 10
	position = fat.image.stat().st_size - 4096
	assert position > PARTITION_OFFSET
	bytes_per_sector, reserved, sectors_per_fat = geometry(fat.image)
	sectors_per_cluster = peek(fat.image, BOOT, 512)[13]
	first_data = reserved + 2 * sectors_per_fat
	cluster_position = BOOT + (first_data + (cluster - 2) * sectors_per_cluster) * bytes_per_sector
	poke(fat.image, cluster_position, b"KEEP-ME")
	poke(fat.image, fat_entry_position(fat.image, 1, cluster), struct.pack("<I", 0x0FFFFFFF))
	poke(fat.image, BOOT + 40, struct.pack("<H", 0x81))  # mirroring off, FAT 1 active
	zero_free_clusters(fat.image)
	assert peek(fat.image, cluster_position, 7) == b"KEEP-ME"  # FAT 0 calls it free; FAT 1, the active one, does not
	poke(fat.image, BOOT + 40, struct.pack("<H", 0x00))  # mirroring on: the two FATs now contradict
	refused_without_a_write(fat, "FAT mirror")


def test_an_active_fat_that_does_not_exist_is_refused(fat):
	poke(fat.image, BOOT + 40, struct.pack("<H", 0x85))
	refused_without_a_write(fat, "active FAT")


@pytest.mark.parametrize(
	("field", "position", "pack", "value", "rule"),
	[
		("bytes per sector", 11, "<H", 3000, "bytes per sector"),
		("sectors per cluster", 13, "<B", 3, "sectors per cluster"),
		("reserved sectors", 14, "<H", 0, "reserved sectors"),
		("FAT count", 16, "<B", 0, "FAT count"),
		("FAT count high", 16, "<B", 5, "FAT count"),
		("sectors per FAT", 36, "<I", 0, "not FAT32"),
		("total sectors", 19, "<H", 65535, "total sectors"),
		("root cluster", 44, "<I", 0x0FFFFF00, "root cluster"),
		("root cluster low", 44, "<I", 1, "root cluster"),
		("sectors per FAT huge", 36, "<I", 1 << 30, "FAT geometry"),
	],
)
def test_out_of_range_geometry_is_refused_before_any_write(fat, field, position, pack, value, rule):
	poke(fat.image, BOOT + position, struct.pack(pack, value))
	refused_without_a_write(fat, rule)


def test_a_chain_that_leaves_the_data_area_is_refused(fat):
	for index in (0, 1):
		poke(fat.image, fat_entry_position(fat.image, index, 12), struct.pack("<I", 0x0FFFF000))
	refused_without_a_write(fat, "cluster chain")


def test_a_free_root_cluster_is_refused(fat):
	root = struct.unpack_from("<I", peek(fat.image, BOOT, 512), 44)[0]
	for index in (0, 1):
		poke(fat.image, fat_entry_position(fat.image, index, root), struct.pack("<I", 0))
	refused_without_a_write(fat, "root cluster")


def test_a_free_count_larger_than_the_volume_is_refused(fat):
	fsinfo_sector = struct.unpack_from("<H", peek(fat.image, BOOT, 512), 48)[0]
	assert fsinfo_sector
	poke(fat.image, BOOT + fsinfo_sector * 512 + 488, struct.pack("<I", 0x7FFFFFFF))
	refused_without_a_write(fat, "free count")


def test_a_fat_too_small_for_the_clusters_is_refused(fat):
	poke(fat.image, BOOT + 36, struct.pack("<I", 1))
	refused_without_a_write(fat, "FAT capacity")


def test_a_partition_start_that_is_not_the_mbrs_is_refused(fat):
	refused_without_a_write(fat, "partition start", PARTITION_OFFSET + 512)
	with pytest.raises(MtoolsError, match="partition start"):
		FatImage(fat.image, PARTITION_OFFSET + 4096).make_directory("x")
	assert not fat.exists("x")


def test_a_disk_without_a_partition_table_is_unsupported(tmp_path):
	path = tmp_path / "blank.img"
	path.write_bytes(bytes(PARTITION_OFFSET + 4096))
	with pytest.raises(ZeroFreeError, match="unsupported image"):
		zero_free_clusters(path)


def test_a_partition_that_runs_past_the_end_of_the_file_is_refused(fat):
	fat.image.write_bytes(fat.image.read_bytes()[: PARTITION_OFFSET + 1024 * 1024])
	refused_without_a_write(fat, "partition bounds")


def test_a_file_cut_inside_the_mbr_is_refused(tmp_path):
	path = tmp_path / "short.img"
	path.write_bytes(b"\x55\xaa")
	with pytest.raises(ZeroFreeError, match="unsupported image"):
		zero_free_clusters(path)


def test_a_missing_file_is_unsupported(tmp_path):
	with pytest.raises(ZeroFreeError, match="unsupported image"):
		zero_free_clusters(tmp_path / "none.img")


def test_overlapping_partitions_are_refused(fat):
	entry = struct.pack("<B3xB3xII", 0, 0x0C, PARTITION_OFFSET // 512 + 8, 100)
	poke(fat.image, 446 + 16, entry)
	refused_without_a_write(fat, "overlap")


def test_a_partition_that_is_not_fat32_is_refused(tmp_path):
	path = tmp_path / "fat16.img"
	with open(path, "wb") as blank:
		blank.truncate(PARTITION_OFFSET + 16 * 1024 * 1024)
	env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
	subprocess.run(["mformat", "-i", f"{path}@@{PARTITION_OFFSET}", "-T", str(16 * 2048), "-h", "1", "-s", "1", "::"], check=True, env=env)
	write_mbr(path)
	with pytest.raises(ZeroFreeError, match="not FAT32"):
		zero_free_clusters(path)
	write_mbr(path, kind=0x07)
	with pytest.raises(ZeroFreeError, match="not FAT32"):
		zero_free_clusters(path)


def test_the_partition_type_must_be_fat32(fat):
	write_mbr(fat.image, kind=0x83)
	refused_without_a_write(fat, "not FAT32")


def test_mtools_runs_after_validation_and_keeps_the_size(fat, tmp_path):
	source = tmp_path / "a.txt"
	source.write_bytes(b"hello")
	size = fat.image.stat().st_size
	fat.copy_in(source, "a.txt")
	assert fat.read("a.txt") == b"hello" and fat.image.stat().st_size == size


def test_a_locked_image_is_refused(fat, tmp_path):
	source = tmp_path / "a.txt"
	source.write_bytes(b"hello")
	with open(fat.image, "r+b") as holder:
		fcntl.fcntl(holder.fileno(), fcntl.F_OFD_SETLK, struct.pack("hhqqi4x", fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0))
		refused_without_a_write(fat, "image in use")
		with pytest.raises(FatCheckError, match="image in use"):
			validate_image(fat.image, PARTITION_OFFSET, write=True)
		with pytest.raises(MtoolsError, match="image in use"):
			fat.copy_in(source, "a.txt")
	zero_free_clusters(fat.image)  # the lock went with the file


def test_an_image_a_machine_is_running_is_refused(fat, tmp_path):
	source = tmp_path / "a.txt"
	source.write_bytes(b"hello")
	machine = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(fat.image)])
	try:
		(fat.image.parent / "vm.pid").write_text(str(machine.pid))
		before = fat.image.read_bytes()
		with pytest.raises(ZeroFreeError, match="image in use"):
			zero_free_clusters(fat.image)
		with pytest.raises(MtoolsError, match="image in use"):
			fat.copy_in(source, "a.txt")
		assert fat.image.read_bytes() == before
	finally:
		machine.terminate()
		machine.wait()
	zero_free_clusters(fat.image)  # a dead pid is not a running machine


def test_a_machine_on_another_image_does_not_block_this_one(fat):
	machine = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "/elsewhere/other.img"])
	try:
		(fat.image.parent / "vm.pid").write_text(str(machine.pid))
		zero_free_clusters(fat.image)
	finally:
		machine.terminate()
		machine.wait()
