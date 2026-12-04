# Releasing

How a release is cut, and the one-time setup the owner does in GitHub. Agents never push a tag or dispatch a workflow: the tag is the owner's act and the only gate, as for every Liminal HQ product (RL-61).

## What a release carries

A release of "Afterglow for ReactOS — unofficial remaster by Liminal HQ Labs" attaches:

- **The Afterglow ISO**, `Afterglow-for-ReactOS-vX.Y.Z-i386.iso` (about 500 MB, well under GitHub's 2 GiB limit for an asset): the install disc, interactive, with Afterglow's Setup, boot menu and live desktop.
- **The v86 disk parts**, `v86-disk-parts-vX.Y.Z.tar`: the zstd parts of the built image with their `manifest.json`. A saved v86 state is added when the build makes one. The disk image is reproducible against a golden disk (RL-91): the same golden disk and inputs give the same raw-image SHA-256 and zero-part count, with `parts/manifest.json` saying `normalForm: 1`, except for the volume GUIDs, the hive logs and the event logs, which the normal form leaves alone. `build-manifest.json` records the golden disk's SHA-256 (`pinned.golden_disk_sha256`; `rl release-verify` prints it), so a reinstalled golden disk is visible; across a reinstall, compare files (`rl compare`). The ISO, by contrast, is the same bytes for the same inputs alone (RL-89).
- **`SHA256SUMS`** covering every attached file.
- **`build-manifest.json`**, the SHA-256 of every output, the pinned inputs, the trim profile, the patchers and the stage timings.
- **`afterglow.lock.json`**, the lock file the build was verified against.
- **`licences.md`**, the licences page for this build ([licences.md](licences.md) is the committed copy).
- **The source:** `reactos-liminal-vX.Y.Z-source.tar.gz` (this repository at the release commit, with the recipe, the tools and the patches) and `SOURCE.txt` (the ReactOS source by tag and commit, the WineVDM build by commit, the Wine Gecko source and the written offer).

**The ISO ships from the first candidate (RL-87).** The owner decided on 2026-11-26 that the ISO waited for Setup theming, and on 2026-12-03, with Setup, FreeLoader and the live desktop themed, built, installed and parity-checked in QEMU, to cut `v0.1.0-rc.1` with it. `release.yml` calls `build.yml` with `iso: true`, which runs `rl iso recipes/afterglow.toml` (the published disc only) a second time to a second file and a third time from a file tree assembled on `/dev/shm` (skipped, with a notice, when it has under about 2 GB free), and requires all three to be byte for byte the same (RL-89), then checks the result with `rl iso-check`: no unattended answers (`check_no_answers`) and the credits in its `NOTICE.txt`. The assemble job checks the file again, as the thing that is attached, names it and writes its SHA-256 into `SHA256SUMS`. The install CD (`rl iso --install-cd`), which carries the unattended answers and formats disk 0, is never built or attached by a workflow. See [iso.md](iso.md#assembly).

The release body is `docs/releases/X.Y.Z.md`, which must exist and be non-empty. A release candidate uses `docs/releases/X.Y.Z-rc.N.md` when it exists and the notes of the release it leads to otherwise, and its body begins by saying it is a release candidate. Releases are not immutable (RL-11.1), but GitHub keeps the tag name of a published release spent even after the release is deleted (RL-90), so a published release's assets are never edited: a fix is a new release.

## Before you start

1. The licence checklist in [SPEC.md](../SPEC.md#licence-checklist) is complete. The workflow cannot check it; pushing the tag is the owner's statement that it is.
2. `main` holds the commit to release and CI is green. Run `./rl lock recipes/afterglow.toml` and `./rl lock recipes/afterglow-compact.toml` and commit the results before tagging, so `./rl verify` passes for both: any pin or trim-list change since the last lock leaves it stale.
3. `docs/releases/X.Y.Z.md` (and `X.Y.Z-rc.N.md` for a candidate) is written. Check that what it says is in the build.
4. The WineVDM (otvdm) build that ReactOS 0.4.16 installs is named in `SOURCE.txt` and `NOTICE.txt`, as a commit (`WINEVDM_COMMIT` in `reactos_liminal/licences.py`, `WINEVDM_SOURCE_COMMIT` in `release.yml`; a test keeps the two equal). It was identified from the stock disc ([below](#the-licence-checklist-for-the-first-iso)); confirm it once.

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

- **The job summary of the Assemble job:** the tag it would create and the commit, whether it would be a release or a pre-release, the notes file, and each file with its size and SHA-256 (the ISO's row says the name, size and sum a download will have).
- **The workflow artefacts** `release-files`, `v86-parts`, `iso`, `source` and `release-assets` (the exact files and release body a publish would attach), kept 7 days. The ISO is about 500 MB and is in both `iso` and `release-assets`, so a dry run stores about 1 GB for a week; download only what you need.

**It proves** that the tag and notes pass the checks, that the build runs end to end on a runner with KVM, that every pin and sum holds, and that the files that would be attached exist and match their `SHA256SUMS`. **It does not prove** that the publish step works (`gh release create` with the token, the tag creation, the pre-release flag), that the repository's settings and any tag ruleset allow it, or that the licence checklist is complete; those are the owner's, at the tag. A dry run on a branch other than `main` is allowed, to try a change to the release itself, and warns when the commit is not on `main`; publishing from there is refused.

## Cutting a release

Either way, the run builds (about ten minutes with a warm cache, longer with a cold one: the install takes three to five minutes with KVM) and then publishes by itself. There is no approval step: pushing the tag is the decision, so check the release notes and the licence checklist first.

1. **Push the tag.** From an up-to-date `main`: `git tag -s vX.Y.Z -m "Afterglow for ReactOS vX.Y.Z"` and `git push origin vX.Y.Z` (or `vX.Y.Z-rc.N` for a candidate). The run starts by itself. Or **dispatch it:** **Actions → Release → Run workflow**, branch `main`, enter the version and turn **dry_run** off; the tag is created on that commit when the release is published. With `dry_run` on, a dispatch publishes nothing.
2. Open the run. The **Check the release** job fails fast on a tag that is not `vX.Y.Z` or `vX.Y.Z-rc.N`, a commit that is not on `main` and missing release notes.
3. Wait for **Build** and **Source pointer** to finish. Read the job summary of **Assemble the release files**: the files, sizes and hashes.
4. **Publish the release** runs when the files are assembled. It is the only job with write access. To stop a run, cancel it in Actions before that job starts. It makes the release as a **draft**, puts every file on it, checks that the count matches, and only then publishes it (RL-92), so a failed upload leaves an invisible draft and no tag name is spent; **Re-run failed jobs** reuses that draft. A dispatch with `leave_draft` ticked stops at the finished draft so you can look before it goes public. A tag that already has a published release is refused.
5. Open the new release. Check that every asset is there and that `SHA256SUMS` matches a download (`sha256sum -c SHA256SUMS`).

If the build has no KVM the release fails rather than skipping the QEMU stages: a release is never made from a build that did not run them. See [Troubleshooting](#troubleshooting) for what to do then.

## Troubleshooting

### The build fails with "KVM required"

**What it means.** The runner GitHub gave the build has no usable `/dev/kvm`, so the install would take hours and the release refuses to continue. This is a fault of that runner host, not of the tag or the code: free runners vary, and the same job on another host passes. (The first `v0.1.0-rc.1` run failed this way and passed when its jobs were re-run.)

**What to do.** Open the failed run and choose **Re-run failed jobs**. The tag is unchanged, no new tag is needed, and the jobs that passed are not repeated. Nothing was published, because the publish job runs only after the build.

**Reading the log.** The **Enable KVM** step prints the CPU model, whether it has the `vmx` or `svm` flag, `ls -l /dev/kvm` before and after, and which path made KVM writable (the udev rule, or `chmod 666` as a fall-back). Its error says whether `/dev/kvm` does not exist or exists but is not writable. If a re-run fails the same way two or three times, the CPU line shows whether the host lacks virtualisation altogether; then wait and re-run later rather than changing the tag. There is no automatic retry: a retry inside a job cannot get a different host, only a re-run can.

### Checking a published release

`./rl release-verify vX.Y.Z-rc.N` downloads the release with `gh` into a new folder under `~/.cache/reactos-liminal/release-verify/<tag>/`, checks every asset against `SHA256SUMS`, checks that a `-rc.N` tag is a pre-release and a plain tag is not, and prints the published ISO's SHA-256 beside the local `~/.cache/reactos-liminal/dist/afterglow-remaster.iso` (they may differ legitimately, so this is reported, not failed). It exits 1 on a mismatch. Delete the folder afterwards: the ISO is about 520 MB. A path passed with `--dir` or `--local-iso` must be absolute, as `rl` runs from the repository root.

## What the workflows do

- **`build.yml`** runs on dispatch, on a pull request that touches the pipeline paths and when `release.yml` calls it. It installs its tools with apt on the Ubuntu runner, (the shared `ci-dos` image has QEMU and mtools but not xorriso, `genisoimage` (the ISO writer the recipe pins, which writes the install CD), `gcab`, zstd, the LLVM tools or numpy and Pillow), turns on KVM, restores the caches, checks the pins, then runs `rl install`, `rl image`, `rl parts`, `rl licences` and `rl manifest`, and uploads `release-files` and `v86-parts`. When asked (`iso: true`, which the release does) it also writes the Afterglow ISO twice and once more from a tree on `/dev/shm`, requires the copies to be identical, runs `rl iso-check` and uploads it as `iso`; a pull request or a plain dispatch does not build it.
- **`release.yml`** checks the tag, calls `build.yml` with KVM required and the ISO on, archives this repository and writes the source pointer, assembles the release files and their sums and uploads them as an artefact, and publishes the release from that artefact when the run is a pushed tag or a dispatch with `dry_run` off.

### Caches

| Cache | Key | Size | Why |
|---|---|---:|---|
| ReactOS ISO | `reactos-iso-<ISO SHA-256>` | about 400 MB | Saves a 360 MB download from SourceForge |
| Afterglow source | `afterglow-<commit>-<tar SHA-256>` | about 2 MB | Saves a GitHub download and the extraction, and holds the tar that `rl verify` re-checks |
| Golden disk | `golden-<rl golden key>` | about 160 MB (zstd of a 4 GiB sparse disk holding about 420 MB) | Saves the unattended install, three to five minutes with KVM |

GitHub keeps 10 GB of caches per repository and evicts the least recently used. One set of the three is about 570 MB, and only the golden disk changes often (when the answers, the memory or disk size or the install code change), so about a dozen golden disks fit beside the ISO. A cache made on a pull request is readable only by that pull request, while one made by a dispatch on `main` is readable by every pull request, so dispatch the build on `main` once after the pins change to warm it for everyone. A restored ISO or Afterglow tar is hashed again by `rl verify` before it is used, so a cache can never change what a build uses.

## The licence checklist for the first ISO

The checklist is in [SPEC.md](../SPEC.md#licence-checklist). What code and documents can do is done; the rest is the owner's. Status when the ISO joined the release:

| # | Item | Status |
|---|---|---|
| 1 | `NOTICE.txt` and `LICENSES/` match the 0.4.16 tree's `COPYING`, `CREDITS`, `media/doc/` and `media/fonts/doc/` | The disc's `NOTICE.txt` now carries the credits for the stock wallpapers, Wine Gecko 2.40 and the WineVDM build. Matching every component line against the 0.4.16 tree file by file is the owner's |
| 2 | The corresponding-source bundle is complete | `SOURCE.txt` names the ReactOS tag and commit (checked against the tag in the workflow), the WineVDM commit, the Wine Gecko 2.40 source, and this repository's commit, which is archived. The ReactOS and WineVDM sources are pointed at, not attached: whether a pointer plus the written offer is enough for the ISO is the owner's call |
| 3 | The modified-files notice is in `CHANGES.txt`, the release notes and the patched file's version resource | `CHANGES.txt` on the disc lists every patched file and a "Disc changes" section; the release notes say what was changed. Version resources of the patched files are not touched |
| 4 | The name, the wordmark question, the trademark guidance and the courtesy note | Owner. The notices and notes say unofficial and not endorsed |
| 5 | The CC-BY-NC wallpapers are dropped or kept unchanged and credited | The full image's disc drops them from the live folder and from Setup's copy list, and `reactos.cab` is byte for byte the official one, so they are kept unchanged and credited in the disc's `NOTICE.txt`. The credits table is the official disc's. Whether that suffices is the owner's |
| 6 | Afterglow's clean-room record is confirmed | Owner |
| 7 | No Microsoft file is on the ISO or the installed disk | Nothing in the pipeline scans for Microsoft files, and no workflow check does. The disc is ReactOS's own files and ours; the owner confirms it |
| 8 | The off switches are documented and tested | Each patcher's off switch is documented in [boot-and-logon.md](boot-and-logon.md) and the recipe docs, and the ISO has `iso.setup_theme` and `iso.live_wallpapers` ([iso.md](iso.md)). The switches are not tested by a test of their own. Owner to confirm |
| 9 | Legal advice is taken, or the owner decides it is not needed | Owner |

### WineVDM (otvdm)

ReactOS 0.4.16 does not carry otvdm's files. It carries `winevdm_setup.exe` (3,304,645 bytes, SHA-256 `49d75b3d015569afb9da088a2e666fd4ca5d9ed4cd08cee38e94c14c747465e4`, an Inno Setup program) inside `i386/reactos.cab`, and Setup runs it silently to install otvdm into `Program Files\otvdm` (`dll/win32/syssetup/addons.c` and `boot/bootdata/packages/reactos.dff.in` in the 0.4.16 source). The program itself is not in the ReactOS source tree: `modules/optional` is filled in by the release build. So the build was identified from the installed files:

- `README.txt` and `otvdm.ini` are byte for byte those of otvdm v0.8.1 (GitHub release `v0.8.0`, assets `otvdm-v0.8.1.zip` and `otvdm-for-old-windows-v0.8.1.zip`). The binaries are not: `otvdmw.exe` and `krnl386.exe16` have the size of the v0.8.1 "old Windows" build but differ in a few bytes (their link time), and `user.exe16` and `vm86.dll` differ in size, so the build is a later one.
- The binaries' link timestamps are 2021-11-18, 02:51 to 02:52 UTC. Upstream's commit `bc73d62b3da399efc76796f659eff85e2e7e9a45` ("Thunk DefWindowProcA instead of WindowProc16 (#1054)") is dated 02:47 UTC that day, and there is no upstream commit between it and the next one on 2021-11-21.

So the build is otvdm at that commit: after the v0.8.1 tag, not a tagged release. The licence is GPL-2.0 (the `LICENSE` file installed beside it). The MinGW runtime DLLs it installs (`libgcc_s_dw2-1.dll`, `libstdc++-6.dll`, `libwinpthread-1.dll`) are under the GPL runtime exception. This is an inference from timestamps, not from a record kept by ReactOS: the owner should confirm it, or ask the ReactOS project which build it packaged. Wine Mono is not on the disc; Wine Gecko 2.40 (`wine_gecko-2.40-x86.msi`, SHA-256 `3cc26670b7f212dc8f3db92b26796df411aeff6892ef081bc461ebbff12fc02c`) is.
