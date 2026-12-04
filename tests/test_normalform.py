# Tests for the normal form: the FAT walker, the in-place hive rewrite and the whole thing on a small FAT32 image made here.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import shutil
import struct

import pytest

from reactos_liminal.fatcheck import open_checked, read_fat
from reactos_liminal.fatwalk import read_entries, walk_directories
from reactos_liminal.hive import Hive
from reactos_liminal.hivenormal import HiveNormalError, checksum, filetime, normalise_hive
from reactos_liminal.mtools import FatImage
from reactos_liminal.normalform import NormalFormError, apply_normal_form, dos_date_and_time
from reactos_liminal.parts import PartsError, make_parts, read_parts
from tests.conftest import make_fat_image
from tests.hive_fixture import binary, build_hive, dword, key

EPOCH = 1756425600  # 2025-08-29 00:00:00 UTC
EARLIER = 1_000_000_000
HOST_FILETIME = filetime(1_700_000_000)
SID = "S-1-5-21-1-2-3-500"


def software_hive() -> bytearray:
	profile = key({"ProfileLoadTimeLow": dword(0x11111111), "ProfileLoadTimeHigh": dword(0x22222222)})
	never_loaded = key({"ProfileLoadTimeLow": dword(0), "ProfileLoadTimeHigh": dword(0)})
	list_key = key(children={SID: profile, "S-1-5-18": never_loaded})
	tree = {"Microsoft": key(children={"Windows NT": key(children={"CurrentVersion": key(children={"ProfileList": list_key})})})}
	return stained(build_hive(tree))


def sam_hive() -> bytearray:
	logged_on = bytes(8) + struct.pack("<Q", HOST_FILETIME) + bytes(64)
	never = bytes(80)
	users = key(children={"000001F4": key({"F": binary(logged_on)}), "000001F5": key({"F": binary(never)}), "Names": key()})
	return stained(build_hive({"SAM": key(children={"Domains": key(children={"Account": key(children={"Users": users})})})}))


def stained(hive: bytes) -> bytearray:
	"""The hive as a guest leaves it: a clock time in the base block and in every key, and junk in a free cell at the end of the bin."""
	data = bytearray(hive)
	struct.pack_into("<Q", data, 12, HOST_FILETIME)
	position = 0x1000 + 32
	while position < len(data):
		size = struct.unpack_from("<i", data, position)[0]
		if data[position + 4 : position + 6] == b"nk":
			struct.pack_into("<Q", data, position + 8, HOST_FILETIME)
		position += abs(size)
	data += struct.pack("<i", 64) + b"junk" * 15  # a free cell: a positive size
	struct.pack_into("<I", data, 0x1000 + 8, len(data) - 0x1000)
	struct.pack_into("<I", data, 0x28, len(data) - 0x1000)
	struct.pack_into("<I", data, 0x1FC, checksum(data))
	return data


def key_times(data: bytes) -> set[int]:
	times = set()
	position = 0x1000 + 32
	while position < len(data):
		size = struct.unpack_from("<i", data, position)[0]
		if size < 0 and data[position + 4 : position + 6] == b"nk":
			times.add(struct.unpack_from("<Q", data, position + 8)[0])
		position += abs(size)
	return times


def test_the_hive_normal_form_sets_times_zeroes_free_cells_and_fixes_the_checksum():
	data = software_hive()
	size = len(data)
	report = normalise_hive(data, EPOCH, "SOFTWARE", "SOFTWARE")
	assert len(data) == size
	assert key_times(data) == {filetime(EPOCH)} and report.keys_stamped >= 6
	assert struct.unpack_from("<Q", data, 12)[0] == filetime(EPOCH)
	assert report.free_cells_zeroed == 1 and b"junk" not in data
	assert struct.unpack_from("<I", data, 0x1FC)[0] == checksum(data)
	profile = Hive(bytes(data)).open_key(r"Microsoft\Windows NT\CurrentVersion\ProfileList\\" + SID)
	assert profile.value("ProfileLoadTimeLow").dword() == filetime(EPOCH) & 0xFFFFFFFF
	assert profile.value("ProfileLoadTimeHigh").dword() == filetime(EPOCH) >> 32
	assert report.profile_times == 1  # the profile that never loaded keeps its zeros


def test_the_hive_normal_form_is_idempotent_and_ignores_the_host_clock():
	first, second = software_hive(), software_hive()
	other = software_hive()
	for index in range(12, 20):  # the same hive, stamped at another time
		other[index] ^= 0x5A
	normalise_hive(first, EPOCH, "a", "SOFTWARE")
	normalise_hive(other, EPOCH, "b", "SOFTWARE")
	assert first == other
	again = bytearray(first)
	assert normalise_hive(again, EPOCH, "a", "SOFTWARE").free_cells_zeroed == 0 and again == first
	assert second != first


def test_sam_last_logon_is_set_only_for_an_account_that_has_one():
	data = sam_hive()
	report = normalise_hive(data, EPOCH, "SAM", "SAM")
	users = Hive(bytes(data)).open_key(r"SAM\Domains\Account\Users")
	logons = {user.name: struct.unpack_from("<Q", user.value("F").data, 8)[0] for user in users.subkeys() if user.value("F")}
	assert logons == {"000001F4": filetime(EPOCH), "000001F5": 0} and report.last_logons == 1


def test_a_dirty_or_broken_hive_is_refused_untouched_by_the_caller():
	dirty = software_hive()
	struct.pack_into("<I", dirty, 4, 7)
	with pytest.raises(HiveNormalError, match="dirty"):
		normalise_hive(dirty, EPOCH, "SYSTEM", "SYSTEM")
	torn = software_hive()
	struct.pack_into("<I", torn, 0x28, 10_000_000)
	with pytest.raises(HiveNormalError, match="bins end"):
		normalise_hive(torn, EPOCH, "SYSTEM", "SYSTEM")
	with pytest.raises(HiveNormalError, match="not a registry hive"):
		normalise_hive(bytearray(b"MZ" + bytes(8000)), EPOCH, "x", "")


def test_the_dos_date_of_the_epoch():
	date, time = dos_date_and_time(EPOCH)
	assert (date >> 9) + 1980 == 2025 and (date >> 5) & 15 == 8 and date & 31 == 29 and time == 0
	with pytest.raises(NormalFormError):
		dos_date_and_time(100)


def build_image(tmp_path, name="disk.img", host_epoch=EARLIER):
	"""A FAT32 image written by a 'build' at a host time, with a hive of each kind, a deleted file and a nested folder."""
	disk = make_fat_image(tmp_path / name, megabytes=40)
	with open(disk.image, "r+b") as raw:  # mformat picks the volume serial from the clock; an install's golden disk fixes it
		for sector in (0, 6):  # the boot sector and its backup
			raw.seek(1048576 + sector * 512 + 67)
			raw.write(b"\x21\xf3\x3c\xd0")
	fat = FatImage(disk.image, epoch=host_epoch)
	for name, data in {"SOFTWARE": software_hive(), "SAM": sam_hive(), "notahive.txt": bytearray(b"hello")}.items():
		source = tmp_path / name
		source.write_bytes(bytes(data))
		fat.make_directory("ReactOS")
		fat.make_directory("ReactOS/system32")
		fat.make_directory("ReactOS/system32/config")
		fat.copy_in(source, f"ReactOS/system32/config/{name}")
	(tmp_path / "long.txt").write_bytes(b"long")
	fat.copy_in(tmp_path / "long.txt", "ReactOS/system32/config/A Longer Name.txt")
	scratch = tmp_path / "PAGEFILE.SYS"
	scratch.write_bytes(b"x" * 5000)
	fat.copy_in(scratch, "PAGEFILE.SYS")
	assert fat.delete_file("PAGEFILE.SYS")
	return fat


@pytest.fixture
def built_image(tmp_path):
	return build_image(tmp_path)


def directory_times(image):
	"""Every live entry's (create, access, modify) fields and every deleted slot's bytes, by path."""
	found = {}
	with open_checked(image, 1048576, write=False) as (disk, volume):
		fat = read_fat(disk, volume)
		for directory in walk_directories(disk, volume, fat):
			for entry in read_entries(directory.data):
				raw = bytes(directory.data[entry.offset : entry.offset + 32])
				if entry.deleted:
					found[f"{directory.path}/<deleted {entry.offset}>".lstrip("/")] = raw
				elif not entry.is_long_name_part and not entry.is_label:
					found[f"{directory.path}/{entry.name}".lstrip("/")] = (raw[13:20], raw[22:26])
	return found


def test_the_walker_sees_long_names_and_folders(built_image):
	times = directory_times(built_image.image)
	assert "ReactOS/SYSTEM32/CONFIG/SOFTWARE" in times and "ReactOS/SYSTEM32/CONFIG/." in times
	assert "ReactOS/SYSTEM32/CONFIG/A Longer Name.txt" in times


def test_the_normal_form_stamps_every_entry_blanks_deleted_ones_and_normalises_hives(built_image):
	before = directory_times(built_image.image)
	assert any("<deleted" in path for path in before)
	report = apply_normal_form(built_image.image, EPOCH)
	after = directory_times(built_image.image)
	date, time = dos_date_and_time(EPOCH)
	expected = (struct.pack("<BHHH", 0, time, date, date), struct.pack("<HH", time, date))
	live = {path: value for path, value in after.items() if "<deleted" not in path}
	assert live and all(value == expected for value in live.values())
	assert all(value == bytes([0xE5]) + bytes(31) for path, value in after.items() if "<deleted" in path)
	assert report.deleted_entries_blanked == 1 and report.hives == 2 and report.entries_stamped > 0
	software = built_image.read("ReactOS/system32/config/SOFTWARE")
	assert key_times(software) == {filetime(EPOCH)} and b"junk" not in software
	assert built_image.read("ReactOS/system32/config/notahive.txt") == b"hello"
	assert built_image.exists("ReactOS/system32/config/SAM")


def test_the_normal_form_is_idempotent(built_image):
	apply_normal_form(built_image.image, EPOCH)
	once = hashlib.sha256(built_image.image.read_bytes()).hexdigest()
	assert apply_normal_form(built_image.image, EPOCH).entries_stamped == 0
	assert hashlib.sha256(built_image.image.read_bytes()).hexdigest() == once


def test_two_builds_at_different_host_times_reach_the_same_bytes(tmp_path):
	first = build_image(tmp_path, "one.img", host_epoch=1_000_000_000)
	second = build_image(tmp_path, "two.img", host_epoch=1_700_000_000)
	assert first.image.read_bytes() != second.image.read_bytes()
	apply_normal_form(first.image, EPOCH)
	apply_normal_form(second.image, EPOCH)
	assert first.image.read_bytes() == second.image.read_bytes()


def test_a_dirty_hive_stops_the_normal_form(built_image, tmp_path):
	dirty = software_hive()
	struct.pack_into("<I", dirty, 4, 9)
	source = tmp_path / "dirty"
	source.write_bytes(bytes(dirty))
	built_image.copy_in(source, "ReactOS/system32/config/SOFTWARE")
	with pytest.raises(NormalFormError, match="dirty"):
		apply_normal_form(built_image.image, EPOCH)


@pytest.mark.skipif(shutil.which("zstd") is None, reason="needs zstd")
def test_parts_are_of_the_normalised_copy_and_the_image_is_unchanged(built_image, tmp_path):
	image_before = built_image.image.read_bytes()
	work = tmp_path / "work"
	work.mkdir()
	result = make_parts(built_image.image, tmp_path / "parts", 64 * 1024, level=3, work=work, zero_free=True, normalise=True, epoch=EPOCH)
	assert built_image.image.read_bytes() == image_before
	assert result.normal_form is not None and result.normal_form.hives == 2
	manifest = (tmp_path / "parts" / "manifest.json").read_text()
	assert '"normalForm": 1' in manifest
	scratch = tmp_path / "joined.img"
	scratch.write_bytes(read_parts(tmp_path / "parts"))
	assert key_times(FatImage(scratch).read("ReactOS/system32/config/SOFTWARE")) == {filetime(EPOCH)}
	with pytest.raises(PartsError, match="needs zero-free"):
		make_parts(built_image.image, tmp_path / "other", 64 * 1024, level=3, work=work, zero_free=False, normalise=True)
