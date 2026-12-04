@echo off
rem First-logon script of the Afterglow install disc: applies the registry files, the page file, the desktop shortcuts, the root notices and
rem the boot menu, then restarts. Setup writes the hives, the profiles and freeldr.ini itself, so none of that can ship as a file.
rem (c) Copyright 2026 Liminal HQ, Scott Morris
rem SPDX-License-Identifier: Apache-2.0 OR MIT
rem
rem agreg.inf puts one RunOnce entry in HKLM that runs this from %SystemRoot%\Afterglow, as the first user who logs on. firstboot.py fills
rem in the nonce and the action blocks. Every action reports one line, "agsetup: status ACTION NONCE ERRORLEVEL", to the log file and, in
rem a build made for a machine with a serial port, to COM1. The done line and the file agsetup.done (which holds the nonce) are written
rem only when every action reported 0. The lock file and the done file make a second copy do nothing.
set AG=%SystemRoot%\Afterglow
set LOG=C:\Afterglow\agsetup.log
if not exist C:\Afterglow mkdir C:\Afterglow
if exist C:\Afterglow\agsetup.done (
	echo agsetup: duplicate 0123456789abcdef >> %LOG%
	exit
)
if exist C:\Afterglow\agsetup.lck (
	echo agsetup: duplicate 0123456789abcdef >> %LOG%
	exit
)
echo 0123456789abcdef > C:\Afterglow\agsetup.lck
set FAILED=
set ROOTOK=
if /i "%SystemRoot%"=="C:\ReactOS" set ROOTOK=1
echo agsetup: start 0123456789abcdef >> %LOG%
echo agsetup: systemroot %SystemRoot% >> %LOG%
if not defined ROOTOK echo agsetup: the system folder is not C:\ReactOS, so values tied to that folder are skipped >> %LOG%
set LOCALE_OK=
reg query "HKLM\SYSTEM\CurrentControlSet\Control\Nls\Locale" /ve > C:\Afterglow\locale.txt
reg query "HKCU\Control Panel\International" /v Locale >> C:\Afterglow\locale.txt
find "0409" C:\Afterglow\locale.txt > nul
if not errorlevel 1 set LOCALE_OK=1
find "1009" C:\Afterglow\locale.txt > nul
if not errorlevel 1 set LOCALE_OK=1
del C:\Afterglow\locale.txt
echo agsetup: locale ok=%LOCALE_OK% >> %LOG%
regedit /s "%AG%\01_DISPL.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:01_DISPL.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:01_DISPL.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:01_DISPL.REG 0123456789abcdef -1 >> %LOG%
	)
)
set GO=1
if not defined ROOTOK set GO=
if not defined ROOTOK echo agsetup: skip reg:02_APPEA.REG the system folder is not C:\ReactOS >> %LOG%
if defined GO (
	regedit /s "%AG%\02_APPEA.REG"
	if errorlevel 1 (
		set FAILED=1
		echo agsetup: status reg:02_APPEA.REG 0123456789abcdef 1 >> %LOG%
	) else (
		if errorlevel 0 (
			echo agsetup: status reg:02_APPEA.REG 0123456789abcdef 0 >> %LOG%
		) else (
			set FAILED=1
			echo agsetup: status reg:02_APPEA.REG 0123456789abcdef -1 >> %LOG%
		)
	)
) else (
	echo agsetup: status reg:02_APPEA.REG 0123456789abcdef 0 >> %LOG%
)
regedit /s "%AG%\03_QUIET.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:03_QUIET.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:03_QUIET.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:03_QUIET.REG 0123456789abcdef -1 >> %LOG%
	)
)
regedit /s "%AG%\04_WATER.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:04_WATER.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:04_WATER.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:04_WATER.REG 0123456789abcdef -1 >> %LOG%
	)
)
regedit /s "%AG%\05_AFTER.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:05_AFTER.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:05_AFTER.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:05_AFTER.REG 0123456789abcdef -1 >> %LOG%
	)
)
set GO=1
if not defined LOCALE_OK set GO=
if not defined LOCALE_OK echo agsetup: skip reg:06_REGIO.REG the locale is not 0409 or 1009 >> %LOG%
if defined GO (
	regedit /s "%AG%\06_REGIO.REG"
	if errorlevel 1 (
		set FAILED=1
		echo agsetup: status reg:06_REGIO.REG 0123456789abcdef 1 >> %LOG%
	) else (
		if errorlevel 0 (
			echo agsetup: status reg:06_REGIO.REG 0123456789abcdef 0 >> %LOG%
		) else (
			set FAILED=1
			echo agsetup: status reg:06_REGIO.REG 0123456789abcdef -1 >> %LOG%
		)
	)
) else (
	echo agsetup: status reg:06_REGIO.REG 0123456789abcdef 0 >> %LOG%
)
regedit /s "%AG%\07_POINT.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:07_POINT.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:07_POINT.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:07_POINT.REG 0123456789abcdef -1 >> %LOG%
	)
)
regedit /s "%AG%\08_AC97V.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:08_AC97V.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:08_AC97V.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:08_AC97V.REG 0123456789abcdef -1 >> %LOG%
	)
)
regedit /s "%AG%\09_AFTER.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:09_AFTER.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:09_AFTER.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:09_AFTER.REG 0123456789abcdef -1 >> %LOG%
	)
)
regedit /s "%AG%\10_SHELL.REG"
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status reg:10_SHELL.REG 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status reg:10_SHELL.REG 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status reg:10_SHELL.REG 0123456789abcdef -1 >> %LOG%
	)
)
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management" /v PagingFiles /t REG_MULTI_SZ /d "C:\pagefile.sys 64 64" /f >> %LOG%
if errorlevel 1 (
	set FAILED=1
	echo agsetup: status pagefile 0123456789abcdef 1 >> %LOG%
) else (
	if errorlevel 0 (
		echo agsetup: status pagefile 0123456789abcdef 0 >> %LOG%
	) else (
		set FAILED=1
		echo agsetup: status pagefile 0123456789abcdef -1 >> %LOG%
	)
)
if defined USERPROFILE if not exist "%USERPROFILE%\Desktop" mkdir "%USERPROFILE%\Desktop"
set GO=1
if not defined USERPROFILE set GO=
if not defined USERPROFILE echo agsetup: skip shortcut:LNK01.LNK there is no user profile >> %LOG%
if not defined ROOTOK set GO=
if not defined ROOTOK echo agsetup: skip shortcut:LNK01.LNK the system folder is not C:\ReactOS >> %LOG%
if defined GO (
	if not exist "%USERPROFILE%\Start Menu\Programs\Afterglow" mkdir "%USERPROFILE%\Start Menu\Programs\Afterglow"
	copy /y "%AG%\lnk\LNK01.LNK" "%USERPROFILE%\Start Menu\Programs\Afterglow\Sound test.lnk" > nul
	if errorlevel 1 (
		set FAILED=1
		echo agsetup: status shortcut:LNK01.LNK 0123456789abcdef 1 >> %LOG%
	) else (
		if errorlevel 0 (
			echo agsetup: status shortcut:LNK01.LNK 0123456789abcdef 0 >> %LOG%
		) else (
			set FAILED=1
			echo agsetup: status shortcut:LNK01.LNK 0123456789abcdef -1 >> %LOG%
		)
	)
) else (
	echo agsetup: status shortcut:LNK01.LNK 0123456789abcdef 0 >> %LOG%
)
set FL=
if not defined ROOTOK set FL=path
if not defined FL if not exist "%SystemRoot%\system32\agntoskr.exe" set FL=kernel
if not defined FL if not exist C:\freeldr.ini set FL=missing
if not defined FL (
	fc /b C:\freeldr.ini "%AG%\FLA1.INI" > nul
	if not errorlevel 1 set FL=already
)
if not defined FL (
	fc /b C:\freeldr.ini "%AG%\FLS1.INI" > nul
	if not errorlevel 1 set FL=replace1
)
if not defined FL set FL=unexpected
if "%FL%"=="path" echo agsetup: freeldr.ini skipped, the system folder is not C:\ReactOS >> %LOG%
if "%FL%"=="kernel" echo agsetup: freeldr.ini skipped, agntoskr.exe is not installed >> %LOG%
if "%FL%"=="missing" echo agsetup: freeldr.ini missing >> %LOG%
if "%FL%"=="already" echo agsetup: freeldr.ini already has the Afterglow entry >> %LOG%
if "%FL%"=="unexpected" echo agsetup: freeldr.ini unexpected >> %LOG%
if "%FL%"=="replace1" (
	echo agsetup: freeldr.ini is the stock unattended menu, replacing it >> %LOG%
	copy /y C:\freeldr.ini C:\Afterglow\freeldr.bak > nul
	attrib -r -h -s C:\freeldr.ini
	copy /y "%AG%\FLA1.INI" C:\freeldr.ini > nul
	if errorlevel 1 (
		copy /y C:\Afterglow\freeldr.bak C:\freeldr.ini > nul
		attrib +h +s C:\freeldr.ini
		set FAILED=1
		echo agsetup: status freeldr 0123456789abcdef 1 >> %LOG%
	) else (
		attrib +h +s C:\freeldr.ini
		echo agsetup: status freeldr 0123456789abcdef 0 >> %LOG%
	)
)
if not "%FL%"=="replace1" echo agsetup: status freeldr 0123456789abcdef 0 >> %LOG%
del C:\Afterglow\agsetup.lck
if not defined FAILED (
	echo agsetup: done 0123456789abcdef >> %LOG%
	echo 0123456789abcdef > C:\Afterglow\agsetup.done
)
echo Afterglow is set up. Restarting in 10 seconds so the logon screen and the shell take effect.
shutdown -r -t 10
exit
