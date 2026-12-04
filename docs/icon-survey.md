# Icon survey

Which icon groups in ReactOS 0.4.16's `shell32.dll` and other files the Afterglow icon set replaces, what frames each one holds, and how that follows Afterglow's `desktop/icons/map.json`. **Which groups are replaced is decided by the map**, not by the tables in this repository (see [How the map and the tables divide the work](#how-the-map-and-the-tables-divide-the-work)); the tables below are the survey of what the stock files hold, written when each group was first checked. The machine-readable table is [`reactos_liminal/shell32_icons.json`](../reactos_liminal/shell32_icons.json); `reactos_liminal/icon_survey.py` regenerates the frame columns from a stock file. How ReactOS chooses and draws folder icons (and why a folder never changes with its contents) is written up in the owner's "ReactOS folder icon behaviour" note; the facts this patcher depends on are repeated below.

The stock file is `shell32.dll` of the 0.4.16 i386 install, 10,935,296 bytes, SHA-256 `88858710130e8e97eecfc246e61dd1aaf45b410718f4b818be39a9a69a01cf72`. It holds 237 icon groups and 1,445 icon frames, every group has one language, and no two groups share a frame id (checked on the file).

## What the shell asks for

- **Sizes.** 16, 32 and 48 px, never 24. The desktop and the Icons view use 48; List, Details, the Explorer tree and Start menu submenus use 16; programs that load an icon at the system size get 32.
- **Folders.** A plain folder is group 4 whether it is empty or full; ReactOS does not look inside it. Only the Recycle Bin is content-aware (groups 32 and 33). The open folder (group 5) shows only in the common file dialog's Look in list and in regedit, because the tree and Browse for Folder are given the closed icon again.
- **Shortcut arrow.** Group 30 is the only overlay. The icon cache copies its colour pixels over the target's icon at the same size. Stock has no 48 px frame, so the 32 px arrow is stretched there; the Afterglow arrow has a real 48 px frame.
- **Registry.** `DefaultIcon` values name a group by negative id (`-16`, `-35`, `-235`) or by zero-based position (`shell32.dll,31` is group 32), so replacing the group in the file changes every consumer, including programs that load it by id.

## Groups replaced

Every group below is rewritten with three 32-bit frames (48, 32 and 16 px) from Afterglow's `ico/NAME.ico`. **core** rows are groups Afterglow's `map.json` names too; **extra** rows are verified here from the ReactOS source and the stock file but not yet named in Afterglow's map, and the patcher accepts them only because the table says so (it still refuses a map that puts the same icon in a different group).

| Group | Name | Used for | Stock frames | Afterglow icon | Tier |
|---|---|---|---|---|---|
| 4 | `IDI_SHELL_FOLDER` | Every plain folder: closed, the tree's selected state, the desktop, all views | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `folder` | core |
| 5 | `IDI_SHELL_FOLDER_OPEN` | Open folder; in 0.4.16 only the file dialog's Look in list and regedit | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `folderopen` | core |
| 7 | `IDI_SHELL_3_14_FLOPPY` | Floppy drive | `16@4 16@8 16@32 32@4 32@8 32@32 48@4 48@8 48@32` | `floppy` | extra |
| 9 | `IDI_SHELL_DRIVE` | Fixed disk | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `hdd` | extra |
| 10 | `IDI_SHELL_NETDRIVE` | Network drive | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `netdrive` | extra |
| 12 | `IDI_SHELL_CDROM` | CD-ROM drive | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `cd` | extra |
| 16 | `IDI_SHELL_MY_COMPUTER` | My Computer | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `mycomputer` | core |
| 18 | `IDI_SHELL_MY_NETWORK_PLACES` | My Network Places | `48@8 32@8 16@8 48@32 32@32 16@32` | `network` | core |
| 30 | `IDI_SHELL_SHORTCUT` | Shortcut arrow overlay, copied over the target's icon by the icon cache | `32@8 16@8 32@32 16@32` | `arrow` | core |
| 32 | `IDI_SHELL_EMPTY_RECYCLE_BIN` | Recycle Bin, empty | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `recycle` | core |
| 33 | `IDI_SHELL_FULL_RECYCLE_BIN` | Recycle Bin, full | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `recyclefull` | core |
| 35 | `IDI_SHELL_DESKTOP` | Desktop root in the tree and in file dialogs | `48@32 32@32 16@32` | `desktop` | core |
| 137 | `IDI_SHELL_CONTROL_PANEL3` | Control Panel | `48@8 32@8 16@8 48@32 32@32 16@32` | `controlpanel` | extra |
| 235 | `IDI_SHELL_MY_DOCUMENTS` | My Documents (desktop item and folder), Shared Documents | `48@4 32@4 16@4 48@32 32@8 16@8 48@24 32@32 16@32` | `mydocs` | core |
| 236 | `IDI_SHELL_MY_PICTURES` | My Pictures, Shared Pictures | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `mypictures` | core |
| 237 | `IDI_SHELL_MY_MUSIC` | My Music, Shared Music | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `mymusic` | core |
| 238 | `IDI_SHELL_MY_MOVIES` | My Videos, Shared Videos | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `myvideos` | core |
| 512 | `IDI_SHELL_WEB_BROWSER` | The Internet Browser desktop item (`DefaultIcon` `shell32.dll,-512`) | `16@8 32@8 48@8 16@32 32@32 48@32` | `browser` | extra |

Frames are `size@bits per pixel`, in the stock order.

## Groups left as ReactOS draws them

Two `shell32.dll` groups are left alone, and each has a `reason` row in `shell32_icons.json`: 29 (the share hand, never drawn by 0.4.16) and 31 (the folder-wait icon, unused by 0.4.16). Every other group the survey lists is replaced, because Afterglow's icon set v2 draws the removable drive (8), the RAM disk (13), Favourites (44, 322), the CSIDL_DRIVES folder (43), the NetHood folder (15), the items under Entire Network (172), the not-connected drive (54), Log Off (45, 325) and the video, audio, batch and `.ini` file types (224, 225, 153, 151) that earlier icon sets did not.

## How the map and the tables divide the work

Afterglow's `map.json` says, for each of its icons, which ReactOS resource it replaces: a module and an icon group (or, for the Explorer toolbar, the four bitmap strips and a cell), with more resources under `also`. A resource is null unless Afterglow verified it against the ReactOS 0.4.16 source and the stock file, so nothing is guessed. The patchers read it on every run:

- **`afterglow.icons`** replaces every `shell32.dll` group the map names, `also` entries included.
- **`afterglow.cpl-icons` and `afterglow.program-icons`** replace every group the map names for each file listed in `icon_families.json`: the Control Panel applets, the programs (`cmd.exe`, both `notepad.exe` files, `regedit.exe`, `taskmgr.exe`, `eventvwr.exe`, `devmgmt.exe`, `servman.exe`, `msconfig.exe`, `clipbrd.exe`, `kbswitch.exe`, `utilman.exe`, `sndvol32.exe`, `wusa.exe`, `fontsub.exe`), the libraries (`cabview.dll`, `shimgvw.dll`, `netshell.dll`, `devmgr.dll`, `stobject.dll`) and the copies that carry a stock file's resources: `explorer.exe` and `agexplorer.exe`, `msgina.dll` and `agmsgina.dll`.
- **`afterglow.dialog-bitmaps`** writes the bitmaps of the map's `bitmaps` list ([Dialog bitmaps](#dialog-bitmaps)).
- **`afterglow.dialog-icons`** replaces every `user32.dll` group the map names (the message-box icons and the default program icon), on top of the pointer copy ([Message-box icons](#message-box-icons-in-user32dll)).
- **`afterglow.toolbar-bitmaps`** replaces every `browseui.dll` cell the map names for strips 214 to 217.

The tables in this repository hold only what the map cannot say: the SHA-256 of each stock file that guards its patch, the strip sizes, the frames each group holds, and any group the map does not name that is replaced anyway (`afterglow` on a row, which the map overrides if it later names that group) or left alone (`reason`). A new icon set, such as a redrawn drive icon or a hand-tuned 16 px frame, is therefore a new Afterglow pin and `rl pin` ([Afterglow pin](afterglow-pin.md)), with no code or table change. A group the map verifies that the stock file lacks, or whose frames are all shared with another group, stops the build rather than being skipped. A group with fewer than three frame ids is fitted ([Groups with one or two frames](#groups-with-one-or-two-frames)).

Two groups changed icon when the map became the source: group 20 (the Programs folder by id) is now `programsfolder`, and group 21 (the Recent folder) `recent`, as the map names them; the Start menu entries 326 and 327 keep `programs` and `documents`.

## What the patcher does with the frames

- The stock group lists nine frames (three sizes at 4, 8 and 32 bits per pixel) in most cases. The new group lists three, 32-bit only, and each takes the id of a stock 32-bit frame of the same size; the other ids stay in `.rsrc` unreferenced. Afterglow supplies no 4 or 8 bit frames, so a 256-colour or 16-colour display would pick the 32-bit frame and dither; the demo and the v86 build run at 32 bits per pixel.
- The groups with fewer than three ids (none today) would need the directory to grow, and are refused.
- The new bytes go in a new `.agico` section at the end of the file, and the data entries are pointed at it. The resource directory is not rewritten, so nothing else in the 7.4 MB `.rsrc` moves. The PE checksum is recomputed and checked on the stock file first (the algorithm reproduces the stock value `0xa6e850`).
- The 16 px frames are whatever Afterglow's `render.py` writes: the hand-tuned frames of icon set v2 where Afterglow has drawn them, the scripted render of the 16 px master elsewhere. A later redraw is picked up by moving the Afterglow pin and running `rl pin`.

## Phase 2: the rest of the system icons

The same survey method, run on the other files of the 0.4.16 install (the stock files are the ones on the golden disk). Every file is guarded by its SHA-256; the machine-readable tables are [`reactos_liminal/icon_families.json`](../reactos_liminal/icon_families.json) (groups), [`reactos_liminal/bitmap_strips.json`](../reactos_liminal/bitmap_strips.json) (bitmap cells) and the phase 2 rows of `shell32_icons.json`. Each icon is replaced only where the table, the ReactOS source and the stock file agree.

### Explorer toolbar

The Explorer toolbar images are four `RT_BITMAP` strips in `browseui.dll`: 214 (24 px cells, normal), 215 (24 px, hot), 216 (16 px, normal) and 217 (16 px, hot). Each is 47 cells (1128 × 24 and 752 × 16), 32 bits per pixel with straight alpha, loaded as an image list by `toolsband.cpp` (`ImageList_LoadImage` with a cell width of 0, so the cell is as wide as the strip is tall, and the mask colour magenta unused because the bitmaps carry alpha). The cell numbers are the `*ImageIndex` constants in that file. The other strips in `browseui.dll` are the Go button (230, 231, 20 × 20), the brand band (240) and a 39 × 11 bitmap (545). `shdocvw.dll` borrows strip 216 for the Favourites band. `shell32.dll` holds strips 204 to 207 and 225 to 228, which nothing in 0.4.16 loads. `comctl32.dll` holds the standard toolbar strips (120, 121, 124, 125, 130, 131: 16 and 24 px, 32 bits) that applications request with `IDB_STD_*`; they are shared by every program, so they are listed but not replaced.

| Cell | Button | Afterglow icon |
|---|---|---|
| 0 | Back | `back` |
| 1 | Forward | `forward` |
| 8 | Undo | `undo` |
| 10 | Delete | `del` |
| 17 | Search | `search` |
| 22 | Views | `views` |
| 28 | Up one level | `up` |
| 43 | Folders | `folders` |
| 44 | Move to | `move` |
| 45 | Copy to | `copy` |
| 46 | Folder Options | `folderopts` |

The table above is the first set. Afterglow's map now also verifies cut 5, copy to clipboard 6, paste 7, favourites 2, properties 15, map drive 29 and disconnect 30, and the patcher replaces those too; 18 cells in all. The rest have no Afterglow icon and stay as ReactOS draws them. Afterglow renders 16, 32 and 48 px only, so the 24 px cells are the 48 px frame halved with an integer, alpha-weighted 2 × 2 average; the hot strips get the same cells as the normal ones because Afterglow draws no hot state. The patcher writes the cells in place, so each strip keeps its id, size and depth; it refuses a strip that differs.

The Go button beside the address bar is not a strip cell. It is a pair of 20 × 20, 32-bit bitmaps of its own, `browseui.dll` 230 and 231 (`IDB_SHELL_GO` and `_HOT`), listed in the `bitmaps` of the map (the icon `go`, art `bmp/go.bmp`). The toolbar patcher writes the art over each stock bitmap in place (1,640 bytes each, the same length), after the strips; the strips' cells are the same bytes with or without it, and Afterglow draws no hot state, so both take one image.

### Control Panel applets

The Control Panel folder asks each applet for `CPL_INQUIRE`'s `idIcon` and loads the icon from the `.cpl` by that resource id (`CControlPanelFolder.cpp`, negative icon index), so the groups below are what it shows. Where an applet's source has a second theme-compatibility id both are replaced.

| File | Group | Applet | Stock frames | Afterglow icon |
|---|---|---|---|---|
| `access.cpl` | 110 | Accessibility Options | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `access` |
| `appwiz.cpl` | 1500 | Add or Remove Programs | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `addremove` |
| `console.dll` | 40 | Console (not in the map; see above) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `console` |
| `desk.cpl` | 40 | Display | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `display` |
| `desk.cpl` | 100 | Display (theme-compatibility id) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `display` |
| `hdwwiz.cpl` | 100 | Add Hardware | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `addhw` |
| `inetcpl.cpl` | 100 | Internet Options | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `inetsettings` |
| `intl.cpl` | 200 | Regional and Language Options | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@8` | `regional` |
| `main.cpl` | 100 | Mouse | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `mouse` |
| `main.cpl` | 200 | Keyboard | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `keyboard` |
| `main.cpl` | 300 | Printers (folder shortcut) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `printers` |
| `main.cpl` | 400 | Fonts (folder shortcut) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `fonts` |
| `main.cpl` | 500 | Administrative Tools (folder shortcut) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `admintools` |
| `mmsys.cpl` | 3004 | Sounds and Audio Devices | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `sound` |
| `powercfg.cpl` | 100 | Power Options | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `power` |
| `sysdm.cpl` | 50 | System | `48@8 32@8 16@8 48@32 32@32 16@32` | `system` |
| `timedate.cpl` | 1 | Date and Time | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `datetime` |

`joy.cpl` 102 (Game Controllers), `telephon.cpl` 100 (Phone and Modem) and `usrmgr.cpl` 40 and 100 (User Accounts) are patched by `afterglow.map-icons` (below). `ncpa.cpl` is a stub with no resources (Network Connections shows `netshell.dll` group 100). `openglcfg.cpl` (OpenGL Configuration) and `wined3dcfg.cpl` (WineD3D Options) are on the full image but Afterglow's map names neither, so they keep their stock icons until Afterglow draws and verifies them. The inner icons of the applets' own dialogs (mouse speed, battery states, sound events and so on) are not applet icons and are not replaced.

### Start menu, file types and the rest of shell32

The classic Start menu asks `shell32.dll` for its icons by id (`CStartMenu.cpp`), the Control Panel and Start Menu folder icons are registry `DefaultIcon` values that name shell32 groups, and the file types whose `DefaultIcon` is `shell32.dll,-N` (`boot/bootdata/hivecls.inf`) take theirs from the groups below. The table lists the groups added in phase 2.

| Group | Name | Used for | Stock frames | Afterglow icon |
|---|---|---|---|---|
| 1 | `IDI_SHELL_DOCUMENT` | Generic document | `48@8 32@8 16@8 48@32 32@32 16@32` | `doc` |
| 3 | `IDI_SHELL_EXE` | Programs without an icon of their own (.exe, .com) | `48@8 32@8 16@8 48@32 32@32 16@32` | `program` |
| 20 | `IDI_SHELL_PROGRAMS_FOLDER` | Programs folder (by id) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `programs` |
| 21 | `IDI_SHELL_RECENT_DOCUMENTS` | Recent folder | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `documents` |
| 22 | `IDI_SHELL_CONTROL_PANEL` | Control Panel in the Start menu and the Control Panel folder | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `controlpanel` |
| 23 | `IDI_SHELL_SEARCH` | Search | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `search` |
| 24 | `IDI_SHELL_HELP` | Help files (.hlp) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `help` |
| 38 | `IDI_SHELL_PRINTERS_FOLDER` | Printers folder (CSIDL) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `printers` |
| 39 | `IDI_SHELL_FONTS_FOLDER` | Fonts folder | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `fonts` |
| 40 | `IDI_SHELL_TSKBAR_STARTMENU` | Taskbar and Start Menu; the Start Menu folder | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `taskbarstart` |
| 138 | `IDI_SHELL_PRINTER2` | Printers (registry DefaultIcon of the Printers item) | `48@8 32@8 16@8 48@32 32@32 16@32` | `printers` |
| 152 | `IDI_SHELL_TEXT_FILE` | Text files (.txt) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `text` |
| 154 | `IDI_SHELL_SYSTEM_FILE` | System files (.dll, .sys, .cpl, .drv, .ocx) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `library` |
| 155 | `IDI_SHELL_FONT_FILE` | Font files (.fon, .fnt) | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `font` |
| 156 | `IDI_SHELL_TT_FONT_FILE` | TrueType and OpenType font files | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `font` |
| 210 | `IDI_SHELL_FOLDER_OPTIONS` | Folder Options | `48@32 48@8 48@4 32@32 32@8 32@4 16@8 16@32 16@4` | `folderopts` |
| 257 | `IDI_SHELL_NETWORK_CONNECTIONS2` | Network Connections in the Start menu | `48@4 32@4 24@4 16@4 48@8 32@8 24@8 16@8 48@32 32@32 24@32 16@32` | `netconn` |
| 323 | `IDI_SHELL_SEARCH1` | Start menu: Search | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `search` |
| 324 | `IDI_SHELL_HELP2` | Start menu: Help and Support | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `help` |
| 326 | `IDI_SHELL_PROGRAMS_FOLDER1` | Start menu: Programs | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `programs` |
| 327 | `IDI_SHELL_RECENT_DOCUMENTS1` | Start menu: Documents | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `documents` |
| 328 | `IDI_SHELL_RUN1` | Start menu: Run | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `run` |
| 329 | `IDI_SHELL_SHUTDOWN1` | Start menu: Shut Down | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `shutdown` |
| 330 | `IDI_SHELL_CONTROL_PANEL1` | Start menu: Settings | `48@32 48@8 48@4 32@32 32@8 32@4 16@32 16@8 16@4` | `settings` |

### Programs and file types

The desktop and Start menu programs carry their own icon groups, and a few file types take theirs from a program or a library (`shimgvw.dll` for images, `cabview.dll` for cabinets). The file types set by `DefaultIcon` registry values are not edited: the values name groups that this patcher changes.

| File | Group | Used for | Stock frames | Afterglow icon |
|---|---|---|---|---|
| `cmd.exe` | 1 | Command Prompt | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `cmd` |
| `notepad.exe` | 521 | Notepad | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `text` |
| `iexplore.exe` | 1 | Internet Browser program | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `browser` |
| `cabview.dll` | 1 | Cabinet (.cab) files | `48@24 32@8 16@8 48@32 32@32 16@32` | `archive` |
| `shimgvw.dll` | 1 | Image files: .jpg, .emf, .wmf | `16@8 24@8 32@8 48@8 16@24 24@24 32@24 48@24 16@32 24@32 32@32 48@32` | `image` |
| `shimgvw.dll` | 2 | Image files: .bmp | `48@8 32@8 24@8 16@8 48@32 32@32 24@32 16@32` | `image` |
| `shimgvw.dll` | 5 | Image files: .gif, .png | `48@8 32@8 24@8 16@8 48@32 32@32 24@32 16@32` | `image` |

`netshell.dll` group 100 (Network Connections folder, the `also` entry of `netconn`) is patched too. `iexplore.exe` group 1 (the Internet Browser program, Afterglow `browser`) is patched too, because the `base` trim keeps that file (RL-40). `rapps.exe` group 10 (the Applications Manager, Afterglow `appmanager`) is patched too, because the `base` trim keeps that file (RL-42). Stock group 10 holds the nine frames `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32`, and the map verifies it against the source and the binary.

### Icons the map does not name yet

Two icons Afterglow draws are on the image under resources the map still lists as `null` or does not name, found by booting the image and following the registry back to the file. Each is verified here from the ReactOS 0.4.16 source and the stock file, and listed in this repository's tables (RL-39.5); once Afterglow's map names them the table rows are redundant and the map wins.

| Icon | Resource | Evidence |
|---|---|---|
| `browser`, the **Internet Browser** icon on the desktop | `shell32.dll` group 512 (`IDI_SHELL_WEB_BROWSER`) | The desktop item is the CLSID `{871C5380-42A0-1069-A2EA-08002B30309D}` ("Internet Browser"), not a shortcut file, and its `DefaultIcon` in the stock `SOFTWARE` hive is `%SystemRoot%\system32\shell32.dll,-512`. `shresdef.h` defines `IDI_SHELL_WEB_BROWSER` as 512 and `icon_res.rc` binds it to `res/icons/512.ico`. The stock group holds `16@8 32@8 48@8 16@32 32@32 48@32`, three ids of its own. The map names `browser` only for `iexplore.exe` group 1, which is the program's own icon (the window and a program shortcut), not this desktop item |
| `console`, the **Console** Control Panel applet | `console.dll` group 40 (`IDC_CPLICON`) | `dll/cpl/console/resource.h` defines `IDC_CPLICON` as 40, `console.rc` binds it to `res/terminal.ico`, and `console.c` answers `CPL_INQUIRE` with `idIcon = IDC_CPLICON`. The stock `console.dll` (SHA-256 `cf5e98424dbc0204f3aabe43c277ae64e3e637943020d966445dce6707b6793f`, in `ReactOS/system32`, which the Control Panel loads as an applet) holds one group, 40, with `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32`. The map has `console` with a `null` resource; the Command Prompt shortcut shows the Afterglow terminal because that is `cmd.exe` group 1 (`cmd`), a different icon |

### Message-box icons in `user32.dll`

`user32.dll` draws the message-box icons from its own groups: `IDI_EXCLAMATION` (101), `IDI_QUESTION` (102), `IDI_HAND` (103, the error icon) and `IDI_ASTERISK` (104), and `IDI_APPLICATION` (100), the default program icon. The map verifies all five against the source and the binary (`warning`, `question`, `error`, `info` and `program`), and `afterglow.dialog-icons` replaces whatever groups the map names for `user32.dll`, so the ids are not written anywhere in this repository. The stock file (SHA-256 `8ddd64afb96b576f899e3d73ea3a44355474f6c74a3ccd3ff75caa696b711958`, 1,604,096 bytes, the one Afterglow's own pointer tool accepts) holds:

| Group | Name | Stock frames | Afterglow icon |
|---|---|---|---|
| 100 | `IDI_APPLICATION` | `32@8 16@8 32@32 16@32` | `program` |
| 101 | `IDI_EXCLAMATION` | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `warning` |
| 102 | `IDI_QUESTION` | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `question` |
| 103 | `IDI_HAND` | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `error` |
| 104 | `IDI_ASTERISK` | `48@4 32@4 16@4 48@8 32@8 16@8 48@32 32@32 16@32` | `info` |

A message box draws its icon at 32 px; 16 and 48 px frames serve captions and task switching. Group 100 has no 48 px frame in the stock file, so the new group takes the third stock frame id it owns. Group 105 holds nine frames too and is not named by the map, so it stays.

`afterglow.pointers` writes the same file, from the stock copy, with the Afterglow pointers. `afterglow.dialog-icons` therefore starts from the copy that patcher leaves in the build's scratch directory and not from the golden file (`base` in `icon_families.json`), so one `user32.dll` carries both. It must be listed after `afterglow.pointers`, which the recipe loader enforces. The stock file is still checked against its SHA-256, and the pin is keyed by the digest of the icons plus the SHA-256 of that base copy, so a change to either needs `rl pin`.

### Groups with one or two frames

Many applet, tray and dialog groups hold one or two 32 px frames, not nine. The patcher keeps the sizes the stock group holds, so the dialog or code that loads it gets the size it asks for, and spends a spare frame id on the next size down. Nothing is added to the resource directory.

| Stock group | Frame ids of its own | Written |
|---|---|---|
| `shell32.dll` 181 (the Explorer status bar's My Computer zone) | 1 (`32@32`) | `32` |
| `sysdm.cpl` 51, 52, 2502 (the Hardware tab's Device Manager, Hardware Profiles and Add Hardware) | 1 (`32@32`) | `32` |
| `utilman.exe` 30 | 1 (`32@32`) | `32` |
| `regedit.exe` 135 and 136 (string and binary values) | 1 (`16@32`) | `16` |
| `taskmgr.exe` 137 (a window with no icon, large) | 1 (`32@32`) | `32` |
| `taskmgr.exe` 138 (the same, small) | 1 (`16@32`) | `16` |
| `shell32.dll` 161 (the confirmation before a delete for good) | 2 (`32@32`, `32@8`) | `32`, `16` |
| `main.cpl` 105, 106, 108, 602, 603 (keyboard and mouse tab pictures) | 2 (`32` at two depths) | `32`, `16` |
| `main.cpl` 600 (mouse trails) | 2 (`32@1`, `32@1`) | `32`, `16` |
| `main.cpl` 109, 110, 605, 606 (the Button tab pictures) | 2 (`48` at two depths) | `48`, `32` |
| `netshell.dll` 105 to 109 (Network Connections, tray states) | 2 (`32@32`, `16@32`) | `32`, `16` |
| `stobject.dll` 406 to 410, 420, 421 (tray states) | 2 (`16@8`, `16@32`) | `32`, `16` |
| `msgina.dll` and `agmsgina.dll` 115 | 2 (`32@8`, `32@32`) | `32`, `16` |

Every other group named in this pass has three or more frame ids and gets 48, 32 and 16 px, except a group the stock file holds at 16 px only, which keeps one 16 px frame (RL-94: the Volume Control's balance speakers, `sndvol32.exe` 302 and 303, are drawn into a layout sized for 16 px). `main.cpl` 104, 601 and 607, `stobject.dll` 230, 231 and 400 to 405, 412 and 413, the programs' groups and `devmgr.dll` 20 are in that case. A group's frames at a size the stock group holds twice (a 32 px 8-bit and 32-bit pair) become one 32-bit frame, so the group lists fewer frames than before.

### Dialog bitmaps

Afterglow's `map.json` lists eight dialog bitmaps (`bitmaps`), each with its module, id, stock size and depth and the art that replaces it. `afterglow.dialog-bitmaps` writes them in place as DIBs (the `.bmp` without its 14-byte file header; the stock resource has the same BITMAPINFOHEADER, 24 bits, bottom-up rows).

| Module | Id | Name | Size | Shown by | Art |
|---|---|---|---|---|---|
| `shell32.dll` | 131 | `IDB_REACTOS` | 413 x 72 | the About box banner (`ShellAbout`) | `about-banner` |
| `shell32.dll` | 138 | `IDB_LINEBAR` | 413 x 5 | the line under it | `afterglow-bar` (the logon bar) |
| `shell32.dll` | 500 | `IDB_DLG_BG` | 312 x 198 | the Log Off dialog | `shutdown-bg` |
| `shell32.dll` | 501 | `IDB_REACTOS_FLAG` | 48 x 40 | the Log Off dialog's mark | `shutdown-mark` |
| `shell32.dll` | 502 | `IDB_IMAGE_STRIP` | 33 x 231 | the Log Off dialog's seven buttons | `logoff-strip` |
| `msgina.dll`, `agmsgina.dll` | 20003 | `IDI_DLG_BG` | 312 x 198 | the Shut Down dialog | `shutdown-bg` |
| `msgina.dll`, `agmsgina.dll` | 20002 | `IDI_ROSLOGO_FLAG` | 48 x 40 | the Shut Down dialog's mark | `shutdown-mark` |
| `msgina.dll`, `agmsgina.dll` | 20004 | `IDB_IMAGE_STRIP` | 33 x 330 | the Shut Down dialog's ten buttons | `shutdown-strip` |

The Start menu's Shut Down dialog is loaded from `msgina.dll` by name, and Winlogon loads the one in the GINA the registry names (`agmsgina.dll`), so both files are patched; the stock `msgina.dll` keeps the stock logon banner and bar. The logon bitmaps 20000 and 20001 are `afterglow.logon`'s and are not in the list.

### Patched, and what is left

The survey of the stock art (Afterglow's `docs/reactos-stock-art-survey.md`) marked 83 resources as drawn and waiting for a patch. All of the ones on the image are now patched: the Control Panel groups above, the Administrative Tools programs, Task Manager, Registry Editor and its file type, Clipboard Viewer, the keyboard indicator, Utility Manager, the volume mixer, the update installer, Font Substitution, the tray states, the Explorer groups (101, 107, 108 and 257, in `explorer.exe` and `agexplorer.exe`), the `msgina.dll` groups (21, 22, 109 and 115), `devmgr.dll` 20, `shell32.dll` 181 and the dialog bitmaps. The `ReactOS/notepad.exe` copy is patched like the one in `system32`.

### The icon of a program file

Explorer's file views draw a program's file icon from the first icon group in the file, by id. `explorer.exe` holds group 100 first (stock: the grey computer), then 101 (the Start menu entry, which the map names as `explorer`). The map names only 101, so this repository's table adds group 100 to `explorer.exe` and to `agexplorer.exe`, the Start copy, with the same `explorer` icon (a row in `icon_families.json`, verified from the stock file; Afterglow can name it in its map and the map then wins). The other Afterglow-added binaries carry no icon group: `afterfetch.exe` and `agntoskr.exe` show the generic program icon, which is `shell32.dll` group 3 and Afterglow's `program`. `agmsgina.dll` is a library and shows the system-file icon (group 154, `library`).

### Every other module the map names

`afterglow.map-icons` carries the modules the other families do not list. Each is a file with its stock SHA-256 in `icon_families.json` (a `map-icons` entry) and no group id; the groups come from the map, and `rl pin` records what happened to each in [icon-coverage.md](icon-coverage.md) (patched, skipped with the reason, or unverified). The Start menu shortcuts of these programs carry no icon of their own, so they draw the first icon group of the target, which is the group below; the file types listed take theirs from the same group.

| File | Group | Used for | Afterglow icon | Evidence |
|---|---|---|---|---|
| `sol.exe` | 100 | Solitaire (the Games folder, the title bar, the shortcut) | `sol` | source, binary |
| `spider.exe` | 100 | Spider Solitaire | `spider` | source only; the patcher checks the stock file holds the group |
| `winmine.exe` | 1 | Minesweeper (WineMine) | `winmine` | source, binary |
| `joy.cpl` | 102 | Game Controllers | `joystick` | source, binary |
| `telephon.cpl` | 100 | Phone and Modem | `telephon` | source, binary |
| `usrmgr.cpl` | 40, 100 | User Accounts | `usrmgr` | source, binary |
| `mspaint.exe` | 500 | Paint | `paint` | source, binary |
| `wordpad.exe` | 102, 103 | WordPad and the `.rtf` file type | `wordpad`, `rtf` | source, binary |
| `write.exe` | 1 | Write (the WordPad stub) | `wordpad` | source, binary |
| `calc.exe` | 110 | Calculator | `calc` | source, binary |
| `charmap.exe` | 100 | Character Map | `charmap` | source, binary |
| `mplay32.exe` | 10 | Media Player | `mplay32` | source, binary |
| `sndrec32.exe` | 107 | Sound Recorder | `sndrec32` | source only; the patcher checks the stock file holds the group |
| `magnify.exe` | 101 | Magnifier | `magnify` | source, binary |
| `osk.exe` | 200 | On-Screen Keyboard | `osk` | source, binary |
| `dxdiag.exe` | 20000 | DirectX Diagnostic | `dxdiag` | source, binary |
| `mstsc.exe` | 2000 | Remote Desktop Connection | `mstsc` | source, binary |
| `control.exe` | 100 | Control Panel program | `controlpanel` | source, binary |
| `ctfmon.exe` | 100 | Language bar | `kbdlayout` | source, binary |
| `hh.exe` | 2 | HTML Help | `help` | source, binary |
| `winhlp32.exe` | 3840 | Help (the ReactOS copy; the otvdm copy is another program) | `help` | source, binary |
| `ieframe.dll` | 1401 | HTML files | `html` | source, binary |
| `ntobjshex.dll` | 1 | My Computer: NT Object Namespace | `ntnamespace` | source, binary |
| | 2, 3 | A directory or key container, closed and open | `folder`, `folderopen` | source, binary |
| | 4 | An NT object of any other type | `ntobject` | source, binary |
| | 5, 6 | A device and a port | `ntdevice`, `ntport` | source, binary |
| | 7 | My Computer: System Registry, and registry keys | `regkey` | source, binary |
| | 8 | A registry value | `regbinary` | source, binary |

The `base` trim removes most of these files (Calculator, Paint, WordPad, Character Map, the games, Remote Desktop, On-Screen Keyboard, Magnifier, DirectX Diagnostic, `joy.cpl`, `telephon.cpl` and `usrmgr.cpl`). A patcher leaves alone a file the trim removes (RL-53.3), so the compact image keeps the same list and a downstream recipe that keeps one of them gets the Afterglow icon. A resource verified from the source alone is checked in the stock file at build: it is patched when the group is there with frames of its own, and skipped (logged and listed in the report) when it is not. Today both source-only groups (`spider.exe` 100, `sndrec32.exe` 107) are in the stock file and are patched.

### The round-2 files, the Show Desktop button, the cards and the felt

Afterglow's full-image pass (its commit `4c8847f`) drew art for files the full image still showed in stock, and the pin reaches them without a code change per icon: each is a `map-icons` file with a stock SHA-256 and no group id. They are `progman.exe` (1, 8, 9, 48, 49), `mmc.exe` 101, `screenshot.exe` 1, `telnet.exe` (the named group `IDI_APPICON`), `winsrv.dll` 1 (the console programs' icon, which `ftp`, `telnetd` and the others draw), `openglcfg.cpl` 1, `wined3dcfg.cpl` 1, `bthci.dll` 201 (the Bluetooth device class) and the ten screen savers (`logon.scr` is a named group, `IDI_ICON`). A named group is read by name from the resource directory, as the compiler wrote it. The `base` trim removes most of them, so the compact image skips them as before.

- **Show Desktop.** `traydeskbtn.cpp` asks for `imageres.dll` icon 110 (`ExtractIconExW(L"imageres.dll", -110, ...)`) and falls back to `shell32.dll` 35, the Desktop folder's icon. 0.4.16 ships no `imageres.dll` and nothing else loads it, so the patcher creates a resource-only `ReactOS/system32/imageres.dll` holding group 110 with Afterglow's `showdesktop` (16, 32 and 48 px, the 16 px frame hand-tuned for the dark taskbar). The file has no code, no imports and no time stamp, so the same icon gives the same bytes and the result is pinned. `shell32.dll` and `agexplorer.exe` are untouched, and deleting the file restores the stock icon. The map's `showdesk` (the first-round design) has no slot; `showdesktop` is the icon the button takes.
- **Cards.** `cards.dll` holds the 68 bitmaps `cardlib` loads for Solitaire and Spider Solitaire. Afterglow replaces three: 54 (`Background_1`, the one back that carries the ReactOS logo and the default back), 67 (`XSign`) and 68 (`OSign`, the empty-deck ring), each 72 × 112. The stock bitmaps are 8-bit with a 256-entry colour table (9,128 bytes); Afterglow's are 24-bit at the same width and height (24,232 bytes), which `LoadBitmap` turns into a screen-depth bitmap that cardlib copies with `BitBlt` as it does the stock one. They do not fit the old slot, so they go in a new `.agbmp` section that each resource's entry points at, as the icon patchers do; the stock bytes stay unreferenced. A stock bitmap whose size or depth is not the one the map records is refused, and so is art of another size.
- **Felt.** The green of the card table is code: cardlib's `CardWindow` sets `crBackgnd = PALETTERGB(0, 80, 0)`, compiled into `sol.exe` at file offset `0x73c5` and `spider.exe` at `0x5e09` as the immediate of `mov dword [ebx+0x144], 0x02005000` (`c7 83 44 01 00 00` then the four bytes). The map's `colours` list names both sites; the patcher checks the file's SHA-256, then that the four bytes there are `00 50 00 02`, and writes `1f 25 54 02` (the dusk felt, `#1f2554`). A different byte at that offset is refused. The sunk placeholders are drawn from the felt, and the ring and cross (68 and 67) are drawn on it.

### The icons the map does not name

`cd-disc`, `floppy-disk`, `usb-key`, `ram-module`, `monitor`, `clock`, `showdesk`, `trynet` and `readme` stay unpatched. Each was checked against the 0.4.16 source (`hivesys.inf`, `setupapi`, `devmgr`, `hotplug`, `sysdm`, `timedate`, `netshell`) and the stock binaries, and none is the picture of any resource; the reason for each is the note in [icon-coverage.md](icon-coverage.md). The nearest are the device-class icons of `setupapi.dll`, which Device Manager draws at 16 px from each class's `Icon` value: `hivesys.inf` gives 12 classes an icon, among them DVD/CD-ROM drives (51), Universal Serial Bus controllers (20), Disk drives (53) and Ramdisk (5, the network card icon). Those are class icons of drives and controllers, not a disc, a key or a memory module, and the Monitor class names none. A target for them is Afterglow's call, made in its map, and the pin then carries it.

The stock icons of programs the map does not list stay stock too (the Virtual CDRom Control Panel, the otvdm WineVDM launcher, the Read Me shortcut).

### Round 3

Afterglow's icons v5 (RL-65) added what a visitor meets first and the survey still found in stock: `ntobjshex.dll` 1 to 8 (eight groups of 48, 32 and 16 px, which the module's CLSIDs and the two folders' views load), `shell32.dll` 25 (Run), 133 (Properties of several files), 142 (Recycle Bin, full, in the confirmations), 161 (the shredder, fitted to 32 and 16 px), 200 (the (None) wallpaper entry) and 256, `regedit.exe` 135 and 136 and `taskmgr.exe` 137 and 138 (fitted, as in the table above), and the Go button's two bitmaps. All 20 are in `icon-coverage.md` as patched. Left stock on purpose: `regedit.exe` 102 (the address button, one 12 px frame, a size the patcher refuses), the Mouse Keys tray states (8-bit frames only), the ReactOS logo art (the branding rule) and the Task Manager tray meter bitmaps.

The rest of what the desktop still loads in stock, Folder Options first (the Mouse Keys states and the tray meter among it), and the patch list for Afterglow's icons v6, are in [plans/icon-round-4.md](plans/icon-round-4.md).

### Round 4

Afterglow's icons v6 (RL-66) is patched for everything today's patchers accept: 177 icon groups and 66 bitmaps in 35 new `map-icons` files (the File Types libraries, `setupapi.dll`, the Device Manager and Display Properties pictures, `input.dll`, `netcfgx.dll`, `netid.dll`, the Run-once and Winlogon programs, `comdlg32.dll`, `hotplug.dll`, `hhctrl.ocx` and the three copies of `comctl32.dll`), the applets and programs already listed (`rapps.exe` 28 groups, `powercfg.cpl`, `mmsys.cpl`, `inetcpl.cpl`, `stobject.dll`'s ten Mouse Keys states, `eventvwr.exe`, `servman.exe`) and 13 bitmap files (`agexplorer.exe`'s 23 Taskbar Properties previews, `cryptui.dll`, `zipfldr.dll`, `newdev.dll`, `hdwwiz.cpl`, `appwiz.cpl`, `desk.cpl`, `devmgr.dll`, `servman.exe`, `shimgvw.dll`, `aclui.dll`, `credui.dll`, `taskmgr.exe`). The 4-bit and 8-bit stock previews and watermarks go in a new section as 24-bit. Not written: the nine BI_BITFIELDS strips of `comctl32.dll`, `hhctrl.ocx` and `ieframe.dll`, which `write_bitmaps` refuses (RL-66.3). `icon-coverage.md` lists every group and bitmap with its status.

### Setup bitmaps

`afterglow.setup-art` (RL-93) writes the map's `bitmaps` rows for `syssetup.dll` (100 watermark, 101 header mark, 106 banner, 107 bar) and `userinit.exe` (100 live logo, 101 its alpha mask) the way `afterglow.dialog-bitmaps` writes its rows; the two never claim the same file. The map records the watermark at its art's 24 bits, so `reactos_liminal/setup_art.json` names the stock 8-bit depth (`stock_bits`). `i386/reactos.exe` is copied from the image's `syssetup.dll` by `rl iso`. See [boot-and-logon.md](boot-and-logon.md#setup-and-the-live-first-page-afterglowsetup-art).
