# Releasing

How a release is cut, and the one-time setup the owner does in GitHub. Agents never push a tag or dispatch a workflow: the tag is the owner's act and the only gate, as for every Liminal HQ product (RL-61).

## What a release carries

A release of "Afterglow for ReactOS — unofficial remaster by Liminal HQ Labs" attaches:

- **The v86 disk parts**, `v86-disk-parts-vX.Y.Z.tar`: the zstd parts of the built image with their `manifest.json`. A saved v86 state is added when the build makes one.
- **`SHA256SUMS`** covering every attached file.
- **`build-manifest.json`**, the SHA-256 of every output, the pinned inputs, the trim profile, the patchers and the stage timings.
- **`afterglow.lock.json`**, the lock file the build was verified against.
- **`licences.md`**, the licences page for this build ([licences.md](licences.md) is the committed copy).
- **The source:** `reactos-liminal-vX.Y.Z-source.tar.gz` (this repository at the release commit, with the recipe, the tools and the patches) and `SOURCE.txt` (the ReactOS source by tag and commit, the WineVDM pointer and the written offer).

**No ISO in v0.1.0.** The owner decided on 2026-11-26 that the remastered ISO waits for a later release: today it is the stock ReactOS disc with the licence texts, notice and list of changes added, which is not worth shipping, and Setup is not themed yet. `rl iso` is built and tested, and the ISO will be published once Setup theming gives it something of its own. Until then neither workflow builds or attaches it. The assembly is complete (`rl iso` writes the Afterglow disc from the finished image, `rl iso --install-cd` the test install CD; [iso.md](iso.md#assembly)); wiring it into `release.yml` is a later package and the owner's go.

The release body is `docs/releases/X.Y.Z.md`, which must exist and be non-empty. A release candidate uses `docs/releases/X.Y.Z-rc.N.md` when it exists and the notes of the release it leads to otherwise, and its body begins by saying it is a release candidate. Releases are not immutable (RL-11.1), but a published release's assets are never edited: a fix is a new release.

## Before you start

1. The licence checklist in [SPEC.md](../SPEC.md#licence-checklist) is complete. The workflow cannot check it; pushing the tag is the owner's statement that it is.
2. `main` holds the commit to release and CI is green. Run `./rl lock recipes/afterglow.toml` and `./rl lock recipes/afterglow-compact.toml` and commit the results before tagging, so `./rl verify` passes for both: any pin or trim-list change since the last lock leaves it stale.
3. `docs/releases/X.Y.Z.md` is written. Check that what it says is in the build.
4. The WineVDM (otvdm) release that ReactOS 0.4.16 installs is identified, and `SOURCE.txt` and `NOTICE.txt` name it. The workflow points at the project but cannot know the release.

## One-time setup

All in the repository's **Settings** on GitHub.

1. **Settings → General → Releases.** Leave **Enable release immutability** off (RL-11.1).
2. **Settings → Actions → General → Artifact and log retention.** Set it to 7 days (RL-11.2). The workflow also sets 7 days on each artefact it uploads.
3. **Settings → Actions → General → Workflow permissions.** **Read repository contents and packages permissions** is the right setting; the workflows ask for more only where they need it (the publish job asks for `contents: write`).
4. Optional: **Settings → Rules → Rulesets → New ruleset → New tag ruleset.** Target tags matching `v*`, restrict creations to yourself, and set the enforcement to Active, so only you can start a release by pushing a tag.

## The order: dry run, release candidate, final

1. **Dry run.** Dispatch the workflow from `main` with `dry_run` on (its default) and the version you intend, such as `v0.1.0`. Nothing is tagged or published.
2. **Release candidate.** Push `v0.1.0-rc.1`. It publishes as a GitHub **pre-release**: not the latest release, with a body that says it is a release candidate. Test it as a consumer would. A problem is fixed on `main` and the next candidate is `-rc.2`.
3. **Final.** Push `v0.1.0`, or dispatch with `dry_run` off. It publishes as the latest release.

A version is `vMAJOR.MINOR.PATCH`, or `vMAJOR.MINOR.PATCH-rc.N` with N from 1. The **Check the release** job refuses anything else (`rl release-plan`, tested in `tests/test_release.py`), for a pushed tag and for a dry run's version alike. A tag is never moved: a bad candidate is followed by the next one.

### What a dry run shows

The dry run runs the same jobs as a release: the plan (tag shape, commit on `main`, notes), the full build with KVM required, the source pointer, and the assembly of the release files with their sums. It stops before the publish job, which it skips, and it never creates a tag or a release. It leaves:

- **The job summary of the Assemble job:** the tag it would create and the commit, whether it would be a release or a pre-release, the notes file, and each file with its size and SHA-256.
- **The workflow artefacts** `release-files`, `v86-parts`, `source` and `release-assets` (the exact files and release body a publish would attach), kept 7 days.

**It proves** that the tag and notes pass the checks, that the build runs end to end on a runner with KVM, that every pin and sum holds, and that the files that would be attached exist and match their `SHA256SUMS`. **It does not prove** that the publish step works (`gh release create` with the token, the tag creation, the pre-release flag), that the repository's settings and any tag ruleset allow it, or that the licence checklist is complete; those are the owner's, at the tag. A dry run on a branch other than `main` is allowed, to try a change to the release itself, and warns when the commit is not on `main`; publishing from there is refused.

## Cutting a release

Either way, the run builds (about ten minutes with a warm cache, longer with a cold one: the install takes three to five minutes with KVM) and then publishes by itself. There is no approval step: pushing the tag is the decision, so check the release notes and the licence checklist first.

1. **Push the tag.** From an up-to-date `main`: `git tag -s vX.Y.Z -m "Afterglow for ReactOS vX.Y.Z"` and `git push origin vX.Y.Z` (or `vX.Y.Z-rc.N` for a candidate). The run starts by itself. Or **dispatch it:** **Actions → Release → Run workflow**, branch `main`, enter the version and turn **dry_run** off; the tag is created on that commit when the release is published. With `dry_run` on, a dispatch publishes nothing.
2. Open the run. The **Check the release** job fails fast on a tag that is not `vX.Y.Z` or `vX.Y.Z-rc.N`, a commit that is not on `main` and missing release notes.
3. Wait for **Build** and **Source pointer** to finish. Read the job summary of **Assemble the release files**: the files, sizes and hashes.
4. **Publish the release** runs when the files are assembled. It is the only job with write access. To stop a run, cancel it in Actions before that job starts.
5. Open the new release. Check that every asset is there and that `SHA256SUMS` matches a download (`sha256sum -c SHA256SUMS`).

If the build has no KVM the release fails rather than skipping the QEMU stages: a release is never made from a build that did not run them.

## What the workflows do

- **`build.yml`** runs on dispatch, on a pull request that touches the pipeline paths and when `release.yml` calls it. It installs its tools with apt on the Ubuntu runner, (the shared `ci-dos` image has QEMU and mtools but not xorriso, `genisoimage` (the ISO writer the recipe pins, which writes the install CD), `gcab`, zstd, the LLVM tools or numpy and Pillow), turns on KVM, restores the caches, checks the pins, then runs `rl install`, `rl image`, `rl parts`, `rl licences` and `rl manifest`, and uploads `release-files` and `v86-parts`.
- **`release.yml`** checks the tag, calls `build.yml` with KVM required, archives this repository and writes the source pointer, assembles the release files and their sums and uploads them as an artefact, and publishes the release from that artefact when the run is a pushed tag or a dispatch with `dry_run` off.

### Caches

| Cache | Key | Size | Why |
|---|---|---:|---|
| ReactOS ISO | `reactos-iso-<ISO SHA-256>` | about 400 MB | Saves a 360 MB download from SourceForge |
| Afterglow source | `afterglow-<commit>-<tar SHA-256>` | about 2 MB | Saves a GitHub download and the extraction, and holds the tar that `rl verify` re-checks |
| Golden disk | `golden-<rl golden key>` | about 160 MB (zstd of a 4 GiB sparse disk holding about 420 MB) | Saves the unattended install, three to five minutes with KVM |

GitHub keeps 10 GB of caches per repository and evicts the least recently used. One set of the three is about 570 MB, and only the golden disk changes often (when the answers, the memory or disk size or the install code change), so about a dozen golden disks fit beside the ISO. A cache made on a pull request is readable only by that pull request, while one made by a dispatch on `main` is readable by every pull request, so dispatch the build on `main` once after the pins change to warm it for everyone. A restored ISO or Afterglow tar is hashed again by `rl verify` before it is used, so a cache can never change what a build uses.
