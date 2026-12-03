# Tests for the release tag shape and the notes lookup that `release.yml` relies on.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import pytest

from reactos_liminal.cli import main
from reactos_liminal.release import ReleaseTagError, find_notes, parse_tag, plan_lines
from tests.conftest import REPO


@pytest.mark.parametrize("tag", ["v0.1.0", "v1.20.3", "v10.0.0", "v0.1.0-rc.1", "v2.0.1-rc.12"])
def test_a_release_or_a_candidate_is_a_release_tag(tag):
	assert parse_tag(tag).tag == tag


@pytest.mark.parametrize(
	"tag",
	[
		"",
		"0.1.0",
		"v0.1",
		"v0.1.0.1",
		"v01.1.0",
		"v0.1.0-rc",
		"v0.1.0-rc.0",
		"v0.1.0-rc.01",
		"v0.1.0-beta.1",
		"v0.1.0-rc.1-extra",
		"v0.1.0+build5",
		"v0.1.0 ",
		"v0.1.0\n",
		"v0.1.0-rc.1\nprerelease=false",
		"V0.1.0",
		"refs/tags/v0.1.0",
		"v0.1.0; echo hi",
	],
)
def test_anything_else_is_refused_with_the_shapes_that_work(tag):
	with pytest.raises(ReleaseTagError, match=r"vMAJOR\.MINOR\.PATCH"):
		parse_tag(tag)


def test_only_a_candidate_is_a_prerelease():
	assert parse_tag("v0.1.0-rc.2").prerelease and parse_tag("v0.1.0-rc.2").candidate == 2
	assert not parse_tag("v0.1.0").prerelease and parse_tag("v0.1.0").candidate is None
	assert parse_tag("v0.1.0-rc.2").final_version == "0.1.0" and parse_tag("v0.1.0-rc.2").version == "0.1.0-rc.2"


def test_a_candidate_may_use_its_own_notes_or_those_of_the_release_it_leads_to(tmp_path):
	notes = tmp_path / "docs" / "releases"
	notes.mkdir(parents=True)
	candidate = parse_tag("v0.1.0-rc.1")
	with pytest.raises(ReleaseTagError, match="0.1.0-rc.1.md or docs/releases/0.1.0.md"):
		find_notes(candidate, tmp_path)
	(notes / "0.1.0.md").write_text("")
	with pytest.raises(ReleaseTagError):
		find_notes(candidate, tmp_path)
	(notes / "0.1.0.md").write_text("final notes")
	assert find_notes(candidate, tmp_path).as_posix() == "docs/releases/0.1.0.md"
	(notes / "0.1.0-rc.1.md").write_text("candidate notes")
	assert find_notes(candidate, tmp_path).as_posix() == "docs/releases/0.1.0-rc.1.md"
	with pytest.raises(ReleaseTagError):
		find_notes(parse_tag("v0.2.0"), tmp_path)


def test_the_plan_lines_are_made_from_the_parsed_tag(tmp_path):
	(tmp_path / "docs" / "releases").mkdir(parents=True)
	(tmp_path / "docs" / "releases" / "0.1.0.md").write_text("notes")
	assert plan_lines("v0.1.0", tmp_path) == ["tag=v0.1.0", "version=0.1.0", "prerelease=false", "notes=docs/releases/0.1.0.md"]
	assert plan_lines("v0.1.0-rc.3", tmp_path)[2] == "prerelease=true"


def test_the_first_release_has_notes_in_this_repository(capsys):
	assert main(["release-plan", "v0.1.0"]) == 0
	assert "notes=docs/releases/0.1.0.md" in capsys.readouterr().out
	assert main(["release-plan", "v0.1.0-rc.1"]) == 0


def test_a_bad_tag_exits_2_and_prints_nothing_for_the_output_file(capsys):
	assert main(["release-plan", "v0.1.0-beta.1", "--root", str(REPO)]) == 2
	captured = capsys.readouterr()
	assert captured.out == "" and "not a release tag" in captured.err
