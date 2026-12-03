# The shape of a release tag, and where its notes are: the one place `release.yml` and the tests agree on what a version is.
#
# A release is `vMAJOR.MINOR.PATCH`. A release candidate is `vMAJOR.MINOR.PATCH-rc.N`, which publishes as a GitHub pre-release and is never
# the latest release. Nothing else is a release tag: no other pre-release word, no leading zeros, no build metadata.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import re
import sys
from dataclasses import dataclass
from pathlib import Path

NUMBER = r"(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v({NUMBER})\.({NUMBER})\.({NUMBER})(?:-rc\.([1-9][0-9]*))?")
RELEASE_NOTES = Path("docs") / "releases"


class ReleaseTagError(ValueError):
	"""A tag that is not a release tag, or a release without notes."""


@dataclass(frozen=True)
class ReleaseTag:
	tag: str
	major: int
	minor: int
	patch: int
	candidate: int | None = None  # the N of `-rc.N`

	@property
	def version(self) -> str:
		return self.tag[1:]

	@property
	def final_version(self) -> str:
		return f"{self.major}.{self.minor}.{self.patch}"

	@property
	def prerelease(self) -> bool:
		return self.candidate is not None

	def notes_candidates(self) -> list[Path]:
		"""Where the notes may be, first choice first: a candidate has its own notes, or else those of the release it leads to."""
		own = RELEASE_NOTES / f"{self.version}.md"
		return [own] if not self.prerelease else [own, RELEASE_NOTES / f"{self.final_version}.md"]


def parse_tag(text: str) -> ReleaseTag:
	"""The release tag `text` names, or `ReleaseTagError` that says what a tag looks like."""
	match = TAG.fullmatch(text)
	if match is None:
		raise ReleaseTagError(f"'{text}' is not a release tag: use vMAJOR.MINOR.PATCH (v0.1.0) or vMAJOR.MINOR.PATCH-rc.N (v0.1.0-rc.1)")
	major, minor, patch, candidate = match.groups()
	return ReleaseTag(text, int(major), int(minor), int(patch), int(candidate) if candidate else None)


def find_notes(release: ReleaseTag, root: Path) -> Path:
	"""The first non-empty notes file for the release, as a path relative to `root`."""
	for candidate in release.notes_candidates():
		file = root / candidate
		if file.is_file() and file.stat().st_size > 0:
			return candidate
	wanted = " or ".join(str(path) for path in release.notes_candidates())
	raise ReleaseTagError(f"release notes are missing or empty: write {wanted}")


def plan_lines(tag: str, root: Path) -> list[str]:
	"""`key=value` lines for `$GITHUB_OUTPUT`. Every value is made here from a tag that matched the strict pattern, never copied from it."""
	release = parse_tag(tag)
	return [
		f"tag={release.tag}",
		f"version={release.version}",
		f"prerelease={'true' if release.prerelease else 'false'}",
		f"notes={find_notes(release, root).as_posix()}",
	]


def cmd_release_plan(args) -> int:
	"""`rl release-plan TAG`: print the plan lines, or the reason the tag is refused (exit 2)."""
	from .paths import REPO

	try:
		for line in plan_lines(args.tag, Path(args.root) if args.root else REPO):
			print(line)
	except ReleaseTagError as error:
		print(f"rl: {error}", file=sys.stderr)
		return 2
	return 0


def add_release_parser(commands) -> None:
	sub = commands.add_parser("release-plan", help="check a release tag (vX.Y.Z or vX.Y.Z-rc.N) and print its plan as key=value lines")
	sub.add_argument("tag", help="the tag, or the version of a dry run")
	sub.add_argument("--root", metavar="DIR", help="the checkout that holds docs/releases (default: this repository)")
	sub.set_defaults(func=cmd_release_plan)
