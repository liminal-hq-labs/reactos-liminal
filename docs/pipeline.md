# Pipeline

The stages `rl` runs, what each keeps, and where. Everything large goes in the work directory (`--work`, `$RL_WORK`, `~/.cache/reactos-liminal`), never in the repository.

## `rl install`

An unattended install of the pinned ISO into a blank raw 4 GiB disk, in three private QEMU runs. Each run ends when the guest restarts or powers off itself.

1. **Text mode.** The derived install CD boots; setup partitions, formats, copies files and writes the boot loader. The installed `freeldr.ini` is then set back to `DefaultOS=ReactOS` and `TimeOut=3`, because an unattended install of this debug build writes a kernel-debugger entry with no menu delay.
2. **Graphical stage.** Setup registers components and restarts.
3. **First boot.** A `GuiRunOnce` line writes `ci: desktop` to the serial port and powers the guest off. The run counts as finished only when that marker is in the serial file and `explorer.exe` is on the disk.

The derived CD is the official disc rebuilt from its file tree (the work is in [iso.md](iso.md)): the official ISO is extracted, the menu text is set to "ReactOS (Afterglow)", the answers (`/i386/unattend.inf`, from `guest/unattend.inf.in` and the recipe's `[install]` table, any size) replace the stock file, `/freeldr.ini` makes Setup the default entry and `/i386/txtsetup.sif` starts the installer's kernel without the debugger. The tree is then written with the recipe's ISO writer (`-iso-level 4`, ReactOS's own flags, a hybrid boot record), checked, and the tree deleted. It takes about a second. `--in-place-iso` makes it the earlier way instead, by overwriting those three files of a copy at their own sizes; that fallback goes after one release.

**FreeLoader's naming rule.** FreeLoader reads only the primary volume descriptor, cuts each name at `;` and does not remove a trailing dot, so a disc whose names are `SYSTEM.;1` cannot load `system`. A disc for ReactOS must keep its names as given (`-iso-level 4`), and a name of 32 characters or more in a folder FreeLoader searches overflows its 32-byte buffer. `rl` refuses to keep a disc that breaks either rule.

The disk is raw because setup fails to install the FAT32 boot code on a qcow2 disk.

### The golden disk cache

The result is `golden/<recipe>-<key>.img` in the work directory. The key hashes the ISO's SHA-256, the rendered answers, the memory and disk size, how the install CD is made (the ISO writer's name and version, or the in-place patcher), and the files that run the install, so a disk is reused exactly while nothing that shapes it changes. `--force` installs again.

**What a golden disk fixes.** An install makes an identity that is not safe to rewrite afterwards: the volume serial, the MBR disk signature (which `MountedDevices` records), the machine SID (inside every profile key, the SAM and the security descriptors) and the install date. So the disk image is reproducible *against a golden disk*: the same golden disk and the same inputs give the same raw image, and a new install gives a different one everywhere those reach (RL-91). `rl manifest --golden-disk` records the golden disk's SHA-256 so a reinstall is visible. The install machine and the build machine report the CPU vendor `GenuineIntel` on every host (`-cpu pentium3,vendor=GenuineIntel`); under KVM `pentium3` alone keeps the host's vendor, so a golden disk made on an AMD runner met an Intel runner's processor as new hardware and grew `SYSTEM`. mtools writes the recipe's epoch (`SOURCE_DATE_EPOCH`, with `TZ=UTC`), not the host clock, into every file and folder it adds.

### Private machines

Each machine is a foreground child of `rl` in its own process group, and keeps `mon.sock`, `vm.pid`, `vm.json`, `vm.log`, `vm.err` and `serial.txt` in a `run-<time>-<pid>-<token>` directory of its own under the work directory, so two runs never share one; a successful run removes it and a failed one keeps it. It runs headless, has no network, and is stopped through its monitor, then SIGTERM, then SIGKILL, each sent only after `vm.json` is matched: pid, start time, boot id and the socket path on the command line. A pid that fails the match is left alone and a machine still alive after SIGKILL is an error. `vm.json` also records the machine, CPU, QEMU version and how the machine ended (guest shutdown, `rl` stopping it, or a QEMU failure). `rl install` holds `locks/install.lock`, so a second install in the same work directory is refused with the holder's pid and start time. Commas in a disk path are doubled for QEMU; a comma in the machine's own directory is refused. QEMU is started through a link named `vmbox`, which no tool that kills by process name will match. Screenshots are the monitor's `screendump`, converted to PNG, once a minute during a run; a timed-out stage keeps its last frame.

### Time

With KVM the three runs take about three to five minutes in all (`--stage-timeout` bounds each; 1,800 seconds with KVM, 7,200 without). Without KVM expect hours.

### Dry run

`rl install RECIPE --dry-run` prints the golden disk's path and key, whether it is cached, where the ISO would come from, each step and the three QEMU command lines. It downloads nothing, writes nothing and starts no process, so CI can test it.

## `rl image`

Turns the golden disk into the finished image in a fixed order: copy, patchers, trim, files, licences, settings. The golden disk is only read. Before the copy, any program the recipe's `[builds]` names is built from source (`afterfetch.exe`: `tools/afterfetch/build.sh` with its pinned Rust toolchain, `rust-src` and `rust-lld`, a few seconds) and its output is checked against the pinned SHA-256; the files step writes it. A build from another repository (the Afterglow savers: `scripts/build-scr.sh` at a pinned commit of `liminal-hq-labs/afterglow-savers`) is fetched into `WORK/builds/NAME` as the source tar GitHub serves for the commit, checked against `tar_sha256`, extracted once per commit with `tarfile`'s `data` filter (a member or link that leaves the tree is refused) and built there with `CARGO_TARGET_DIR=WORK/builds/NAME/target`; every output it lists must exist and match its pin. `rl fetch`, `rl lock`, `rl verify`, `rl key`, `rl pin --savers`, `rl build`, `rl manifest` and `rl licences` know it.

1. **Copy** the golden disk, sparse, to `images/<recipe>.img` in the work directory.
2. **Patchers** each take a stock file from the golden disk and yield a patched copy, which is written to the image. `afterglow.setup-art` writes the Setup wizard and live first-page bitmaps into `syssetup.dll` and `userinit.exe` ([boot-and-logon.md](boot-and-logon.md#setup-and-the-live-first-page-afterglowsetup-art)). `afterglow.pointers` patches a copy of `user32.dll` with Afterglow's own tool, which refuses any other file, and checks the result against the sum Afterglow records. `afterglow.start` writes `agexplorer.exe`, a copy of `explorer.exe` with Afterglow's Start orb (bitmap 143) and menu banner (bitmap 158) swapped in place for same-size, same-format DIBs that Afterglow's `desktop/start/render.py` draws from vector masters; it checks the stock file's SHA-256, each DIB against the sum Afterglow records and the result against its own pinned sum, and fixes the PE checksum. The stock `explorer.exe` stays; the settings step sets `Winlogon\Shell` to `agexplorer.exe`, so the way back is one value. `afterglow.colours` writes the Afterglow desktop and title colours into the system colour table of a copy of `win32k.sys` that replaces the stock file on the image (the screen before the logon is drawn with that table, not the registry's colours; RL-57). `afterglow.icons` patches a copy of `shell32.dll` itself: it renders Afterglow's icon set, replaces every group the map verifies, plus the few the tables add with new frames in a new section, and checks the result against the sum in `pins/shell32-icons.json` ([icon-survey.md](icon-survey.md)). `afterglow.cpl-icons` and `afterglow.program-icons` do the same for the Control Panel applets, the programs, the tray icons and the copies `agexplorer.exe` and `agmsgina.dll` (each on top of the patcher that wrote it, so `afterglow.start` and `afterglow.logon` are listed before them), `afterglow.dialog-bitmaps` writes the About, Log Off and Shut Down bitmaps of `shell32.dll`, `msgina.dll` and `agmsgina.dll` in place from the map's `bitmaps` list, `afterglow.dialog-icons` does it for the message-box icons of `user32.dll` on top of the pointer copy `afterglow.pointers` made (it must be listed after it), and `afterglow.toolbar-bitmaps` writes Afterglow's cells into the Explorer toolbar strips of `browseui.dll` in place; each file is guarded by its own stock hash and each result by `pins/icon-families.json`. `afterglow.textmode` writes the Afterglow palette over the 16-colour table, and the attribute registers that bypass it, in a copy of `blue.sys`, the console driver text-mode Setup draws through (RL-77; not in the base recipes yet). `afterglow.logon` and `afterglow.boot` write `agmsgina.dll`, `agntoskr.exe` and the Afterglow `freeldr.ini`, each checked against the stock file's hash and a pinned result ([boot-and-logon.md](boot-and-logon.md)).
3. **Trim** with the recipe's profile, then its `extra` lists ([trim.md](trim.md)); the plan and the report name each list (the compact recipe's own list removes the Logon ScreenSaver, RL-69), and the trim cannot remove a patched file or a licence file. The patchers know the trim and leave alone a file it removes, so the patch list is the same for every recipe.
4. **Files** ReactOS's stock wallpapers are removed first when the recipe says `wallpapers.replace_stock`; then the recipe's `[[files]]`, its Afterglow wallpaper ([recipes.md](recipes.md#wallpaper)) and the set of scenes it lists in `wallpapers.scenes` ([recipes.md](recipes.md#the-wallpaper-list)), the Afterglow style and pointer files, the `[[shortcuts]]`, and the stock desktop shortcuts it removes.
5. **Licences** `LICENSES/`, `NOTICE.txt` and `CHANGES.txt` are written to the root of the disk ([Licence files](#licence-files)).
6. **Settings** the build VM boots the image with a settings CD in drive D:, starts `APPLY.CMD` from the Run box (sent again until the script reports, because the first Run box after a boot is sometimes ignored; a lock file makes a second copy do nothing), and the script applies every registry file and the page file and shuts the guest down. `quiet.reg` is where the screensaver defaults live: no saver active and "Ask for password on resume" cleared (RL-69.1). The stage is checked twice, and a failure of either stops the build (RL-75): the guest's serial report, then the image's own hives. See [Checking the settings step](#checking-the-settings-step).

When the settings step has passed, `rl image` runs the recipe-aware audit of a complete image and fails on any blocking finding ([shortcut-audit.md](shortcut-audit.md#what-fails-the-audit)). `CHANGES.txt` is written again at that point, so "Settings applied" is true of the image and not of the request, and `IMAGE.settings.json` beside the image records what completed for `rl manifest --settings-result`.

`--no-settings` skips step 6, and its image is a development build: the audit is logged and does not fail the build; `--dry-run` prints the plan and runs nothing.

### The payload manifest

`rl image` writes `images/NAME.payload.json` beside the image: what the build wrote, patched and removed, read back from the finished image. The ISO builder and the parity check read it, so the disc and the disk cannot disagree. It is a sidecar like `NAME.settings.json`: promoted with the image, removed when a new build does not write one, and written for a `--no-settings` image too (with `registry.applied` false). The reader is `reactos_liminal/payload.py`; the schema is version 1.

The file is canonical JSON (sorted keys, two-space indent, one final newline, no timestamps, nothing machine-specific), so two builds of the same inputs give the same bytes.

```json
{
  "schema": 1,
  "recipe": {"name": "afterglow", "sha256": "…"},
  "lock": {"sha256": "…"},
  "files": [
    {
      "path": "ReactOS/system32/user32.dll",
      "sha256": "…",
      "size": 1234,
      "kind": "patched",
      "stock_sha256": "…",
      "source": {"kind": "patcher", "name": "afterglow.pointers"},
      "superseded": [{"sha256": "…", "source": {"kind": "patcher", "name": "afterglow.pointers"}}]
    }
  ],
  "removals": [{"path": "ReactOS/system32/sol.exe", "kind": "file", "by": "trim"}],
  "registry": {
    "applied": true,
    "files": [{"name": "display", "cd_name": "01_DISPL.REG", "sha256": "…"}],
    "values": [{"key": "HKEY_LOCAL_MACHINE\\…", "name": "…", "type": 4, "data": "hex", "source": "display"}]
  }
}
```

- **`files`** has one entry for every path the build wrote or patched, sorted by path. `path` is the guest path as it is on the disk (case kept, forward slashes, no leading slash). `sha256` and `size` are of the bytes read back from the finished image after the settings step, not of a patcher's intermediate file, so a later write that replaced a patched file shows its own hash. Paths are unique ignoring case.
- **`kind`** is `patched` (the path is on the stock disk, so the entry has `stock_sha256`), `added` (not on the stock disk), `generated` (`LICENSES/`, `NOTICE.txt`, `CHANGES.txt`) or `shortcut` (a `.lnk` the recipe makes, under the Administrator's `Desktop` or `Start Menu/Programs/FOLDER`).
- **`source`** says where the last writer got the bytes: `{"kind": "patcher", "name"}`, `{"kind": "recipe", "name"}` (the recipe key, such as `files[Quill/Q.EXE]`, `sounds.scheme`, `wallpapers.scenes[sunset]`, `settings.wallpaper` or `shortcuts[Quill]`), `{"kind": "afterglow", "name"}` (the style and pointer files) or `{"kind": "generated", "name"}`. `pin` is added when the source has one: the build's SHA-256 for a `built:` file, the Afterglow commit for Afterglow's files.
- **`superseded`** lists what a patcher produced for the path before a later write replaced it (the hash `CHANGES.txt` reports), so the two can be compared.
- **`removals`** is every path the build deleted and that is not on the final disk: `by` is `trim`, `stock-wallpapers` or `shortcut-removal`, `kind` is `file` or `folder`. Apply the removals first, then the files. A removed file that the build wrote again is not listed.
- **`registry`** is `applied` (the settings step ran and was read back), the ordered `files` the guest applied (each settings file by its recipe name and CD name, with the SHA-256 of the bytes on the settings CD) and the `values` that `regcheck.py` reads back after the run: full key, value name (empty for the default value), registry type number, the data in hex, and the settings file that wrote it. A later file's value wins, as in the hive. Without the settings step `files` and `values` are empty.
- **`recipe.sha256`** hashes the names and contents of the recipe files read (the recipe and every `extends`); **`lock.sha256`** hashes the canonical lock document the recipe resolves to, so a recipe or lock change shows without a path.

`CHANGES.txt` is checked against the manifest before it is written: the patched files, the added files and the removed paths it lists must be the ones the manifest holds, and a patched file's reported "after" sum must be its final hash or a `superseded` one. A disagreement fails the build.

**Cabinet split.** `payload.to_cabinet_payload` turns a manifest and a reader for the bytes into the `PayloadFile` items for `i386/afterglow.cab`. `patched`, `added` and `generated` files go in, each to its folder: a path under `ReactOS/` goes to the folder relative to the installation folder (`system32`, or `\` for the folder itself) and any other path to a root-relative folder (`\Sounds`). `shortcut` files stay out, because the profile folder they sit in does not exist until the first logon. A path the cabinet cannot carry is reported, not dropped silently: a file at the root of the drive (`NOTICE.txt`, `freeldr.ini`), a name Setup cannot take, two different files with one name (the cabinet is flat), and bytes that do not match the manifest's hash.

### Checking the settings step

A guest that exits does not prove its settings were written, so the host checks.

- **Guest report.** `APPLY.CMD` has a per-build nonce. It writes `apply: start NONCE`, then for each action `apply: status ACTION NONCE ERRORLEVEL` (ACTION is `reg:` and the registry file's CD name, such as `reg:01_DISPL.REG`, or `pagefile`), and `apply: done NONCE` only when every action reported 0. The host fails the stage on a non-zero or negative errorlevel, a missing status, a status or done line with another nonce, an action the host did not ask for, or no done line. A lock file, `C:\RLAPPLY.LCK`, makes a repeated Run box command report `apply: duplicate NONCE` and stop, so the actions run once.
- **Read-back.** The guest has shut down, so the host reads the image's hives with the reader the audit uses. Every value of every settings file the CD holds (the display mode, appearance and wallpaper style, the recipe's named files such as `quiet`, `watermark-off`, `afterglow-logon`, `regional-canada`, `pointer-defaults`, `ac97-preinstall`, `ac97-record-mic` and `ac97-volume-control`, the sound scheme, the shell selection, and Afterglow's style and pointer files) and the page file is compared with the hive: type and data, with a later file's value winning. `HKLM\SYSTEM\CurrentControlSet` is the control set `Select\Current` names; `HKCU` is the Administrator profile's `ntuser.dat`, the account the build VM is signed in to; `HKU\.DEFAULT` is the `DEFAULT` hive; `HKCR` is `SOFTWARE\Classes`. A missing hive, key or value, or a different one, stops the build with each line as `KEY\VALUE: expected X, found Y`. A line of a `.reg` file the reader cannot parse, a value over 16 KB and a key of another user's hive are logged or left out, not checked.
- **Audit.** The same values are checked again by `rl audit --recipe` ([shortcut-audit.md](shortcut-audit.md)), so a built image can be re-checked without a guest.

### Licence files

Written after the trim and the files, so the trim's protection of them is a guard and never a race. They are plain ASCII with Windows line ends, because ReactOS's Notepad reads the ANSI code page; the em dashes of the docs become hyphens, and a character that cannot be ASCII stops the build.

- **`LICENSES/`** holds `GPL-2.0.txt` and `LGPL-2.1.txt` (ReactOS and its Wine-derived code), and `Apache-2.0.txt` and `MIT.txt` (Afterglow's art and these tools). The official ISO carries no licence texts, so the first two are the SPDX texts held in `licences/`, each checked against the sum recorded in [`licences/README.md`](../licences/README.md); a changed file stops the build.
- **`NOTICE.txt`** says what the image is, that it is an unofficial remaster not endorsed by the ReactOS Project, the corresponding-source offer (the ReactOS tag and commit, WineVDM, this repository, and the archive each release attaches), the components and their licences, and the credits.
- **`CHANGES.txt`** is generated from the run: each patched file with its patcher and its SHA-256 before (from the golden disk) and after, the trim profile with each extra list and every removed path, the files the recipe and Afterglow added, and the settings applied.

`rl licences RECIPE --out docs/licences.md` writes the same facts as a Markdown page for the docs and the release ([licences.md](licences.md)). A test fails when the committed page is out of date.

### Afterglow

The Afterglow source is pinned by commit and by the SHA-256 of the uncompressed tar GitHub serves for it. `rl fetch` downloads it into the work directory, checks the pin, refuses unsafe archive paths and links, and extracts it. `rl image` builds the style with Afterglow's own scripts (needs `llvm-rc`, `lld-link`, and python3 with numpy and Pillow) and checks `afterglow.msstyles` against its pinned sum. `rl pin` moves the pin and refreshes every hash that follows from it, including the icon patchers' results; see [afterglow-pin.md](afterglow-pin.md).

## `rl verify` and `rl lock`

`rl lock RECIPE` writes `NAME.lock.json` beside the recipe: the pinned inputs as the recipe resolves them (the ISO and Afterglow pins), the SHA-256 of the rendered answers file, of the trim lists and of the recipe's `[[files]]` sources. Each recipe has its own lock: `afterglow.lock.json` for the full image and `afterglow-compact.lock.json` for the compact one. It holds nothing machine-specific and no time, so it is committed and the same everywhere.

`rl verify RECIPE` re-checks, and writes nothing and downloads nothing:

- **The pins against the work directory.** The ISO zip and the ISO in `dl/`, the Afterglow tar in `afterglow/<commit>.tar` (kept by `rl fetch` for this) and the built `afterglow.msstyles`. A file that is not there yet is `absent`, which passes unless `--require` names it (`iso-zip`, `iso`, `afterglow-tar`, `msstyles`); a file whose sum differs is `drift` and always fails. CI runs it after a cache restore, so a restored ISO is checked again before it is used.
- **The lock against the recipe.** Any key that differs is named (`inputs.reactos_iso.sha256: the recipe says …, the lock says …`). A pin edited without `rl lock` is drift.

## `rl iso`

`rl iso RECIPE` writes the remastered install ISO to `WORK/dist/NAME-remaster.iso`: the official ISO rebuilt from its file tree. The official disc is extracted (read only, empty folders kept), the menu text is set to "ReactOS (Afterglow)" (the default entry stays the live environment), `LICENSES/`, `NOTICE.txt` and `CHANGES.txt` are added from the finished image so the disc and the disk agree, and the tree is written with the recipe's pinned ISO writer: `-iso-level 4`, no Rock Ridge, no Joliet, no boot info table, the boot image `loader/isoboot.bin` with a load size of 4, and the hybrid boot record from `loader/isombr.bin`. File times and volume dates are the epoch (`$SOURCE_DATE_EPOCH`, else `[iso] epoch`), so two builds are byte for byte the same, on any filesystem (every file has its own sort weight and the writer is given the files in path order, RL-89). The disc is checked before it is kept: every name in the tree is on the disc exactly as given, FreeLoader finds every file it opens, no name in a folder FreeLoader searches is 32 characters or more, and the boot entry and hybrid record are right. The unattended answers are never on this disc: the tree's `unattend.inf` must be the stock file and Setup must not be the default entry, or nothing is written. The official ISO is only read, and the output may not be its path. v0.1.0 does not publish this disc (RL-11).

`rl key RECIPE` prints the paths and keys a CI cache uses (`iso_sha256`, `golden_key`, `afterglow_commit` and the paths they restore to) as `name=value` lines, and writes nothing.

## `rl parts`

Zeroes the free clusters of the image's FAT32 partition (deleted files leave their data behind), punches holes with `fallocate --dig-holes` so the image is sparse again, then writes `START-END.img.zst` for every chunk of the disk and `manifest.json`. The input image is not changed: the free clusters are zeroed on a sparse copy (`--zero-in-place` zeroes the image itself, the one destructive option). It refuses a golden disk, including a symlink or hard link to one.

- **Chunk size** is the recipe key `outputs.parts.chunk_size`, a power of two of at least 64 KiB, default 8 MiB; `--chunk-size` overrides it for a measurement. v86 fetches one whole part per read, so a smaller part transfers fewer wasted bytes on a cold read and a larger one needs fewer requests and compresses better. Pick by measurement: the Quill demo used 1 MiB.
- **Every chunk gets a file,** including all-zero ones (a few bytes each), because v86 asks for any chunk the guest reads. A short last chunk holds only the bytes it covers.
- **Level** is `outputs.parts.zstd_level` (default 19), run through the `zstd` command with one thread per part and four parts at a time. Parts are identical across runs.

### The normal form

After zero-free, on the same scratch copy (`outputs.disk.normalise`, default true; `--no-normalise`; it needs zero-free and a copy), `rl parts` puts the image into a normal form so two builds from one golden disk have the same raw SHA-256 (RL-91). The image in the work folder is not touched, so `rl compare`, `rl iso` and the payload manifest see what the guest left, and `parts/manifest.json` gets `normalForm: 1`. Every step is in place, at the same size:

- **Directory entries.** Create, access and modify time of every live entry, `.` and `..` included, is the recipe's epoch (`$SOURCE_DATE_EPOCH`, else `[iso] epoch`). Every deleted entry (the settings boot makes and deletes `PAGEFILE.SYS` and the apply script's `RLAPPLY.LCK`) keeps its deleted marker and is zeroed after it.
- **Hives.** `SYSTEM`, `SYSTEM.ALT`, `SOFTWARE`, `DEFAULT`, `SAM`, `SECURITY` and each `NTUSER.DAT` and `USRCLASS.DAT`: the base block's time, every key's last-write time and the profile load times (`ProfileList`, where one was set) and the Administrator's last logon (the `F` value in the SAM, where one was set) are the epoch, every free cell is zeroed and the checksum is recomputed. Nothing moves, so every offset stays valid. A hive whose two sequence numbers differ (dirty) or whose cells do not fit their bins stops the build with its path.

**What it leaves on purpose** (RL-91.1), so two builds from one golden disk may still differ in these three places, and a difference only there is expected (two builds from one golden disk differed in 95 sectors and 1,151 bytes of 4 GiB, all in these three, where the same pair before the normal form differed in 299 sectors): the volume GUIDs the mount manager names in `SYSTEM\MountedDevices` (time-based, new each boot), the bodies of the hives' `.LOG` files (stale dirty pages with the guest's times) and the event logs (`*.Evt`: the times of the records the settings boot adds, and the order of a few Service Control Manager records, which is a service start race). Each could be normalised, but a rewrite that ReactOS then rejects costs a boot, so each waits for its own boot test (a second boot, and v86). If raw equality ever slips elsewhere (a race in the settings boot that moves a hive cell or an allocated cluster), a tree-level digest (the sorted paths, attributes, sizes and content hashes, with each hive as its logical dump) is the next contract; `rl compare` already checks most of it.

On the compact image: 512 parts, 468 all zero, 48 MB compressed, about 22 seconds. The full image has far fewer all-zero parts and compresses to more.

### Checks before any write

Zeroing and every mutating `FatImage` call (mcopy, mmd, mdel, mattrib and the rest) run `fatcheck` first (RL-80). It refuses, with a message that names the rule and nothing written: a missing or unreadable MBR (`unsupported image`), a partition that is not at the offset in use, runs past the file or overlaps another, a boot sector with out-of-range geometry, a FAT too small for its clusters, a root cluster or FSInfo free count outside the data area, a cluster chain that leaves it, FATs that disagree while mirroring is on, and an image that is locked or that a machine in its folder is running. Free clusters come from the active FAT. The image's size is checked unchanged afterwards. It cannot make a damaged volume safe; it only stops a tool from acting on one.

## Safe outputs

`rl parts` and `rl image` never delete or replace anything until the new output is complete (RL-74).

- **Checked first.** Before any write, the input and output paths are resolved and compared. Refused: the same path; an output that holds the input or sits inside it; the repository; the work directory or a folder that holds it; the golden folder and any disk in it; a symlink or hard link to the input or to a golden disk; an existing folder or file that rl did not make. The chunk size, the tools and `--out` are checked before the image is read or zeroed.
- **RL-owned.** A folder is rl's when it is empty, holds `.rl-owned`, or holds the `manifest.json` that `rl parts` writes. An image file is rl's when it is in `WORK/images` or has a `NAME.rl-owned` sidecar beside it (`rl image` writes one next to an `--out` elsewhere). `--overwrite` replaces anything else, but never a protected path.
- **Staged.** The result is built in a sibling `.NAME.rl-stage-XXXX` and promoted by rename only when every step has finished: for `rl image`, after the patchers, trim, files, notices, settings and audit. A lock file `.NAME.rl-lock` holds the pid of the run; a lock whose process is gone is taken over.
- **Sidecars travel with the image.** `NAME.rl-owned`, the settings record `NAME.settings.json` and the payload manifest `NAME.payload.json` are written into the staging folder and renamed beside the image right after it; a settings record or payload manifest the new build did not write is removed, because it described the old image.
- **Recovery.** A file is replaced by one atomic rename. A folder is replaced by two, through `.NAME.rl-previous`; if a run dies between them, the next run puts the previous folder back (or removes the leftover when the new one arrived).
- **On failure** the previous output is untouched, the staging folder is kept for diagnosis, and the message names it. Remove it with `rm -r` when done.

## Comparing two images

`rl compare IMG_A IMG_B [--manifest PAYLOAD.json] [--reg FILE ...] [--allow ALLOWFILE] [--report FILE]` checks that two disks are the same Afterglow system: A is the reference (the `rl image` disk), B the one that should match (a disk installed from the install CD, [iso.md](iso.md)). Both are only read, through mtools. It refuses an image that is missing, that a QEMU process or an `rl` run has open, or that rl did not make (RL-79.2). Exit 0 means they match, 1 that something differs, 2 that the comparison could not be made.

**Must match:**

- **Paths.** The set of files and folders, less the allow-list. A path on one disk only is reported as "only in a" or "only in b".
- **Payload files.** The SHA-256 and size of each `files` entry of the payload manifest ([the payload manifest](#the-payload-manifest)), on each disk against the manifest. A shortcut is only looked for, because the first logon makes it again with its own times. A hash that is a `superseded` one is reported with the patcher whose version it is.
- **Removals.** Each path in the manifest's `removals` is absent from both disks, a folder with everything below it.
- **Registry values.** Each value in the manifest's `registry.values` and in each `--reg` file, read back from the hives of each disk (the same reader as the settings check). The value's type and data must be equal.
- **Winlogon, theme and sounds.** `Shell` and `GinaDLL` of Winlogon; the `ThemeManager` keys; `AppEvents\Schemes`. These are compared between the two disks, every value below the key.
- **`freeldr.ini`**, with line endings ignored.

**May differ** is `reactos_liminal/compare_allow.json`, one reason per pattern: the hive files and their logs, the paging file, Temp, Prefetch, `MountedDevices`, `Enum` and device keys, install dates, profile SIDs and the first-logon traces (`AGSETUP`). `.lnk` contents are not compared (only that the file is there), and the boot sector is not read. `--allow FILE` adds entries (`{"entries": [{"applies": "path" or "registry", "pattern": "...", "reason": "..."}]}`); a pattern ignores case, `*` matches any text, and a bad entry is refused (RL-79.1).

The text report gives the counts, what the allow-list suppressed and each mismatch with what was expected and what was found. `--report FILE` writes the same as JSON, sorted and without times, so two runs of the same images give the same bytes; the file is written through the safe-output rules above.

## `rl manifest`, `rl summary`, `rl hash`

`rl manifest RECIPE DIST` writes `DIST/build-manifest.json`: every file under `DIST` with its size and SHA-256 (the parts folder summed as one entry, its own `manifest.json` listed), the pinned ISO and Afterglow hashes, the hash of the rendered answers file, the trim profile, the patchers, the part size, the stage timings (`--timing`), the v86 version, and any consumer facts (`--input NAME=SHA256`, `--extra NAME=VALUE`). `--golden-disk FILE` records the golden disk's SHA-256 as `pinned.golden_disk_sha256`, and `--settings-result FILE` (the `IMAGE.settings.json` that `rl image` writes beside the image) is what makes the manifest say `settings.applied: true`; the build workflow passes both. The time is `$SOURCE_DATE_EPOCH` when set, so a manifest can be reproduced. `rl summary` turns it into a Markdown job summary, with the source and licence material publishing the image would need. `rl hash PATH --base DIR --out SHA256SUMS` writes `sha256sum`-format sums and `rl hash --check SHA256SUMS` checks them.

## v86

`tools/fetch-v86.sh` downloads the pinned v86 release (0.5.473) and its BIOS files into `$V86_DIR` (default `~/.cache/reactos-liminal/v86`), checking the package and every file against recorded SHA-256 sums and writing nothing if one differs. The saved state a v86 page restores works with one v86 build, so the version goes in the manifest.
