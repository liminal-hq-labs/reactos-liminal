# Checks on the build and release workflows that a YAML linter cannot make: pinned actions, least privilege, triggers and the release gate.
# The workflows themselves cannot be run from here, so these keep their promises from drifting.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import hashlib
import os
import re
import subprocess

import pytest

from reactos_liminal import licences
from tests.conftest import REPO

WORKFLOWS = REPO / ".github" / "workflows"
BUILD = (WORKFLOWS / "build.yml").read_text()
RELEASE = (WORKFLOWS / "release.yml").read_text()


@pytest.mark.parametrize("text", [BUILD, RELEASE], ids=["build", "release"])
def test_every_action_is_pinned_to_a_commit_with_a_version_comment(text):
	uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)(.*)$", text, re.MULTILINE)
	assert uses
	for target, rest in uses:
		if target.startswith("./"):
			continue
		assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", target), target
		assert re.search(r"#\s*v\d+\.\d+\.\d+", rest), f"{target} has no version comment"


@pytest.mark.parametrize("text", [BUILD, RELEASE], ids=["build", "release"])
def test_permissions_are_read_only_at_the_top_and_every_job_has_a_timeout(text):
	assert re.search(r"^permissions:\n  contents: read\n", text, re.MULTILINE)
	assert "pull_request_target" not in text
	jobs = text.split("\njobs:\n", 1)[1]
	for block in re.split(r"\n  (?=[\w-]+:\n)", jobs):
		if "uses: ./" in block:  # a called workflow sets its own timeouts
			continue
		assert "timeout-minutes:" in block, block.splitlines()[0]


def test_the_build_runs_on_dispatch_and_pipeline_pull_requests_not_on_every_push():
	triggers = BUILD.split("permissions:", 1)[0]
	assert "workflow_dispatch:" in triggers and "pull_request:" in triggers and "workflow_call:" in triggers
	assert "\n  push:" not in triggers
	assert "'reactos_liminal/**'" in triggers and "'recipes/**'" in triggers


def test_the_release_starts_on_a_v_tag_or_dispatch_only():
	triggers = RELEASE.split("permissions:", 1)[0]
	assert "tags:\n      - 'v*'" in triggers and "workflow_dispatch:" in triggers
	assert "branches:" not in triggers and "schedule:" not in triggers and "pull_request" not in triggers


def test_only_the_publish_job_can_write_and_the_tag_is_the_only_gate():
	assert RELEASE.count("contents: write") == 1
	publish = RELEASE.split("\n  publish:\n", 1)[1]
	assert "contents: write" in publish
	assert "environment:" not in RELEASE
	assert "needs: [plan, assemble]" in publish
	assert "gh release create" in publish
	assert "contents: write" not in RELEASE.split("\n  publish:\n", 1)[0]


def test_a_release_build_requires_kvm_and_artefacts_are_kept_seven_days():
	assert "require-kvm: true" in RELEASE
	for text in (BUILD, RELEASE):
		assert text.count("retention-days: 7") == text.count("upload-artifact@")


def test_the_caches_are_keyed_on_the_pins_and_the_pins_are_checked_after_them():
	assert "reactos-iso-${{ steps.keys.outputs.iso_sha256 }}" in BUILD
	assert "afterglow-${{ steps.keys.outputs.afterglow_commit }}" in BUILD
	assert "golden-${{ steps.keys.outputs.golden_key }}" in BUILD
	assert BUILD.index("Restore the ISO") < BUILD.index("Verify the pins") < BUILD.index("Install ReactOS unattended")
	assert "./rl verify" in BUILD and "--require iso,afterglow-tar" in BUILD
	assert "if: steps.iso-cache.outputs.cache-hit != 'true' || steps.afterglow-cache.outputs.cache-hit != 'true'" in BUILD


def test_the_build_runs_every_stage_the_issue_lists_in_order():
	order = ["rl verify", "rl install", "rl image", "rl parts", "rl licences", "rl manifest"]
	positions = [BUILD.index("./" + name) for name in order]
	assert positions == sorted(positions)


def test_the_release_names_the_reactos_source_the_licence_files_name():
	assert f"REACTOS_SOURCE_COMMIT: {licences.REACTOS_COMMIT}" in RELEASE
	assert f"REACTOS_SOURCE_TAG: {licences.REACTOS_TAG}" in RELEASE


def test_the_release_notes_for_the_first_release_exist_and_say_unofficial():
	notes = (REPO / "docs" / "releases" / "0.1.0.md").read_text()
	assert "unofficial" in notes.lower() and "not made, endorsed or supported by the ReactOS Project" in notes


def test_the_release_builds_checks_and_attaches_the_published_iso_never_the_install_cd():
	# The build makes the ISO only when asked, and the release asks.
	assert re.search(r"^\s+iso:\n\s+description:.*\n\s+type: boolean\n\s+default: false", BUILD, re.MULTILINE)
	assert "iso: true" in RELEASE.split("\n  build:\n", 1)[1].split("\n  source:\n", 1)[0]
	assert './rl iso "$RECIPE"' in BUILD and "if: inputs.iso && steps.parts.outcome == 'success'" in BUILD
	assert not re.search(r"rl iso[^\n]*--install-cd", BUILD + RELEASE) and "install-cd.iso" not in BUILD + RELEASE
	# Written twice and compared, then checked for the unattended answers in the build and again on the file that is attached.
	assert 'cmp "$RL_WORK/dist/afterglow-remaster.iso" "$RL_WORK/dist/again.iso"' in BUILD
	assert "./rl iso-check" in BUILD and "./rl iso-check" in RELEASE
	assert BUILD.index("./rl iso-check") < BUILD.index("name: Upload the ISO")
	# The attached file has the house name, is covered by SHA256SUMS (written over every asset) and is kept seven days like the rest.
	assert 'Afterglow-for-ReactOS-${TAG}-i386.iso"' in RELEASE
	assert RELEASE.index('Afterglow-for-ReactOS-${TAG}-i386.iso"') < RELEASE.index('./rl hash "$assets"')
	assert "name: iso" in BUILD and "name: iso" in RELEASE and "about 500 MB" in RELEASE
	publish = RELEASE.split("\n  publish:\n", 1)[1]
	assert "release/assets/*" in publish  # every asset, the ISO among them


def test_the_pipeline_tools_the_iso_needs_are_installed_with_the_others():
	install = BUILD.split("- name: Install the tools", 1)[1].split("- name: Enable KVM", 1)[0]
	assert "genisoimage" in install and "gcab" in install and "xorriso" in install and "./rl doctor" in install


def test_the_release_names_the_winevdm_build_and_gecko_the_licence_files_name():
	assert f"WINEVDM_SOURCE_COMMIT: {licences.WINEVDM_COMMIT}" in RELEASE
	assert f"WINEVDM_SOURCE_URL: {licences.WINEVDM_URL}" in RELEASE
	assert f"GECKO_SOURCE_URL: {licences.GECKO_SOURCE_URL}" in RELEASE and f"GECKO_VERSION: '{licences.GECKO_VERSION}'" in RELEASE
	assert "${WINEVDM_SOURCE_COMMIT}" in RELEASE and "${GECKO_SOURCE_URL}" in RELEASE


def test_the_candidate_notes_say_what_was_and_was_not_checked_and_the_final_notes_name_the_iso():
	candidate = (REPO / "docs" / "releases" / "0.1.0-rc.1.md").read_text()
	assert "not made, endorsed or supported by the ReactOS Project" in candidate
	assert "Afterglow-for-ReactOS-v0.1.0-rc.1-i386.iso" in candidate and "interactive" in candidate.lower()
	for limit in ("QEMU only", "VirtualBox", "USB", "UEFI", "No interactive install", "One locale"):
		assert limit in candidate, limit
	final = (REPO / "docs" / "releases" / "0.1.0.md").read_text()
	assert "Afterglow-for-ReactOS-v0.1.0-i386.iso" in final and "No install ISO yet" not in final


def test_a_dispatch_is_a_dry_run_unless_asked_and_only_publish_is_skipped_by_it():
	triggers = RELEASE.split("permissions:", 1)[0]
	assert "dry_run:" in triggers and "type: boolean" in triggers and "default: true" in triggers
	assert 'if [ "$INPUT_DRY_RUN" != "false" ]; then publish=false; fi' in RELEASE
	publish = RELEASE.split("\n  publish:\n", 1)[1]
	assert "if: needs.plan.outputs.publish == 'true'" in publish
	# Everything before publish is read-only: it builds, assembles and uploads artefacts but creates no tag and no release.
	before = RELEASE.split("\n  publish:\n", 1)[0]
	assert "gh release" not in before and "git tag" not in before and "git push" not in before
	assert "name: release-assets" in before and "$GITHUB_STEP_SUMMARY" in before and "Dry run:" in before


def test_the_tag_shape_is_checked_by_the_tested_code_and_a_candidate_is_a_prerelease():
	assert "./rl release-plan" in RELEASE
	publish = RELEASE.split("\n  publish:\n", 1)[1]
	assert "--prerelease --latest=false" in publish and "--latest" in publish
	assert "release candidate" in publish


# --- the assemble job's shell, run for real against a folder laid out as the earlier jobs upload it ---


def step_script(text, name):
	"""The `run:` block of the step called `name`, as the shell receives it."""
	lines = text.split(f"- name: {name}\n", 1)[1].splitlines()
	start = next(index for index, line in enumerate(lines) if line.strip() == "run: |")
	indent = len(lines[start + 1]) - len(lines[start + 1].lstrip())
	body = []
	for line in lines[start + 1 :]:
		if line.strip() and len(line) - len(line.lstrip()) < indent:
			break
		body.append(line[indent:])
	return "\n".join(body) + "\n"


def run_step(script, folder, **env):
	"""Run a step's script as GitHub does (`bash -eo pipefail`) from the repository root, with RUNNER_TEMP in `folder`."""
	environment = {
		"PATH": os.environ["PATH"],
		"HOME": str(folder),
		"RUNNER_TEMP": str(folder),
		"GITHUB_WORKSPACE": str(REPO),
		"GITHUB_SHA": "0" * 40,
		**{key: str(value) for key, value in env.items()},
	}
	return subprocess.run(
		["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
		cwd=REPO,
		env=environment,
		capture_output=True,
		text=True,
		check=False,
	)


def lay_out_artefacts(folder):
	"""The folders the assemble job downloads, as the build, source and ISO jobs upload them (their paths are in build.yml and release.yml)."""

	def put(path, data):
		target = folder / path
		target.parent.mkdir(parents=True, exist_ok=True)
		target.write_bytes(data)
		return hashlib.sha256(data).hexdigest()

	files = {name: put(f"release-files/{name}", name.encode()) for name in ("build-manifest.json", "licences.md", "afterglow.lock.json")}
	files["parts/part-0.zst"] = hashlib.sha256(b"part").hexdigest()
	(folder / "release-files" / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(files.items())))
	put("v86-parts/manifest.json", b"{}")
	put("v86-parts/disk.000.zst", b"part")
	put("source/reactos-liminal-v0.1.0-rc.1-source.tar.gz", b"source")
	put("source/SOURCE.txt", b"source offer")
	digest = put("iso/afterglow-remaster.iso", b"not really a disc")
	(folder / "iso" / "ISO.SHA256SUMS").write_text(f"{digest}  afterglow-remaster.iso\n")


def without_the_disc_check(script):
	"""`rl iso-check` needs a real disc, which the ISO tests build elsewhere (tests/test_iso.py); every other line runs as written."""
	lines = script.splitlines()
	assert sum("./rl iso-check" in line for line in lines) == 1
	return "\n".join("true" if "./rl iso-check" in line else line for line in lines) + "\n"


def test_the_assemble_steps_run_against_the_artefact_layout(tmp_path):
	lay_out_artefacts(tmp_path)
	tag = "v0.1.0-rc.1"
	check = step_script(RELEASE, "Check the build, then write the sums of the assets")
	done = run_step(without_the_disc_check(check), tmp_path, TAG=tag)
	assert done.returncode == 0, done.stderr
	assets = tmp_path / "assets"
	iso_name = f"Afterglow-for-ReactOS-{tag}-i386.iso"
	assert sorted(path.name for path in assets.iterdir()) == sorted(
		[
			"build-manifest.json",
			"licences.md",
			"afterglow.lock.json",
			f"reactos-liminal-{tag}-source.tar.gz",
			"SOURCE.txt",
			f"v86-disk-parts-{tag}.tar",
			iso_name,
			"SHA256SUMS",
		]
	)
	sums = (assets / "SHA256SUMS").read_text()
	assert f"  {iso_name}\n" in sums and "SHA256SUMS" not in sums
	assert hashlib.sha256((assets / iso_name).read_bytes()).hexdigest() in sums

	notes = step_script(RELEASE, "Write the release notes")
	done = run_step(notes, tmp_path, NOTES="docs/releases/0.1.0-rc.1.md", PRERELEASE="true", TAG=tag)
	assert done.returncode == 0, done.stderr
	body = (tmp_path / "notes" / "release-notes.md").read_text()
	assert body.startswith("**Release candidate.**") and "Afterglow for ReactOS 0.1.0-rc.1" in body

	summary = tmp_path / "summary.md"
	say = step_script(RELEASE, "Say what is published")
	done = run_step(
		say, tmp_path, TAG=tag, NOTES="docs/releases/0.1.0-rc.1.md", PRERELEASE="true", PUBLISH="false", GITHUB_STEP_SUMMARY=summary
	)
	assert done.returncode == 0, done.stderr
	table = summary.read_text()
	assert f"| `{iso_name}` |" in table and "| `SHA256SUMS` |" in table and "Dry run:" in table
	assert (tmp_path / "assets" / iso_name).stat().st_size == len(b"not really a disc")


def test_every_path_given_to_rl_in_the_workflows_is_absolute_or_from_the_repository_root():
	# `rl` changes into the repository first, so a path that is relative to any other folder is looked up in the wrong place.
	for text in (BUILD, RELEASE):
		for line in text.splitlines():
			if "./rl " in line and "cd " not in line:
				for word in re.findall(r"--(?:base|out|check|work)[ =](\S+)", line):
					assert word.startswith(('"$', "$", "${{")), line
