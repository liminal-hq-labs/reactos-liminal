# The install disc

How `rl` writes ReactOS install discs, and why it writes them the way it does. Two discs are made from the official ISO's file tree: the **install CD** that `rl install` boots (it carries the unattended answers and never leaves the work directory) and the **remastered ISO** that `rl iso` writes (the one that may be published). Both go through [`reactos_liminal/isobuild.py`](../reactos_liminal/isobuild.py) (the writer and its checks), the edits in [`isotree.py`](../reactos_liminal/isotree.py) and the assembly in [`iso.py`](../reactos_liminal/iso.py), which `rl iso` runs. The decisions are RL-54 and RL-85 in [decisions.md](decisions.md).

## Assembly

`rl iso RECIPE [--image FILE] [--out FILE] [--install-cd]` assembles the disc from the official ISO and the **finished image**: the image is the source of the disc's files (RL-85), so `rl image` comes first and `NAME.payload.json` sits beside the image. `rl iso` refuses a missing manifest, and one whose recipe digest or lock digest is not the current recipe's (a pin, a patcher or an `[iso]` setting changed since the image was built), and it refuses an image whose `CHANGES.txt` disagrees with the manifest. A recipe that trims the system (`trim.profile` other than `none`, or any `trim` removal in the manifest) is refused until the disc carries a trim (the compact image, planned). No patcher runs in `rl iso`: a patched file is the image's file, read through `mtools` and checked against the manifest's SHA-256, so nothing is patched twice. `afterglow.textmode` is the example: the manifest holds the one patched `blue.sys`, and `isolive.apply_live` writes it over both of the disc's copies (`i386/` and `reactos/`).

The steps run in this order; each is all-or-nothing in the module that does it, and the assembly stops at the first refusal.

| # | Step | What it does | What guards it |
|---|---|---|---|
| 1 | Extract | the official disc into a tree with `xorriso -osirrox` | the ISO must have the pinned SHA-256; `i386/txtsetup.sif`, `i386/unattend.inf`, `i386/reactos.inf` and `freeldr.ini` must be the stock 0.4.16 files |
| 2 | Second cabinet | `i386/afterglow.cab` and `afterglow.inf` from the manifest's patched and added files (`payload.to_cabinet_payload`) plus the first-logon files (`firstboot.build_agsetup`); the `Cabinet =` line in `txtsetup.sif`; `i386/agreg.inf` and its `[HiveInfs.Install]` line, so one `RunOnce` entry starts `AGSETUP.CMD` | every cabinet file's bytes against the manifest; two different files with one name; a root-of-drive file the cabinet cannot hold is listed (the first logon copies the notices) and any other refusal stops the build |
| 3 | `reactos.inf` | the stock wallpapers the image removed are taken out of `[SourceFiles]`, with the directory id read from `[Directories]` | the entry must occur once; the file must be stock |
| 4 | `[Shell]` | `i386/unattend.inf`'s `CustomDefaultThemeFile` names the Afterglow style (`[iso] setup_theme`, default `afterglow`; `stock` leaves it) | the image must hold the style; only `[Shell]` changes, and `[Unattend]` stays stock |
| 5 | Menu | `apply_menu` (Afterglow names, the `[Display]` colours), then `apply_live_kernel` (`Kernel=agntoskr.exe` and the stock live entry as `LiveImg_Stock`) from the image's `agntoskr.exe` | the new file is created, never written over; it runs after the menu edit |
| 6 | Live environment | `isolive.apply_live`: style, registry, the loose patched files (including both `blue.sys`), wallpapers (`[iso] live_wallpapers`), shortcuts | the disc's copy must be the patcher's stock file; the live `[Unattend]` stays stock |
| 6a | Graphical Setup | `i386/reactos.exe` (the first stage; the disc only) takes bitmaps 100 and 101 of the image's patched `syssetup.dll` (`iso.apply_setup_program`, `patch_setup_art.setup_program_bytes`); a manifest without `afterglow.setup-art` leaves it stock and says so | the stock program must be the 0.4.16 file (SHA-256); the image's `syssetup.dll` must be the manifest's, made by `afterglow.setup-art` from its stock sum and a pinned result (`pins/icon-families.json`, `setup-art`); the result must be the pinned `i386/reactos.exe`; written to a new file and renamed over the name (RL-84.5) |
| 7 | Text-mode check | both `blue.sys` files must be the manifest's file, and not one file | a hard link would have changed both through one name |
| 8 | Notices | `LICENSES/`, `NOTICE.txt` and `CHANGES.txt` from the image; `CHANGES.txt` gets a section "6. Disc changes" listing every edit above and the cabinet's files | the image must hold them |
| 9 | Checks and write | published disc: `check_no_answers`; install CD: the answers; then `write_iso` with the pinned writer and `[iso] volume` (`Afterglow` in the base recipe) | the name and boot checks above, before and after writing |
| 10 | Read back | the written disc is read: the added files are there, both `blue.sys` are the Afterglow file, `i386/reactos.exe` is the pinned Afterglow Setup program, and (published disc) the files read back from the disc pass `check_no_answers` again | |

The nonce of the first-logon run comes from the recipe digest, the lock digest and the manifest's files, so two assemblies of the same inputs agree. The stock `freeldr.ini` the first logon compares with is read from the build's golden disk (`--golden`, default the recipe's; a missing or different file leaves the boot menu replacement out of the script and says so in `CHANGES.txt`). The Afterglow files the settings need (`afterglow.reg`, `pointers.reg`) are built from the pinned Afterglow source as `rl image` does (`--afterglow-tarball`).

**Recipe.** `[iso]` holds `writer`, `volume`, `epoch`, `exclude_reg` (settings files left out of the live registry and the first logon), `live_wallpapers` (default true) and `setup_theme` (`afterglow` or `stock`, default `afterglow`). All are part of the lock, so changing one means building the image again. The lock also records the text-mode palette's SHA-256 when `afterglow.textmode` is listed, and `rl doctor` reports whether `gcab` (which writes the cabinet; `rl iso` needs it) and the pinned writer are installed.

**Reproducible.** The same inputs give the same disc, byte for byte, with the pinned writer and `gcab 1.6`, on any machine and any filesystem: the epoch is the only clock, the cabinet's file times are fixed, the nonce is derived and the layout follows the names alone (see [Reproducible](#reproducible)). Tests build the published disc and the install CD twice on a small synthetic tree and compare the bytes, and build one disc from trees assembled on different filesystems. The v86 disk image is not part of this promise ([below](#reproducible)).

## Why a rebuilt disc used to fail

An earlier rebuild with `xorriso -map` stopped in FreeLoader with "Could not load SYSTEM.ALT hive", and that was blamed on rebuilding. The cause is the names.

- **FreeLoader reads one tree.** It reads only the Primary Volume Descriptor's directory tree (`boot/freeldr/freeldr/lib/fs/iso.c`), never the version 2 descriptor, Joliet or Rock Ridge.
- **It compares names naively.** It cuts a name at `;` and compares with `_stricmp`, but does not remove the trailing dot that ISO 9660 levels 1 to 3 add to a name with no extension. A writer's default stores `system` as `SYSTEM.;1`, which is `SYSTEM.` to FreeLoader and never matches `system`. The live entry, the stock default, loads the hive `system` first and stops. Setup's own files all have extensions, so Setup still started, which hid the cause.
- **The official disc is ISO 9660:1999.** It is written by cdrtools `mkisofs -iso-level 4`, which stores names exactly as given: lower case, no version, no forced dot, up to 207 characters, spaces kept.
- **The 32-byte buffer.** FreeLoader copies a name into `CHAR Name[32]` with no bounds check, so a name of 32 characters or more in a folder it searches overflows its stack. The stock disc keeps its long names (to 92 characters) in `reactos/winsxs` and `Profiles`, which FreeLoader never searches.
- **What is not involved.** The boot sector reads the PVD itself and tolerates `;1`. El Torito, the boot info table and the volume label play no part: a disc labelled differently boots the same, and Setup finds its source from its own image path.

The older appended-session `rl iso` had a second problem: xorriso re-recorded the names of every file in the new session's tree under its own rules, so `Default User` became `Default_User` and the side-by-side manifests were cut to 30 characters, which would have broken the live environment's profiles and assemblies.

## The recipe

The flags are ReactOS's own (`boot/boot_images.cmake`):

```sh
TZ=UTC mkisofs -quiet -o out.iso -iso-level 4 \
	-publisher "ReactOS Project" -preparer "ReactOS Project" -volid ReactOS -volset ReactOS \
	-eltorito-platform x86 -eltorito-boot loader/isoboot.bin -no-emul-boot -boot-load-size 4 \
	-hide boot.catalog -sort bootfiles.sort -duplicates-once -no-cache-inodes tree
```

With cdrkit's `genisoimage`, `-eltorito-platform x86 -eltorito-boot` becomes `-b loader/isoboot.bin -c boot.catalog` and `-duplicates-once` is dropped (the disc is about 455 MB instead of 407 MB). Then a hybrid boot record is written over the first 512 bytes: `loader/isombr.bin`'s boot code, the boot image's LBA times 4 at offset 432, one active partition of type 0x96, and the image padded to a whole cylinder (what ReactOS's `isohybrid -b isombr.bin -t 0x96` does).

- **Never** `-R`, `-J` or `-boot-info-table`. FreeLoader reads neither extension, and the table overwrites boot code in `isoboot.bin` (the disc then hangs printing drive numbers).
- **Never xorriso as the writer.** Version 1.5.8 cannot write ISO 9660:1999, mangles long names and spaces, and aborts with a buffer overflow on names of 58 or more characters. xorriso only extracts the official disc (`-osirrox on`, which keeps empty folders).
- **The label is free.** `[iso] volume` sets it (default `ReactOS`).

## What `rl` checks

`write_iso` writes the disc beside its destination and moves it into place only when every check passes, so a disc FreeLoader cannot read is never left behind.

- **Before writing:** no name of 32 characters or more in a folder FreeLoader searches (the root, `loader`, `i386` and its `system32` folders, `reactos` and its `system32` folders); the boot image and the hybrid boot code are in the tree.
- **After writing:** every file and folder in the tree is in the Primary Volume Descriptor's tree under exactly its own name (no upper-casing, `;1`, trailing dot, cut or changed name, and nothing extra); every file FreeLoader opens (`loader/freeldr.sys`, `freeldr.ini`, `i386/txtsetup.sif`, `reactos/system32/config/system` and the rest) is found by FreeLoader's own comparison; the El Torito entry is no-emulation, x86, a load size of 4 sectors, at `/loader/isoboot.bin`; the hybrid record's offset 432 is the boot LBA times 4 and its partition type is 0x96.

## Reproducible

Two builds of the same tree with the same writer are byte for byte the same, whatever machine or filesystem the tree is on (RL-89): every file and folder time is the epoch (`$SOURCE_DATE_EPOCH`, else `[iso] epoch`), the volume descriptors' dates and the date of every directory record are the epoch (the records are rewritten after the writer finishes, because the root's parent record carried the clock's second on some runs), cdrtools' "MKI" sector (the build time and command line) is blanked, and the hybrid record has a fixed disk id. The two writers give different bytes from each other, so the recipe pins one (`[iso] writer`, `genisoimage 1.1.11`, the version Ubuntu 24.04 ships) and the lock file records it. `rl doctor` and `rl iso` report a different writer; the disc still boots the same. The golden disk's key names the writer that made the install CD, so a different writer builds a new golden disk.

**The layout is stable.** A writer places the data of files with equal sort weight, and the folders' own records, in the order it reads the source folder, and that order follows the filesystem (an ext4 hash seed, a tmpfs creation order). The same tree on another disk then gave a disc with identical files and metadata in different places, so a different SHA-256: the published `v0.1.0-rc.1` and `v0.1.0-rc.2` discs differ only this way. `isobuild.sort_file_text` now writes a `-sort` weight for every file: the boot catalogue, `loader/isoboot.bin` and `loader/isobtrt.bin` keep 4, 3 and 2, and every other file gets 1, 0, -1 and so on in the byte order of its path, so no two files tie. `path_list_text` hands the writer every file and every empty folder in the same order (`-graft-points -path-list`), so the writer builds the folders from that list and not by reading them. Files and folders are ordered by their names on the disc (level 4 keeps names as given, no Rock Ridge and no Joliet), so the order is the same as the order the writer sorts a folder's records in.

The release build writes the disc twice from one tree and a third time from a tree assembled on `/dev/shm` (`rl iso --scratch DIR`), and each must match the first. `tools/check-iso-stable.sh` writes one tree from a RAM disk and a disk copy with the pinned `genisoimage` 1.1.11 in an `ubuntu:24.04` container and compares the bytes; the default tests do the same with the writer installed.

**What is stable against its inputs.** The disc is, from the recipe's inputs alone. The v86 disk image is reproducible against a golden disk (RL-91): the same golden disk and inputs give the same raw-image SHA-256 once `rl parts` has put it into its normal form (`docs/pipeline.md`, "The normal form"), except for the volume GUIDs, the hive logs and the event logs, which it leaves alone on purpose. A new install of the golden disk gives a different image. The `rc.1` and `rc.2` parts tarballs differ inside `manifest.json` because they predate this. For the disk, `rl compare` (file for file) is still the check that holds across a reinstall.

## The two discs

| | Install CD (`rl iso --install-cd`; `rl install` makes its own) | Remastered ISO (`rl iso`) |
|---|---|---|
| Menu text | "ReactOS (Afterglow)" in the title and the entry names | the same |
| Default entry | Setup | the live environment, as stock |
| `i386/unattend.inf` | the rendered answers (they partition and format disk 0), with the same `[Shell]` style line | stock `[Unattend]`, with the `[Shell]` style line |
| `i386/txtsetup.sif` | Setup starts without the kernel debugger | stock apart from the cabinet and `agreg.inf` lines |
| Licence texts, `NOTICE.txt`, `CHANGES.txt` | the same | from the finished image, with the disc changes |
| Kept | in the work folder only (`rl iso` refuses another place) | `WORK/dist/NAME-remaster.iso` |

The two share every edit of the assembly and differ only in the answer files: `freeldr.ini`, `i386/txtsetup.sif` and `i386/unattend.inf` (a test asserts it). `check_no_answers` refuses to write the remastered ISO from a tree whose `[Unattend]` section of `unattend.inf` is not the stock one byte for byte, whose `UnattendSetupEnabled` is not `no`, that has a `[GuiRunOnce]` section, whose default entry is Setup, or that holds a name FreeLoader would overflow on. Both also share the menu's look: `apply_menu` adds the gold selection bar keys to `freeldr.ini`'s `[Display]` section (FreeLoader's 16 named colours only), and `apply_live_kernel` gives the live entry the Afterglow boot logo (`Kernel=agntoskr.exe`, the patched kernel written as a new file, since `ntoskrnl.exe` and `blue.sys` are hard links on the official disc) with the stock live entry kept as "stock boot logo" (RL-83). Every text edit is guarded: the stock file must be the exact one ReactOS 0.4.16 ships (an SHA-256 allow-list in `isotree.py`) and each line to change must occur once.

## The second cabinet

`isotree.apply_second_cabinet` adds a payload (`cabinet_payload.PayloadFile`: folder, name, bytes; `load_payload` reads the JSON form) as `i386/afterglow.cab` with `i386/afterglow.inf` beside it and one `Cabinet = afterglow.cab` line after `reactos.cab` in `txtsetup.sif`. Setup reads each `[Cabinets]` line in order, takes the file list from the `.inf` beside the cabinet (not from the cabinet itself), and the later cabinet's copy of a file wins, so the stock `reactos.cab` stays byte for byte as shipped.

- **Folders.** The `.inf` numbers the payload's folders from 1. A folder is relative to the installation folder (`system32\drivers`), or starts with `\` (`\Sounds`, `\LICENSES`), which Setup takes from the drive's root. One file may be listed under several folders and is stored once. A name with spaces is quoted in `[SourceFiles]`; Setup has not been run with such a name yet.
- **Names.** A cabinet is flat, so two different files with one name (without case) are refused, even for different folders.
- **Blocks.** `gcab -z` writes MSZIP blocks that each inflate on their own, which Setup's decoder needs; a test inflates each block with a fresh decoder. File times are the epoch and the time zone is UTC. The lock pins `gcab 1.6` and `rl doctor` reports another version; the cabinet works the same but its bytes differ.
- **The other edits** are guarded functions in `isotree.py`, each refusing a file that is not the stock 0.4.16 one (SHA-256) and a line that is not there exactly once: `add_cabinet_line`; `add_hive_inf`, which adds `AddReg = agreg.inf,AddReg` to `[HiveInfs.Install]` (text-mode Setup imports every line of that section from `i386/`, its HKCU lines going to `.DEFAULT`) with `agreg_inf(command)` writing `i386/agreg.inf` with one HKLM `RunOnce` entry; `remove_source_files`, which takes named entries out of `i386/reactos.inf`'s `[SourceFiles]` (write `name=id` for a file listed under several folders); and `edit_shell`, which edits lines of `unattend.inf`'s `[Shell]` section. `apply_second_cabinet` checks `txtsetup.sif` first, so run it before `apply_install`. The install CD's answers replace the whole of `unattend.inf`, so its own `[Shell]` comes from the answers.
- **Verified in a real Setup (2026-12-03).** The second cabinet copies: a name with spaces (`Aurora Light.bmp`) lands, a folder relative to the system folder gets its files, and the `RunOnce` entry fires. **A folder that starts with `\` (`\Sounds`, `\LICENSES`, `\Program Files\Internet Explorer`) does not work**: Setup 0.4.16 creates the folder and copies nothing into it, whichever way it is spelled (`\X`, `\\X`, `..\X` and `\.\X` were each tried). Only `\` itself (the system folder) is fine. So `rl iso` leaves such files out of the `.inf` and the first logon copies them (RL-85.9, "First logon" below).

## The live environment

Every boot of the disc's live environment runs syssetup's `InstallLiveCD`, which applies the visual style named by the loose `reactos/unattend.inf` (`[Shell] CustomDefaultThemeFile`) and processes `reactos/inf/syssetup.inf` `[RegistrationPhase2]` (which already has `AddReg=Classes`). The live files are loose in the disc tree, not inside `reactos.cab`, so `isolive.apply_live(tree, manifest, read, recipe)` edits them in place: it takes the image's payload manifest and a `read(path)` for its bytes, and does the following. Everything is checked first and a refusal writes nothing; a second run gives the same bytes.

- **Style.** `[Shell] CustomDefaultThemeFile` names `%WINDIR%\Resources\Themes\Afterglow\afterglow.msstyles`; the manifest's added files under `ReactOS/` (the style and its resources, the logon DLL, cursors) are added under `reactos/`. `[Unattend]` stays stock: `check_no_answers` refuses a `reactos/unattend.inf` whose `[Unattend]` section is not.
- **Registry.** `regtoinf.reg_to_addreg` writes the recipe's settings files (colours, scheme, wallpaper, Explorer settings, sounds scheme, regional formats) as an `[AfterglowLive]` section appended to `syssetup.inf`, with `AddReg = AfterglowLive` at the end of `[RegistrationPhase2]`. The recipe's `[iso] exclude_reg` lists the settings files to leave out; without it `ac97-preinstall` and `ac97-record-mic` (the card's driver instance and its record source) are left out; `ac97-volume-control` (a choice in the user's own hive, keyed by the mixer's name) is kept. The converter writes REG_SZ, DWORD, BINARY, MULTI_SZ and EXPAND_SZ, default values and value deletions; it refuses a deleted key, a QWORD, non-ASCII text and an empty MULTI_SZ string with the file and line. A string that starts `C:\ReactOS\` becomes `%10%\`.
- **Patched files.** Each manifest patched file that is loose on the disc (`msgina.dll`, `win32k.sys`, `explorer.exe`, `blue.sys`, the icon DLLs) is replaced when the disc's copy has the manifest's `stock_sha256`; otherwise the build stops and names each file that differs. Files that are only in `reactos.cab` are not touched. `blue.sys` is replaced in `i386/` as well (`patch_textmode.DISC_PATHS`).
- **Hard links.** `blue.sys` and `ntoskrnl.exe` are one file under two names on the official disc. A file is written to a temporary name and renamed over its target, so the other name is never changed through it.
- **Wallpapers.** `reactos/Web/Wallpaper` holds the manifest's scenes and nothing else (+46 MB with all 20; the stock set stays in `reactos.cab` and `NOTICE` credits it).
- **Shortcuts.** The recipe's shortcuts are written to `Profiles/All Users/Desktop` (or, for `place = "programs"`, `Profiles/All Users/Start Menu/Programs/FOLDER`) when what they run is on the disc; the stock links stay.
- **The Setup art.** `syssetup.dll` and `userinit.exe` are patched files like the others: the loose live copies are replaced because they have the stock sums, and the second cabinet carries both to the installed system. The live disc uses `userinit.exe`'s logo on its language and start pages (RL-93). `i386/reactos.exe` is step 6a, not a manifest file.
- **Not touched.** `reactos.cab`, the `i386/` answers, and every notice.

**Verified by a live boot (2026-12-03, QEMU).** The published disc's live desktop shows the Afterglow style (navy title bars, the gold Start button), the Dusk wallpaper and the Afterglow pointer, so `HKCU` during `InstallLiveCD` is the hive the live Explorer reads (`hkcu="HKU.DEFAULT"` is not needed), `%10%` expands in an `AddReg` string (the wallpaper is `%10%\Web\Wallpaper\Dusk.bmp`) and the style is picked up from `Afterglow\afterglow.msstyles`. Not checked: that a disc without `C:` shows the shortcuts' targets, and the live environment in VirtualBox or on real hardware.

## First logon

The second cabinet cannot carry what Setup writes itself: the registry hives, the user profiles and the installed `freeldr.ini`. `[GuiRunOnce]` runs only in unattended mode, which the published disc never is, so the disc takes another route (RL-81). `isotree.add_hive_inf` and `agreg_inf` add one HKLM `RunOnce` value, `AfterglowSetup`, whose command is `cmd /c %SystemRoot%\Afterglow\AGSETUP.CMD` (written `%%SystemRoot%%` in the `.inf`, because Setup's reader takes `%` as the start of a string key). `reactos_liminal/firstboot.py` makes the script and its files:

```python
files = firstboot.build_agsetup(recipe, manifest, nonce, read=read_image_file, stock_menus={"unattended": stock_bytes}, serial=False)
# files.payload: the PayloadFile list to add to the cabinet's payload
# files.run_once_command: for isotree.agreg_inf and apply_second_cabinet
# files.manifest_section: the "firstboot" section for the payload manifest (nonce, actions, log, marker, files)
```

The files go in the cabinet under `Afterglow` (the installation folder's `Afterglow`, so `C:\ReactOS\Afterglow`) and `Afterglow\lnk`, with 8.3 names (the cabinet has not been proved with a space in a name):

| File | What |
|---|---|
| `AGSETUP.CMD` | made from `guest/cmd/agsetup.cmd.in`; CRLF, ASCII |
| `01_DISPL.REG`, … | each file of `settings.settings_files` minus `[iso] exclude_reg`, named as the settings CD names them |
| `lnk\LNK01.LNK`, … | one link per recipe `[[shortcuts]]` entry, made with `lnk.make_lnk` (the payload manifest classes shortcuts as `shortcut`, outside the cabinet split, so the first-logon payload owns them); each is checked against the manifest's hash when the manifest lists it |
| `NOTICE.TXT`, `CHANGES.TXT` | the root notices, which the cabinet refuses at the drive's root; the script copies them to `C:\NOTICE.txt` and `C:\CHANGES.txt`. Taken through `read` and checked against the manifest |
| `FLS1.INI`, `FLA1.INI` | a captured stock `freeldr.ini` and the Afterglow menu `patch_boot.afterglow_menu` makes from it, one pair per variant. Only when `stock_menus` is given |

**What the script does.** It runs as the first user who logs on, with a lock file and a done file so a second copy does nothing. Each step is logged and reports `agsetup: status ACTION NONCE ERRORLEVEL`; the host reads the log with `settings.guest_problems(report, nonce, actions, "agsetup")` (`firstboot.check_report`). Where the build asks for it (`serial=True`) every line also goes to COM1; on a real machine the log is `C:\Afterglow\agsetup.log` and `C:\Afterglow\agsetup.done` (the nonce) marks a clean run, which the parity test reads from the disk. The nonce is per build and is in `files.manifest_section`, for the payload manifest's `firstboot` key (the manifest reader ignores keys it does not know).

1. **Registry files.** Every file in order. `regional-canada` runs only when the installed locale is 0409 or 1009: the script lists `HKLM\SYSTEM\CurrentControlSet\Control\Nls\Locale` (default value) and `HKCU\Control Panel\International` (`Locale`) into a file and looks for either with `find`. The wizard's Appearance page may apply a different theme until the script runs; the script's files override it.
2. **Page file.** The same `reg add` the settings run uses.
3. **Shortcuts.** The links are copied to `%USERPROFILE%\Desktop`, or to `%USERPROFILE%\Start Menu\Programs\FOLDER` (made first) for `place = "programs"` (the profile of the user who logs on, the folder `rl image` writes them to for the Administrator); the recipe's `remove_desktop_shortcuts` are deleted from that folder and from All Users' desktop.
4. **Root notices.**
5. **`freeldr.ini`.** Guarded like a patcher. The installed `C:\freeldr.ini` is compared byte for byte (`fc /b`) with each captured stock menu; only an exact match is replaced, after a backup and with the file attributes put back. A file that is already the Afterglow menu is left; anything else is left and logged `freeldr.ini unexpected`. Nothing is replaced unless `agntoskr.exe` is installed. `firstboot.freeldr_outcome` is the same decision on bytes and `cmd_freeldr_table` reads the order back from the script, so a test keeps the two equal. Stock menus are never committed (they are files ReactOS writes): the build reads the captured one from its own golden disk, and `firstboot.STOCK_MENUS` pins its SHA-256 and the Afterglow text's. Two variants are pinned: `unattended` (the golden disk's file, `patch_boot.MENU_STOCK_SHA256`) and `setup` (the file Setup writes, which a disc install leaves; `patch_boot.MENU_SETUP_SHA256`). The interactive install's file has not been captured, so only these two are accepted until its pair is added there.
6. **Restart.** A visible message, then `shutdown -r -t 10`, so `GinaDLL` and the shell take effect. A run with a failed action restarts as well; the log says what failed.

**Not C:\ReactOS.** Only the default system folder is supported. The script checks `%SystemRoot%`, logs it and, when it differs, skips the registry files, shortcuts and menu whose values name `C:\ReactOS` (their status is 0 with a `skip` line) instead of writing wrong values. The boot partition is assumed to be `C:`.

**Files outside the system folder.** Each file of a folder that starts with `\` (`\Sounds`, `\LICENSES`, `\Program Files\Internet Explorer`) is carried under `Afterglow\outside` and copied by `if not exist "C:\Sounds" mkdir ...` and `copy /y` (actions `outside:001`, ...), because Setup 0.4.16 copies nothing into such a folder.

**The menu Setup writes.** A disc install leaves the `freeldr.ini` Setup writes (the debugger entry as the default, no menu delay), not the golden disk's copy with the normal entry and delay put back. The script knows both (`STOCK_MENUS["unattended"]` and `["setup"]`) and gives the same Afterglow menu from each.

**Verified by a real first logon (2026-12-03, QEMU).** The `RunOnce` entry fires from a Setup-made profile, ReactOS's `cmd` runs the whole script (the chained `if defined X if not exist`, nested `if ... ( ... ) else ( ... )`, `set GO=` and `%VAR%` inside blocks, `if errorlevel` after `find`, `fc` and `copy`), every action reports 0 and `agsetup.done` holds the nonce, `fc /b` and `find` give the errorlevels the script reads, and `shutdown -r -t 10` restarts. After the restart the installed disk is the same system as the `rl image` disk: `rl compare` ends "The two images match" (1742 paths, 200 payload files, 213 registry values, `freeldr.ini`). Not checked: the interactive install's `freeldr.ini` (its pair is not captured), a locale other than 0409, a system folder other than `C:\ReactOS`, VirtualBox and real hardware.

## Using the fallback

`rl install --in-place-iso` makes the install CD the earlier way, by overwriting three files of a copy of the official ISO at their own sizes (`isopatch.py`). It stays for one release as a fallback and gives a golden disk of its own key. It does not apply to `rl iso`.

## Evidence

The investigation behind this (`ReactOS ISO rebuild investigation.md`, kept with the Quill notes in `~/Documents/Liminal HQ/Quill/`, with its prototype scripts and screenshots in `iso-rebuild-prototype/`) tried every recipe and booted each in QEMU:

| Recipe | Names in the PVD | Live entry |
|---|---|---|
| Stock disc | as given | boots |
| `xorriso -map`, defaults | `SYSTEM.;1`, 8.3 | "Could not load SYSTEM.ALT hive" |
| `xorriso -as mkisofs -R -J`, level 3 | `SYSTEM.;1` | hive error |
| xorriso with the compliance flags relaxed | `system`, but long names cut | boots, but `Default User` becomes `Default_User` |
| cdrtools `mkisofs` with ReactOS's flags | as given | boots |
| the same, plus the hybrid record | as given | boots, and as a hard disk |
| cdrkit `genisoimage`, level 4 | as given | boots |
| the same with `-boot-info-table` | as given | hangs before the menu |
| a rebuilt install CD with larger answers, a renamed menu entry and a second cabinet | as given | unattended install reached the desktop; the second cabinet's file replaced the stock one |

## Verifying an install

An install from the AGR ISO must give the same system as the disk image from `rl image` for the same recipe. `tests/test_iso_install_qemu.py` (marked `qemu`, never run in CI) drives it: it builds the unattended install CD with `rl iso --install-cd`, installs onto an empty disk in a private QEMU through text-mode Setup, GUI Setup and the first logon, waits for the `agsetup: done` serial marker and the restart, stops the machine through its own monitor, and runs `rl compare` on the `rl image` disk and the installed one with the payload manifest. It exits non-zero on any mismatch and leaves the JSON report. The test skips with a stated reason until `rl iso --install-cd` and the first-logon step exist. What `rl compare` checks, and what it lets differ, is in [pipeline.md](pipeline.md#comparing-two-images).

## Open risks

- **New names in the boot path** must be short. The check refuses 32 characters or more in a searched folder.
- **UEFI.** The 0.4.16 i386 disc has no EFI El Torito entry. If a later release adds `loader/efisys.bin`, add `-eltorito-alt-boot -eltorito-platform efi -eltorito-boot loader/efisys.bin -no-emul-boot`.
- **Real hardware and USB.** The hybrid boot record was proven in QEMU only.
- **Themed files in the second cabinet.** A file that Setup copies from `[SourceDisksFiles]` before the cabinets, or registers early, may need care; test each on an installed disk.
