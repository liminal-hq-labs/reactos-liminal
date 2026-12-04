# Check a published release against its own SHA256SUMS, and say whether its pre-release flag fits its tag.
#
# `rl release-verify TAG` downloads the release with `gh` into a new, empty folder, hashes every asset, compares each to `SHA256SUMS`,
# checks that a `-rc.N` tag is a pre-release (and a plain tag is not), and prints the ISO's SHA-256 beside the local ISO's when there
# is one, and the golden disk the v86 image was built from. The two ISOs may differ legitimately, so that is reported, never
# failed. Nothing is published or changed.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from .release import ReleaseTagError, parse_tag

CACHE = Path.home() / ".cache" / "reactos-liminal"
SUMS = "SHA256SUMS"


def sha256_of(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as handle:
		for block in iter(lambda: handle.read(1 << 20), b""):
			digest.update(block)
	return digest.hexdigest()


def parse_sums(text: str) -> dict[str, str]:
	"""`name -> hash` from `sha256sum` output (`<hash>  <name>` or `<hash> *<name>`)."""
	sums = {}
	for line in text.splitlines():
		if not line.strip():
			continue
		digest, _, name = line.partition(" ")
		sums[name.lstrip(" *")] = digest.lower()
	return sums


def is_prerelease(gh: list[str], tag: str) -> bool:
	out = subprocess.run(
		[*gh, "release", "view", tag, "--json", "isPrerelease", "--jq", ".isPrerelease"], capture_output=True, text=True, check=True
	)
	return out.stdout.strip() == "true"


def verify(tag: str, folder: Path, gh: list[str], local_iso: Path | None) -> tuple[list[str], bool]:
	"""Download into the new empty `folder` and check. Returns the report lines and whether everything held."""
	release = parse_tag(tag)
	if folder.exists() and any(folder.iterdir()):
		raise ReleaseTagError(f"{folder} is not empty: it must be a new folder, so nothing old is checked by mistake")
	folder.mkdir(parents=True, exist_ok=True)
	subprocess.run([*gh, "release", "download", tag, "--dir", str(folder)], check=True)
	lines, ok = [], True
	sums_file = folder / SUMS
	if not sums_file.is_file():
		return [f"FAIL  {SUMS} is not among the assets"], False
	sums = parse_sums(sums_file.read_text(encoding="utf-8"))
	assets = sorted(path for path in folder.iterdir() if path.is_file() and path.name != SUMS)
	for path in assets:
		actual = sha256_of(path)
		expected = sums.get(path.name)
		if expected is None:
			lines.append(f"FAIL  {path.name}: not listed in {SUMS} ({actual})")
			ok = False
		elif expected != actual:
			lines.append(f"FAIL  {path.name}: {SUMS} says {expected}, the download is {actual}")
			ok = False
		else:
			lines.append(f"ok    {path.name}  {actual}")
	for name in sorted(set(sums) - {path.name for path in assets}):
		lines.append(f"FAIL  {name}: listed in {SUMS} but not attached")
		ok = False
	flag = is_prerelease(gh, tag)
	if flag == release.prerelease:
		lines.append(f"ok    pre-release flag is {str(flag).lower()}, as {tag} requires")
	else:
		lines.append(f"FAIL  pre-release flag is {str(flag).lower()} but {tag} requires {str(release.prerelease).lower()}")
		ok = False
	for path in assets:
		if path.suffix == ".iso":
			lines.append(f"info  published ISO {path.name}  {sha256_of(path)}")
			if local_iso is not None and local_iso.is_file():
				lines.append(f"info  local ISO     {local_iso}  {sha256_of(local_iso)}  (may differ legitimately)")
			else:
				lines.append("info  no local ISO to compare")
	manifest = folder / "build-manifest.json"
	if manifest.is_file():
		golden = json.loads(manifest.read_text(encoding="utf-8")).get("pinned", {}).get("golden_disk_sha256")
		if golden:
			lines.append(f"info  golden disk {golden}  (the disk image's raw SHA-256 is reproducible against this golden disk)")
	return lines, ok


def cmd_release_verify(args) -> int:
	gh = args.gh.split()
	folder = Path(args.dir) if args.dir else CACHE / "release-verify" / args.tag
	local_iso = Path(args.local_iso) if args.local_iso else CACHE / "dist" / "afterglow-remaster.iso"
	try:
		lines, ok = verify(args.tag, folder, gh, local_iso)
	except (ReleaseTagError, subprocess.CalledProcessError) as error:
		print(f"rl: {error}", file=sys.stderr)
		return 2
	print("\n".join(lines))
	print(f"downloaded to {folder} (delete it when done)")
	return 0 if ok else 1


def add_release_verify_parser(commands) -> None:
	sub = commands.add_parser(
		"release-verify",
		help="download a published release and check its assets against SHA256SUMS and its pre-release flag against the tag",
	)
	sub.add_argument("tag", help="the release tag, vX.Y.Z or vX.Y.Z-rc.N")
	sub.add_argument(
		"--dir",
		metavar="DIR",
		help="a new or empty absolute folder to download into (default: ~/.cache/reactos-liminal/release-verify/TAG)",
	)
	sub.add_argument(
		"--local-iso", metavar="FILE", help="the ISO to compare (default: ~/.cache/reactos-liminal/dist/afterglow-remaster.iso)"
	)
	sub.add_argument("--gh", default="gh", help="the gh command (default: gh)")
	sub.set_defaults(func=cmd_release_verify)
