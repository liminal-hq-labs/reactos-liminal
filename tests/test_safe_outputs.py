# Tests for safe outputs: paths checked before anything is written, staging and promotion, and an untouched input and previous output
# after every kind of failure. Synthetic disks only; no QEMU.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from reactos_liminal import image, parts, safepaths
from reactos_liminal import settings as settings_module
from reactos_liminal.cli import main
from reactos_liminal.image import ImageError, build_image
from reactos_liminal.install import golden_path
from reactos_liminal.mtools import FatImage
from reactos_liminal.parts import PartsError, make_parts, part_name
from reactos_liminal.safepaths import MARKER, UnsafePathError

CHUNK = 64 * 1024
needs_zstd = pytest.mark.skipif(shutil.which("zstd") is None, reason="needs zstd")


def digest(path: Path) -> str:
	return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(folder: Path) -> dict[str, str]:
	return {str(path.relative_to(folder)): digest(path) for path in sorted(folder.rglob("*")) if path.is_file()}


def make_raw(path: Path, pieces=(("data", CHUNK), ("zero", CHUNK))) -> Path:
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_bytes(b"".join(bytes(length) if kind == "zero" else os.urandom(length) for kind, length in pieces))
	return path


def leftovers(folder: Path) -> list[str]:
	return sorted(path.name for path in folder.iterdir() if ".rl-stage-" in path.name)


@pytest.fixture
def work(tmp_path):
	path = tmp_path / "work"
	(path / "golden").mkdir(parents=True)
	return path


@pytest.fixture
def previous_parts(tmp_path):
	"""A complete parts folder made earlier by `rl parts`, and the image it came from."""
	source = make_raw(tmp_path / "old.img")
	folder = tmp_path / "out" / "parts"
	make_parts(source, folder, CHUNK, level=3)
	return folder, tree_digest(folder)


# -- parts: paths refused before anything is touched ------------------------------------------------------------------------------


@needs_zstd
def test_the_same_path_is_refused(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	before = digest(source)
	with pytest.raises(PartsError, match="same path"):
		make_parts(source, source, CHUNK, level=3, work=work)
	assert digest(source) == before


@needs_zstd
def test_an_output_that_holds_the_input_or_sits_inside_it_is_refused(tmp_path, work):
	source = make_raw(tmp_path / "folder" / "disk.img")
	before = digest(source)
	with pytest.raises(PartsError, match="overlap"):
		make_parts(source, source.parent, CHUNK, level=3, work=work, overwrite=True)
	with pytest.raises(PartsError, match="overlap"):
		make_parts(source, source / "parts", CHUNK, level=3, work=work, overwrite=True)
	assert digest(source) == before and source.exists()


@needs_zstd
def test_an_unrelated_existing_folder_is_refused_and_kept(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	precious = tmp_path / "documents"
	precious.mkdir()
	(precious / "notes.txt").write_text("keep me")
	with pytest.raises(PartsError, match="--overwrite"):
		make_parts(source, precious, CHUNK, level=3, work=work)
	assert (precious / "notes.txt").read_text() == "keep me" and leftovers(tmp_path) == []


@needs_zstd
def test_overwrite_replaces_an_unrelated_folder_but_never_a_protected_path(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	unrelated = tmp_path / "other"
	unrelated.mkdir()
	(unrelated / "notes.txt").write_text("replaced")
	make_parts(source, unrelated, CHUNK, level=3, work=work, overwrite=True)
	assert (unrelated / "manifest.json").is_file() and not (unrelated / "notes.txt").exists()
	for protected in (work, work / "golden", work / "golden" / "sub", safepaths.REPO, safepaths.REPO / "docs", tmp_path.parent):
		with pytest.raises(PartsError, match="protected|work directory"):
			make_parts(source, protected, CHUNK, level=3, work=work, overwrite=True)
	assert (work / "golden").is_dir()


@needs_zstd
def test_another_golden_entry_is_never_an_output(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	other = make_raw(work / "golden" / "other-0123.img")
	before = digest(other)
	with pytest.raises(PartsError, match="protected"):
		make_parts(source, other, CHUNK, level=3, work=work, overwrite=True)
	assert digest(other) == before


@needs_zstd
def test_a_symlink_to_the_input_is_the_same_path(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	alias = tmp_path / "alias"
	alias.symlink_to(source)
	before = digest(source)
	with pytest.raises(PartsError, match="same path"):
		make_parts(source, alias, CHUNK, level=3, work=work, overwrite=True)
	assert digest(source) == before and source.is_file() and alias.is_symlink()


@needs_zstd
def test_a_symlink_into_the_golden_folder_is_refused_as_an_output_and_as_an_input(tmp_path, work):
	golden_disk = make_raw(work / "golden" / "g.img")
	through = tmp_path / "link.img"
	through.symlink_to(golden_disk)
	with pytest.raises(PartsError, match="golden"):
		make_parts(through, tmp_path / "out", CHUNK, level=3, work=work)
	source = make_raw(tmp_path / "disk.img")
	with pytest.raises(PartsError, match="protected"):
		make_parts(source, through, CHUNK, level=3, work=work, overwrite=True)
	assert golden_disk.is_file()


@needs_zstd
def test_a_hard_link_to_the_input_inside_the_output_is_refused(tmp_path, work):
	source = make_raw(tmp_path / "disk.img")
	folder = tmp_path / "out"
	folder.mkdir()
	os.link(source, folder / "copy.img")
	with pytest.raises(PartsError, match="link to the input"):
		make_parts(source, folder, CHUNK, level=3, work=work, overwrite=True)
	assert digest(source) == digest(folder / "copy.img")


@needs_zstd
def test_a_hard_link_to_a_golden_disk_is_refused_as_the_input(tmp_path, work):
	golden_disk = make_raw(work / "golden" / "g.img")
	linked = tmp_path / "linked.img"
	os.link(golden_disk, linked)
	with pytest.raises(PartsError, match="hard link to the golden"):
		make_parts(linked, tmp_path / "out", CHUNK, level=3, work=work, zero_free=True, zero_in_place=True)


@needs_zstd
def test_a_bad_chunk_size_and_a_bad_output_are_refused_before_the_image_is_zeroed(base_recipe_path, fat, tmp_path):
	data = tmp_path / "data.bin"
	data.write_bytes(b"DELETED-DATA-" * 4000)
	fat.copy_in(data, "gone.bin")
	fat.delete_file("gone.bin")
	before = digest(fat.image)
	work_dir = tmp_path / "work"
	precious = tmp_path / "precious"
	precious.mkdir()
	(precious / "a.txt").write_text("a")
	common = ["parts", str(base_recipe_path), str(fat.image), "--zero-in-place", "--level", "3", "--work", str(work_dir)]
	assert main([*common, "--chunk-size", "1000", "--out", str(tmp_path / "ok")]) == 2
	assert main([*common, "--out", str(precious)]) == 2
	assert digest(fat.image) == before and (precious / "a.txt").exists()


# -- parts: the input is never changed unless asked --------------------------------------------------------------------------------


@needs_zstd
def test_zeroing_happens_on_a_copy_and_the_input_is_unchanged(base_recipe_path, fat, tmp_path, capsys):
	secret = b"DELETED-DATA-" * 4000
	data = tmp_path / "data.bin"
	data.write_bytes(secret)
	fat.copy_in(data, "gone.bin")
	fat.delete_file("gone.bin")
	before = digest(fat.image)
	out = tmp_path / "parts"
	args = ["parts", str(base_recipe_path), str(fat.image), "--level", "3", "--chunk-size", "64KiB", "--out", str(out)]
	assert main([*args, "--work", str(tmp_path / "work")]) == 0
	assert digest(fat.image) == before  # the input still holds the deleted data
	assert secret[:13] in fat.image.read_bytes()
	assert b"DELETED-DATA-" not in parts.read_parts(out)  # the parts do not
	assert "on a copy" in capsys.readouterr().err
	assert not (out / ".zeroed.img").exists()


@needs_zstd
def test_the_destructive_flag_zeroes_the_image_itself(base_recipe_path, fat, tmp_path):
	data = tmp_path / "data.bin"
	data.write_bytes(b"DELETED-DATA-" * 4000)
	fat.copy_in(data, "gone.bin")
	fat.delete_file("gone.bin")
	args = ["parts", str(base_recipe_path), str(fat.image), "--zero-in-place", "--level", "3", "--chunk-size", "64KiB"]
	assert main([*args, "--out", str(tmp_path / "parts"), "--work", str(tmp_path / "work")]) == 0
	assert b"DELETED-DATA-" not in fat.image.read_bytes()


# -- parts: failures keep the previous output ---------------------------------------------------------------------------------------


@needs_zstd
def test_a_failed_compression_keeps_the_previous_parts_and_the_scratch(tmp_path, work, previous_parts):
	folder, before = previous_parts
	source = make_raw(tmp_path / "new.img", (("data", CHUNK * 4),))
	original = digest(source)
	calls = {"count": 0}
	real = parts.zstd_compress

	def flaky(data, level):
		calls["count"] += 1
		if calls["count"] > 2:
			raise PartsError("zstd failed: out of memory")
		return real(data, level)

	parts.zstd_compress = flaky
	try:
		with pytest.raises(PartsError, match="out of memory"):
			make_parts(source, folder, CHUNK, level=3, work=work, workers=1)
	finally:
		parts.zstd_compress = real
	assert tree_digest(folder) == before and digest(source) == original
	assert len(leftovers(folder.parent)) == 1  # kept for diagnosis
	assert not (folder.parent / f".{folder.name}.rl-lock").exists()
	# The next run succeeds and replaces the folder.
	make_parts(source, folder, CHUNK, level=3, work=work)
	assert json.loads((folder / "manifest.json").read_text())["parts"] == 4


@needs_zstd
def test_a_failed_copy_for_zeroing_keeps_the_previous_parts(tmp_path, work, previous_parts, monkeypatch):
	folder, before = previous_parts
	source = make_raw(tmp_path / "new.img")
	original = digest(source)

	def refuse(*args, **kwargs):
		raise UnsafePathError("cannot copy: disk full")

	monkeypatch.setattr(parts, "copy_sparse", refuse)
	with pytest.raises(PartsError, match="disk full"):
		make_parts(source, folder, CHUNK, level=3, work=work, zero_free=True)
	assert tree_digest(folder) == before and digest(source) == original


@needs_zstd
def test_an_interrupted_promotion_is_rolled_back_at_once(tmp_path, work, previous_parts, monkeypatch):
	folder, before = previous_parts
	source = make_raw(tmp_path / "new.img")
	real_rename = os.rename

	def second_rename_fails(src, dst):
		if Path(src).name.startswith(f".{folder.name}.rl-stage-"):
			raise OSError("interrupted")
		return real_rename(src, dst)

	monkeypatch.setattr(safepaths.os, "rename", second_rename_fails)
	with pytest.raises(OSError, match="interrupted"):
		make_parts(source, folder, CHUNK, level=3, work=work)
	assert tree_digest(folder) == before


@needs_zstd
def test_a_crash_between_the_two_renames_is_recovered_by_the_next_run(tmp_path, work, previous_parts):
	folder, before = previous_parts
	# The state a crash leaves: the old folder moved aside, the new one not yet in place.
	os.rename(folder, folder.parent / f".{folder.name}.rl-previous")
	assert not folder.exists()
	source = make_raw(tmp_path / "bad.img")
	with safepaths.StagedOutput(folder, "dir"):
		assert tree_digest(folder) == before  # restored under the lock, before anything new is written
	assert not (folder.parent / f".{folder.name}.rl-previous").exists()
	# A finished promotion whose cleanup was interrupted leaves both; the leftover goes.
	shutil.copytree(folder, folder.parent / f".{folder.name}.rl-previous")
	with safepaths.StagedOutput(folder, "dir"):
		pass
	assert tree_digest(folder) == before and not (folder.parent / f".{folder.name}.rl-previous").exists()
	assert digest(source)


def test_a_live_lock_stops_a_second_run_and_a_stale_one_is_taken_over(tmp_path):
	out = tmp_path / "out"
	lock = tmp_path / f".{out.name}.rl-lock"
	lock.write_text(str(os.getpid()))
	with pytest.raises(UnsafePathError, match="another run"):
		safepaths.StagedOutput(out, "dir").__enter__()
	lock.write_text("999999999")
	with safepaths.StagedOutput(out, "dir") as staged:
		assert lock.read_text() == str(os.getpid())
		staged.promote()
	assert out.is_dir() and not lock.exists()


@needs_zstd
def test_parts_replace_an_earlier_parts_folder_and_a_marked_folder(tmp_path, work, previous_parts):
	folder, _ = previous_parts
	source = make_raw(tmp_path / "new.img", (("data", CHUNK * 3),))
	make_parts(source, folder, CHUNK, level=3, work=work)
	assert (folder / part_name(CHUNK * 2, CHUNK)).is_file() and leftovers(folder.parent) == []
	marked = tmp_path / "marked"
	marked.mkdir()
	(marked / MARKER).write_text("")
	(marked / "stale.txt").write_text("x")
	make_parts(source, marked, CHUNK, level=3, work=work)
	assert not (marked / "stale.txt").exists()


# -- rl image ----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def golden(fake_iso_recipe, fat, tmp_path):
	recipe, _, _ = fake_iso_recipe
	work_dir = tmp_path / "work"
	path = golden_path(recipe, work_dir)
	path.parent.mkdir(parents=True)
	fat.image.replace(path)
	disk = FatImage(path)
	disk.make_directory("ReactOS")
	source = tmp_path / "f"
	source.write_bytes(b"keep")
	disk.copy_in(source, "ReactOS/keep.txt")
	return recipe, work_dir, path


def test_the_image_never_overwrites_a_golden_disk_or_another_golden_entry(golden):
	recipe, work_dir, golden_disk = golden
	other = work_dir / "golden" / "other-1111.img"
	shutil.copyfile(golden_disk, other)
	before = (digest(golden_disk), digest(other))
	for target in (golden_disk, other):
		with pytest.raises(ImageError, match="protected"):
			build_image(recipe, work_dir, out=target, with_settings=False, overwrite=True)
	assert (digest(golden_disk), digest(other)) == before


def test_the_image_refuses_symlink_and_hard_link_aliases_of_the_golden_disk(golden, tmp_path):
	recipe, work_dir, golden_disk = golden
	before = digest(golden_disk)
	symlink = tmp_path / "out" / "link.img"
	symlink.parent.mkdir()
	symlink.symlink_to(golden_disk)
	hard = tmp_path / "out" / "hard.img"
	os.link(golden_disk, hard)
	for target in (symlink, hard):
		with pytest.raises(ImageError, match="protected|link"):
			build_image(recipe, work_dir, out=target, with_settings=False, overwrite=True)
	assert digest(golden_disk) == before and hard.exists() and symlink.is_symlink()


def test_the_image_refuses_a_golden_disk_given_by_another_path_and_an_unrelated_file(golden, tmp_path):
	recipe, work_dir, golden_disk = golden
	elsewhere = tmp_path / "elsewhere.img"
	shutil.copyfile(golden_disk, elsewhere)
	with pytest.raises(ImageError, match="same path"):
		build_image(recipe, work_dir, golden=elsewhere, out=elsewhere, with_settings=False, overwrite=True)
	notes = tmp_path / "notes.txt"
	notes.write_text("keep")
	with pytest.raises(ImageError, match="--overwrite"):
		build_image(recipe, work_dir, out=notes, with_settings=False)
	assert notes.read_text() == "keep"


def test_a_successful_build_replaces_the_previous_image_and_marks_an_outside_output(golden, tmp_path):
	recipe, work_dir, golden_disk = golden
	out = tmp_path / "elsewhere" / "built.img"
	build_image(recipe, work_dir, out=out, with_settings=False)
	assert FatImage(out).exists("ReactOS/keep.txt") and (tmp_path / "elsewhere" / f"built.img{MARKER}").is_file()
	build_image(recipe, work_dir, out=out, with_settings=False)  # now owned: replaced without --overwrite
	assert leftovers(out.parent) == []


def test_a_failed_copy_keeps_the_previous_image(golden, monkeypatch):
	recipe, work_dir, _ = golden
	out = build_image(recipe, work_dir, with_settings=False)
	before = digest(out)

	def refuse(source, destination):
		raise UnsafePathError("cannot copy the golden disk: no space left")

	monkeypatch.setattr(image, "copy_sparse", refuse)
	with pytest.raises(ImageError, match="no space"):
		build_image(recipe, work_dir, with_settings=False)
	assert digest(out) == before and len(leftovers(out.parent)) == 1


def test_a_failed_settings_step_keeps_the_previous_image_and_the_staged_one_for_diagnosis(golden, monkeypatch):
	recipe, work_dir, golden_disk = golden
	out = build_image(recipe, work_dir, with_settings=False)
	before, golden_before = digest(out), digest(golden_disk)

	def fail(*args, **kwargs):
		raise settings_module.SettingsError("the build VM did not shut down")

	monkeypatch.setattr(settings_module, "write_settings_cd_tree", fail)
	with pytest.raises(settings_module.SettingsError, match="did not shut down"):
		build_image(recipe, work_dir, with_settings=True)
	assert digest(out) == before and digest(golden_disk) == golden_before
	stages = leftovers(out.parent)
	assert len(stages) == 1 and (out.parent / stages[0] / out.name).is_file()
	assert not (out.parent / f".{out.name}.rl-lock").exists()


def test_an_interrupted_promotion_keeps_the_previous_image(golden, monkeypatch):
	recipe, work_dir, _ = golden
	out = build_image(recipe, work_dir, with_settings=False)
	before = digest(out)

	def interrupted(source, destination):
		raise OSError("interrupted")

	monkeypatch.setattr(safepaths.os, "replace", interrupted)
	with pytest.raises(OSError, match="interrupted"):
		build_image(recipe, work_dir, with_settings=False)
	assert digest(out) == before


def test_promotion_carries_the_settings_record_and_drops_a_stale_one(golden, tmp_path, monkeypatch):
	recipe, work_dir, _ = golden
	out = tmp_path / "elsewhere" / "built.img"
	real = image._build_into

	def with_record(recipe, work, golden_disk, staged_image, *args):
		result = real(recipe, work, golden_disk, staged_image, *args)
		staged_image.with_name(staged_image.name + ".settings.json").write_text("{}")
		staged_image.with_name(staged_image.name + ".payload.json").write_text("{}")
		return result

	monkeypatch.setattr(image, "_build_into", with_record)
	build_image(recipe, work_dir, out=out, with_settings=False)
	record = out.with_name("built.img.settings.json")
	payload_record = out.with_name("built.img.payload.json")
	assert record.read_text() == "{}" and payload_record.read_text() == "{}"
	assert out.with_name(f"built.img{MARKER}").is_file() and leftovers(out.parent) == []
	monkeypatch.setattr(image, "_build_into", real)
	build_image(recipe, work_dir, out=out, with_settings=False)
	assert not record.exists()  # the new image has no record, and the old one described the old image
	assert payload_record.read_text() != "{}"  # the new manifest replaced the old one
