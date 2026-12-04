# Boot and logon art

How the Afterglow logon banner and boot screen reach the image. The art itself (the vector masters, the palette and the renderers) lives in `liminal-hq/afterglow-themes` under `desktop/logon/` and `desktop/boot/`; this repository only applies it. Decisions: RL-27 to RL-30 in [decisions.md](decisions.md).

Each patcher takes a stock file from the golden disk, accepts only the exact ReactOS 0.4.16 file it was written for (a SHA-256 allow-list; any other file, a single changed byte included, is refused), checks Afterglow's rendered art against the sums Afterglow records, writes the new art over the old resource, and checks the result against a sum pinned in the code. The patched files are ReactOS code, so they stay in the work directory and on the image, never in git.

## Logon: `afterglow.logon`

ReactOS 0.4.16 draws every logon box (Welcome, Logon, "Please wait…", Security, Locked, Unlock, Change Password) with `msgina.dll` and two 24-bit bitmaps: the 413 × 72 banner (resource 20000) and the 413 × 5 bar (20001). The patcher renders Afterglow's `banner-a.svg` and `bar.svg` with Afterglow's `render.py`, writes each over its resource in place at exactly the same size and depth, recomputes the PE checksum, and installs the result as `ReactOS/system32/agmsgina.dll`. The stock `msgina.dll` stays on the disk.

The `afterglow-logon` registry file (`guest/reg/afterglow-logon.reg`, listed in the recipe's `settings.reg_files`) sets `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\GinaDLL` to `agmsgina.dll`, which winlogon loads instead of `msgina.dll`. The settings step refuses the file when the recipe does not also list the patcher, so the value never points at a file that is not there.

**Off switch.** Delete the `GinaDLL` value (or leave `afterglow-logon` out of `reg_files`): winlogon falls back to the stock `msgina.dll`. No other file changes.

**Setup bitmaps.** See [Setup and the live first page](#setup-and-the-live-first-page-afterglowsetup-art) below. The Shut Down dialog art is `afterglow.dialog-bitmaps`'s, and the cold-boot backdrop colours are below.

## Cold-boot colours: `afterglow.colours`

From the moment the display mode is set (1024 × 768) until `userinit.exe` runs for the signed-in user, the screen is drawn with the colour table built into `win32k.sys`, whose desktop colour is ReactOS's blue, RGB 58, 110, 165. In a private QEMU on the full image that was the whole screen for about half a second on every boot, with the "Loading your personal settings" box over it, between the black first frame and the Afterglow desktop. The registry cannot fix it: `win32k.sys` reads no `Control Panel\Colors` value, and `userinit.exe` (`SetUserSysColors`) applies only the signed-in user's `HKCU`, so setting `HKU\.DEFAULT` changes nothing (tried, and recorded in RL-57).

The patcher writes the nine values Afterglow's style file sets under `Control Panel\Colors` (the Dusk title colours, `Background`, `Hilight`, `HilightText`) over the same entries of the 31-entry table in a copy of `win32k.sys`, in place at the same size, and recomputes the PE checksum. The stock file must be the exact 0.4.16 `win32k.sys`, the stock table must occur once in it, and the result must match the sum pinned in the code (`rl pin --check` runs it, so a new Afterglow pin that moves a colour is caught). `smss` loads `win32k.sys` by a fixed name, so the patched copy replaces the file on the image; the golden disk keeps the stock one. Every other entry stays ReactOS's classic value, which the user's registry colours overwrite anyway.

**Off switch.** Leave `afterglow.colours` out of the recipe's `patchers.list`: the stock blue returns.

**Check.** `screendump` frames every 20 ms from power on show no frame with the stock blue: the boot logo's navy, one black frame at the mode set, the Afterglow navy with the settings box, and then the wallpaper. With the automatic logon off, a cold boot shows the Welcome box on the Afterglow navy (`#090e2a`) from the mode set until Ctrl+Alt+Delete, the Logon box on the same navy, then the wallpaper; logging off from a session shows the Welcome and Logon boxes over the user's wallpaper. No frame in any of these runs holds the stock blue.

## Boot: `afterglow.boot`

The kernel's boot screen is FreeLoader's menu, then the kernel's own logo at 640 × 480 in 16 colours. The patcher writes two files:

- **`ReactOS/system32/agntoskr.exe`**, a copy of `ntoskrnl.exe` with the Afterglow logo in bitmap 5. The stock logo is 190 × 224 in a 16,504-byte slot; the Afterglow logo is 414 × 366 (the most the "safe to turn off" screen can hold), 16 colours, RLE4-compressed to 11,288 bytes, so it is written over the slot and the resource's size field is lowered. The stock `ntoskrnl.exe` is untouched. The logo's 16 palette entries are the palette of the whole boot screen, which the kernel loads once and shows everything through, and the progress bar's box is kept empty.
- **`freeldr.ini`** on the installed disk (hidden and system attributes put back after the write). The first entry reads "ReactOS (Afterglow)", is the default and starts `Kernel=agntoskr.exe`; the stock entry stays as "ReactOS", one keypress down, and every other entry is unchanged. The menu is FreeLoader's minimal one (`MinimalUI=Yes`, a gold selection bar on black, countdown "Starting ReactOS (Afterglow) in %d s", 10 seconds). It shows no title and no FreeLoader credit line; attribution is carried by the entry name, the release notes and the docs.

**The VGA DAC truncates colours.** The display keeps only the top six bits of each channel, so the boot screen shows each palette colour as `(value >> 2) << 2`, with the two low bits set when the six-bit value is odd, not as drawn. The palette stores the design colours as they are; Afterglow's `palette.json` records both the stored and the shown value, and the boot-frame check below compares against the shown ones.

**Off switch.** Pick the stock entry in the boot menu, or leave `afterglow.boot` out of the recipe's `patchers.list`.

**The disc's menu and live boot.** The install CD and the remastered ISO share FreeLoader's `[Display]` keys, the gold selection bar on black of the installed menu (`isotree.apply_menu`), and their live entry starts `Kernel=agntoskr.exe` from `reactos/system32` (`isotree.apply_live_kernel`, with the `agntoskr.exe` this patcher writes), keeping the stock live entry as "stock boot logo" (RL-83). The disc's menu is still the minimal one, so it shows no title box. Booted in QEMU on 2026-12-03: the menu renders as above (the full entry list under "Please select the operating system to start" with a dark-yellow selection bar; `MinimalUI` shows no title box on the disc) and `Kernel=agntoskr.exe` with `/MININT` starts the live environment with the Afterglow boot logo. The installed system's menu, after the first logon, is the Afterglow menu with "ReactOS (Afterglow)" first.

**Two freeldr.ini files.** The install CD's menu (the installer's) is written while the golden disk is made (`rl install` rebuilds the disc from its tree) and is not touched here; this patcher edits the one on the installed disk. The patcher accepts only the file an unattended install leaves (after `rl install` puts back `DefaultOS=ReactOS` and `TimeOut=3`).

## Text-mode Setup colours: `afterglow.textmode`

Text-mode Setup (`usetup`, shipped on the disc as `smss.exe`) names its colours as VGA text attribute indexes: a blue background (1), grey text (7), a white status bar and menu bars (7), bright white highlights (15), a yellow progress bar (14) and red for errors (4). What those look like is set by the console driver `blue.sys`, which programs the VGA palette from a built-in 16-entry table. The patcher writes Afterglow's palette over that table in a copy of `blue.sys`, in place at the same size, and recomputes the PE checksum. Decisions: RL-77 to RL-77.3 in [decisions.md](decisions.md).

The driver writes only DAC entries 0 to 15, but stock attribute registers send index 6 to entry 0x14 and indexes 8 to 15 to entries 0x38 to 0x3F. The patcher also sets those nine registers to 0x06 and 0x08 to 0x0F, so every index shows its own colour. The stock file must be the exact 0.4.16 `blue.sys` (SHA-256 `cd5431d0…`), both tables must occur once in it, and the result must match the sum pinned in the code. The file on the disc (both copies) and the installed copy are the same bytes.

The palette is `reactos_liminal/textmode_palette.json`: navy background, cream text and bars, gold progress, a brighter gold highlight, ember red for errors, and Afterglow's Ember hues for the colours Setup does not draw. Each entry records its source, its 8-bit design colour, the six-bit DAC value and the colour the screen shows. The tests compute the contrast of each pair Setup draws from the shown colours: 4.5:1 for text and 3:1 for the progress bars.

**Limits.** 16 colours, six bits per channel, so each channel shows as `(value >> 2) << 2` with the low two bits set when the six-bit value is odd. No glyph, string or layout changes, and the CP437 box characters are ReactOS's. Rendering is not checked in this change; the screenshot guard for it is a separate package.

**Off switch.** Leave `afterglow.textmode` out of the recipe's `patchers.list` (the base recipes list it, RL-85.4): the stock blue returns, on the installed disk and on the disc.

## The boot guard

`tests/test_boot_qemu.py` (`pytest -m qemu`, never in CI) boots a built image in a private QEMU and takes `screendump` frames of the boot menu, the kernel logo, the start of the desktop and the logon screen:

- the menu frame must show the gold selection bar on a black screen;
- the kernel logo frame must hold the Afterglow logo at (113, 23), pixel for pixel through the DAC's colours, everywhere but the progress bar's box;
- the logon frame must hold the Afterglow banner, found by its first row, with no pixel different.
- no frame from the display mode being set to the settled desktop may show ReactOS's stock blue (58, 110, 165), which is what `afterglow.colours` removes (the guard fails on an image built without it).

Set `RL_TEST_IMAGE` to the built image. The test copies it, so the image is not written. Run it through `flock ~/.cache/reactos-liminal/qemu.lock` so only one QEMU runs at a time.

## Setup and the live first page: `afterglow.setup-art`

Three ReactOS programs draw the first things a person sees of the disc, and each carries ReactOS's own logo or panel. The art is Afterglow's (`desktop/setup/`, with the About banner and the logon bar reused); this repository writes it, guarded like the other bitmap patchers (RL-93).

| File | Where it is | Bitmaps | Shown on |
|---|---|---|---|
| `i386/reactos.exe` | the disc only; graphical Setup, the first stage, started by "Install ReactOS" on the live disc | 100 watermark (164 x 400), 101 header mark (49 x 49) | the Start, Finish and Abort pages (watermark), every interior page (header) |
| `ReactOS/system32/syssetup.dll` | the image, the second cabinet and the live disc's loose copy | 100 and 101 (the same two), 106 banner and 107 bar (413 x 72 and 413 x 5, Afterglow's About banner and logon bar) | the second stage's Welcome and Finish pages, the interior pages' header, and the "Please wait" status box |
| `ReactOS/system32/userinit.exe` | the image, the second cabinet and the live disc's loose copy | 100 the live logo (320 x 159, 24-bit) and 101 its 8-bit alpha mask | the live disc's language page and start page ("Run ReactOS Live CD" / "Install ReactOS") |

- **The patcher** reads the `bitmaps` rows of Afterglow's `map.json` for `syssetup.dll` and `userinit.exe`, renders each art folder with its own `render.py` (checked against that folder's `SHA256SUMS`), and writes with the functions `afterglow.dialog-bitmaps` uses. The stock file must have the SHA-256 in `reactos_liminal/setup_art.json`; a bitmap whose stock size or depth is not what the map says is refused, and the result must be the one pinned in `pins/icon-families.json`, family `setup-art`. `userinit.exe` is on every logon path, so its only change is the two bitmaps' bytes, in place, behind that guard. The theme previews (102 to 105) stay stock.
- **The watermark** is 24-bit over its 8-bit slot, so it goes in a new section the resource's entry points at (RL-93.3). The wizard draws it from the top: only rows 0 to about 314 show at 96 DPI, so nothing that matters sits below row 300 (RL-93.4).
- **`i386/reactos.exe`** is not on the image, so `rl iso` copies the two wizard bitmaps from the image's patched `syssetup.dll` into the stock program (step 6a of [the assembly](iso.md#assembly), RL-93.2). `rl pin` records the result from the official ISO.
- **The live disc** replaces the loose `reactos/system32/syssetup.dll` and `userinit.exe` by the existing rule for patched files (RL-84.4): only when the disc's copy has the patcher's stock sum. The installed system gets the same two files from the second cabinet, over `reactos.cab`'s.
- **Off switch.** Leave `afterglow.setup-art` out of `patchers.list` (it is in the base and compact recipes). Setup, the status box and the live pages return to ReactOS's own art on the image and on the disc; `rl iso` then leaves `i386/reactos.exe` stock and says so in `CHANGES.txt`. One switch covers all three files.
- **What stays ReactOS's.** The page texts ("Welcome to the ReactOS Setup Wizard", "ReactOS LiveCD"), the window icons (the ReactOS orb icon of `reactos.exe`), the theme previews and `welcome.exe`'s autorun banner. The status banner keeps ReactOS's copyright line.
- **Checked.** See [the Setup art evidence](#setup-art-evidence) for what was looked at in a running system and what was not.

### Setup art evidence

QEMU frames (not committed) of the published disc and of a throwaway copy of the built disk show the live lockup, graphical Setup's Start, interior and Abort pages, and the second stage's Welcome, interior, Finish and "Please wait" pages with Afterglow's art. Not verified: a first install the way a person runs it (the second stage was re-run on an installed copy), the pages between Welcome and Finish other than those listed, 120 DPI, depths below 24-bit, the 8-bit fallback, and any machine other than QEMU.
