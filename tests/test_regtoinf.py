# Tests for the `.reg` to `AddReg` converter: each value type read back through a small `.inf` reader, the merge of several files, and
# each refusal.
#
# (c) Copyright 2026 Liminal HQ, Scott Morris
# SPDX-License-Identifier: Apache-2.0 OR MIT
import csv
import io
import struct

import pytest

from reactos_liminal import regcheck
from reactos_liminal.regtoinf import RegConvertError, reg_ops, reg_to_addreg

NUL = chr(0)
HEADER = "Windows Registry Editor Version 5.00\n\n"


def utf16(text: str) -> str:
	return ",".join(f"{byte:02x}" for byte in (text + "\0").encode("utf-16-le"))


def raw16(text: str) -> str:
	return ",".join(f"{byte:02x}" for byte in text.encode("utf-16-le"))


def read_inf(section: str) -> list[tuple]:
	"""What setupapi would write for each `AddReg` line: `(root, key, name, flags, fields)` with strings unquoted and `%%` folded."""
	lines = section.split("\r\n")
	assert lines[0].startswith("[") and lines[-1] == ""
	rows = []
	for line in lines[1:-1]:
		fields = next(csv.reader(io.StringIO(line), skipinitialspace=True))
		rows.append(
			(
				fields[0],
				fields[1].replace("%%", "%"),
				fields[2].replace("%%", "%"),
				int(fields[3], 16),
				[field.replace("%%", "%") for field in fields[4:]],
			)
		)
	return rows


def test_every_value_type_is_written_with_setupapis_flags():
	text = (
		HEADER + "[HKEY_LOCAL_MACHINE\\SOFTWARE\\Test]\n"
		'"Text"="hello \\"there\\" C:\\\\dir"\n'
		'"Number"=dword:000000ff\n'
		'"Bytes"=hex:10,20,00,80\n'
		f'"Many"=hex(7):{raw16(NUL.join(["one", "two", "", ""]))}\n'
		f'"Path"=hex(2):{utf16("%SystemRoot%\\system32")}\n'
		'@="the default"\n'
	)
	section = reg_to_addreg(text, "Sec")
	assert section.startswith("[Sec]\r\n") and section.endswith("\r\n")
	rows = {row[2]: row for row in read_inf(section)}
	assert rows["Text"][3:] == (0x0, ['hello "there" C:\\dir'])
	assert rows["Number"][3:] == (0x10001, ["0x000000ff"])
	assert rows["Bytes"][3:] == (0x1, ["10", "20", "00", "80"])
	assert rows["Many"][3:] == (0x10000, ["one", "two"])
	assert rows["Path"][3:] == (0x20000, ["%SystemRoot%\\system32"])
	assert rows[""][3:] == (0x0, ["the default"])
	assert 'HKLM,"SOFTWARE\\Test",,0x00000000,"the default"' in section
	assert "%%SystemRoot%%" in section  # a literal percent is doubled, so setupapi does not read a string key


def test_a_value_deletion_is_written_as_the_delete_flag():
	section = reg_to_addreg(HEADER + '[HKEY_LOCAL_MACHINE\\SOFTWARE\\Test]\n"Gone"=-\n')
	assert section.splitlines()[1] == 'HKLM,"SOFTWARE\\Test","Gone",0x00000004'


def test_the_roots_and_the_current_user_mapping():
	text = HEADER + '[HKEY_CURRENT_USER\\Control Panel\\Desktop]\n"A"="1"\n[HKEY_USERS\\.DEFAULT\\Control Panel\\Desktop]\n"A"="2"\n'
	rows = read_inf(reg_to_addreg(text))
	assert [(row[0], row[1]) for row in rows] == [("HKCU", "Control Panel\\Desktop"), ("HKU", ".DEFAULT\\Control Panel\\Desktop")]
	rows = read_inf(reg_to_addreg(text, hkcu="HKU.DEFAULT"))
	assert [(row[0], row[1]) for row in rows] == [("HKU", ".DEFAULT\\Control Panel\\Desktop")]  # the same key and value: the later wins
	assert rows[0][4] == ["2"]
	classes = read_inf(reg_to_addreg(HEADER + '[HKEY_CLASSES_ROOT\\.txt]\n@="txtfile"\n'))
	assert classes[0][:3] == ("HKCR", ".txt", "")


def test_the_images_windows_folder_becomes_the_directory_id():
	text = HEADER + '[HKEY_CURRENT_USER\\Control Panel\\Desktop]\n"Wallpaper"="C:\\\\ReactOS\\\\Web\\\\Wallpaper\\\\Dusk.bmp"\n'
	assert '"%10%\\Web\\Wallpaper\\Dusk.bmp"' in reg_to_addreg(text)
	assert '"C:\\ReactOS\\Web\\Wallpaper\\Dusk.bmp"' in reg_to_addreg(text, windir_dirid=False)


def test_later_files_win_and_the_first_place_is_kept():
	first = HEADER + '[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"A"="1"\n"B"="1"\n'
	second = HEADER + '[hkey_local_machine\\software\\t]\n"a"=dword:00000002\n'
	rows = read_inf(reg_to_addreg({"first": first, "second": second}))
	assert [(row[2], row[3]) for row in rows] == [("a", 0x10001), ("B", 0x0)]


def test_the_converter_agrees_with_the_checkers_reader_on_every_shipped_settings_file():
	"""Each value the existing reader finds in the repository's own `.reg` files is written, with the type the reader gives it."""
	from reactos_liminal.paths import REPO

	for path in sorted((REPO / "guest" / "reg").glob("*.reg")):
		text = path.read_text(encoding="utf-8")
		expected = {
			(item.key.split("\\", 1)[1].casefold(), item.name.casefold()): item for item in regcheck.merge(regcheck.parse_reg(text))
		}
		ops = {(op.key.casefold(), op.name.casefold()): op for op in reg_ops(text)}
		assert set(ops) == set(expected), path.name
		for identity, item in expected.items():
			assert ops[identity].kind == item.kind, (path.name, identity)
		assert reg_to_addreg(text).count("\r\n") == len(ops) + 1


def refused(text: str) -> str:
	with pytest.raises(RegConvertError) as caught:
		reg_to_addreg(HEADER + text, windir_dirid=False)
	return str(caught.value)


def test_each_thing_an_inf_cannot_say_is_refused_with_a_clear_message():
	assert "deleting a key" in refused("[-HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n")
	assert "cannot be written" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"Q"=hex(b):01,00,00,00,00,00,00,00\n')
	assert "cannot be written" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"N"=hex(0):01\n')
	assert "cannot carry" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"A"="caf\u00e9"\n')
	assert "cannot carry" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"Tab"="a\tb"\n')
	assert "empty" in refused(f'[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"M"=hex(7):{raw16(NUL.join(["a", "", "b", "", ""]))}\n')
	assert "empty" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"M"=hex(7):00,00\n')
	assert "no subkey" in refused("[HKEY_LOCAL_MACHINE]\n")
	assert "unknown registry root" in refused("[HKEY_DYN_DATA\\x]\n")
	assert "odd number" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"S"=hex(1):61,00,00\n')
	assert "32 bits" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"D"=dword:1ffffffff\n')
	assert "four bytes" in refused('[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"D"=hex(4):01,00\n')
	assert "cannot read the line" in refused("[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\nnonsense\n")
	assert "before any key" in refused('"A"="1"\n')
	message = refused("[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\nnonsense\n")
	assert "nonsense" in message


def test_a_dword_written_as_hex_4_is_a_dword():
	rows = read_inf(reg_to_addreg(HEADER + f'[HKEY_LOCAL_MACHINE\\SOFTWARE\\T]\n"D"=hex(4):{struct.pack("<I", 258).hex(",")}\n'))
	assert rows[0][3:] == (0x10001, ["0x00000102"])
