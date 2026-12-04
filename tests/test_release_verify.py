# Tests for `rl release-verify`, with a fake `gh` that serves a release from a folder.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import stat

import pytest

from reactos_liminal.cli import main
from reactos_liminal.release import ReleaseTagError
from reactos_liminal.release_verify import parse_sums, verify

FAKE_GH = """#!/usr/bin/env bash
set -euo pipefail
if [ "$1 $2" = "release download" ]; then
	cp "$FAKE_RELEASE"/* "$5"
elif [ "$1 $2" = "release view" ]; then
	cat "$FAKE_RELEASE.prerelease"
fi
"""


def sha(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


@pytest.fixture
def release(tmp_path, monkeypatch):
	"""A fake published release; returns a function that writes it and the gh command."""
	gh = tmp_path / "gh"
	gh.write_text(FAKE_GH)
	gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
	source = tmp_path / "published"
	monkeypatch.setenv("FAKE_RELEASE", str(source))

	def publish(files, prerelease, sums=None):
		source.mkdir()
		for name, data in files.items():
			(source / name).write_bytes(data)
		listed = files if sums is None else sums
		(source / "SHA256SUMS").write_text(
			"".join(f"{sha(data) if isinstance(data, bytes) else data}  {name}\n" for name, data in listed.items())
		)
		(tmp_path / "published.prerelease").write_text("true" if prerelease else "false")

	return publish, [str(gh)]


def test_parse_sums_takes_both_sha256sum_spellings():
	assert parse_sums("AB  one\ncd *two\n\n") == {"one": "ab", "two": "cd"}


def test_a_good_candidate_passes_and_reports_the_isos(release, tmp_path):
	publish, gh = release
	publish({"a.iso": b"iso", "b.txt": b"text"}, prerelease=True)
	local = tmp_path / "local.iso"
	local.write_bytes(b"other")
	lines, ok = verify("v0.1.0-rc.1", tmp_path / "dl", gh, local)
	assert ok
	assert any(sha(b"iso") in line and "published ISO" in line for line in lines)
	assert any(sha(b"other") in line and "local ISO" in line for line in lines)


def test_a_changed_asset_fails(release, tmp_path):
	publish, gh = release
	publish({"a.txt": b"one"}, prerelease=False, sums={"a.txt": sha(b"two")})
	lines, ok = verify("v0.1.0", tmp_path / "dl", gh, None)
	assert not ok and any(line.startswith("FAIL  a.txt") for line in lines)


def test_an_unlisted_and_a_missing_asset_fail(release, tmp_path):
	publish, gh = release
	publish({"a.txt": b"one"}, prerelease=False, sums={"b.txt": sha(b"x")})
	lines, ok = verify("v0.1.0", tmp_path / "dl", gh, None)
	assert not ok
	assert any("a.txt: not listed" in line for line in lines) and any("b.txt: listed" in line for line in lines)


@pytest.mark.parametrize("tag, prerelease", [("v0.1.0-rc.1", False), ("v0.1.0", True)])
def test_the_prerelease_flag_must_match_the_tag(release, tmp_path, tag, prerelease):
	publish, gh = release
	publish({"a.txt": b"one"}, prerelease=prerelease)
	lines, ok = verify(tag, tmp_path / "dl", gh, None)
	assert not ok and any("pre-release flag" in line and line.startswith("FAIL") for line in lines)


def test_a_folder_with_files_in_it_is_refused(release, tmp_path):
	publish, gh = release
	publish({"a.txt": b"one"}, prerelease=False)
	folder = tmp_path / "dl"
	folder.mkdir()
	(folder / "old").write_text("x")
	with pytest.raises(ReleaseTagError, match="not empty"):
		verify("v0.1.0", folder, gh, None)


def test_the_command_exits_one_on_a_failure_and_two_on_a_bad_tag(release, tmp_path, capsys):
	publish, gh = release
	publish({"a.txt": b"one"}, prerelease=True)
	assert main(["release-verify", "v0.1.0", "--dir", str(tmp_path / "dl"), "--gh", gh[0]]) == 1
	assert main(["release-verify", "latest", "--dir", str(tmp_path / "dl2"), "--gh", gh[0]]) == 2


def test_the_golden_disk_of_the_build_manifest_is_reported(release, tmp_path):
	publish, gh = release
	manifest = b'{"pinned": {"golden_disk_sha256": "' + b"ab" * 32 + b'"}}'
	publish({"build-manifest.json": manifest}, prerelease=True)
	lines, ok = verify("v0.1.0-rc.1", tmp_path / "dl", gh, None)
	assert ok and any("golden disk " + "ab" * 32 in line for line in lines)
