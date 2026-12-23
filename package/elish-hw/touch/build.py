"""Stage the pinned pipa input components and build the elish NT36523 adaptation."""

import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys


HERE = Path(__file__).resolve().parent
STOCK_BOOT_SHA = '336f36fea4b386af81be542f6573098d493036f1ed9bd3bd7d59f41bef2487df'
FW_SHA = '33d2e0a9217df7e898a96728631f3b6decd85ddb7d4112b38b9d7d6d162d6938'


def stock_firmware(path):
    boot = Path(path).read_bytes()
    if hashlib.sha256(boot).hexdigest() != STOCK_BOOT_SHA:
        raise SystemExit('Touch requires the stock elish OS1.0.2.0.TKYCNXM boot.img')
    # The stock arm64 Image embeds this firmware. Its builtin_fw name/data
    # relocations lead to the entry and verify the selected K81A variant.
    image = memoryview(boot)[4096:]
    base = 0xffffff8008080000
    name_slot, name_type, name, data_slot, data_type, data = struct.unpack_from('<6Q', image, 0x2d20e20)
    name = name - base
    size = struct.unpack_from('<Q', image, name_slot - base + 16)[0]
    firmware = bytes(image[data - base:data - base + size])
    expected_name = b'novatek_nt36523_k81a_fw01.bin\0'
    if (name_type != 1027 or data_type != 1027 or data_slot != name_slot + 8 or
            bytes(image[name:name + len(expected_name)]) != expected_name or
            size != 0x30000 or hashlib.sha256(firmware).hexdigest() != FW_SHA):
        raise SystemExit('Stock elish NT36523 firmware identity mismatch')
    return firmware


def build(root, run, write_synced, cxx_command, cxx_record, probe_source, probe_obj):
    out = root / 'build/elish-touch'
    board = out / 'board'
    novatek = out / 'novatek'
    hid = out / 'hid'
    refs = Path(os.environ['ELISH_TOUCH_REFS'])
    for directory, repo, revision, files in (
        (board, 'UniXNU-pipa', 'cdb3d62771e31d48d832853ee0c90964346d78da',
         ['TouchProbe.cpp', 'TouchBoard.h', 'SmmuBypass.h', 'TouchState.cpp', 'HidInputProbe.cpp',
          'Buttons.c', 'ButtonsCore.h']),
        (novatek, 'PipaNovatekTouch', '0025115b7125b53e582f7c6934bb27610d001647',
         ['NvtProtocol.c', 'NvtProtocol.h', 'LICENSE', 'NOTICE']),
        (hid, 'ShengHidInput', '5f3a37cec0c3fc4234b10726b25489a55f0d77ef',
         ['NativeHidInput.cpp', 'LICENSE']),
    ):
        directory.mkdir(parents=True, exist_ok=True)
        for name in files:
            source = 'package/' + name if directory == board else name
            (directory / name).write_bytes(run(['git', '-C', refs / repo, 'show', f'{revision}:{source}']))
        patch = HERE / (directory.name + '.patch')
        # Apply relative to the extracted component, outside the enclosing
        # repository's Git prefix (which would silently skip these paths).
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(out))
        subprocess.run(['git', 'apply', str(patch)], cwd=directory, env=env, check=True)

    # The shared ABI verifier assumes a macOS build and a sheng output directory.
    # Adapt only those paths; all candidate, instruction and vtable checks remain.
    for name in ('ShengHidInput', 'NativeHidInput'):
        path = root / 'drivers' / name
        if not path.exists():
            path.symlink_to(hid, target_is_directory=True)
        if path.resolve() != hid:
            raise SystemExit(f'Unexpected HID source binding: {path}')
    hid_builder = root / 'scripts/build-sheng-hid-input.py'
    script = hid_builder.read_text()
    for old, new in (
        ("OUT=ROOT/'build/sheng-hid-input'", "OUT=ROOT/'build/native-hid-input'"),
        ("p=ROOT/'build/xnu-prelink/native-owner-ufs-cpu-desktop-v9-hid-init-candidate.macho'",
         "p=ROOT/'build/xnu-prelink/native-owner-mobile-graphics-candidate.macho'"),
        ("Path(run(['brew','--prefix','llvm'],text=True).strip())/'bin'",
         "Path(run(['xcrun','--find','llvm-objcopy'],text=True).strip()).parent"),
    ):
        if script.count(old) != 1:
            raise SystemExit(f'HID builder changed: {old}')
        script = script.replace(old, new)
    sys.path.insert(0, str(hid_builder.parent))
    exec(compile(script, str(hid_builder), 'exec'), {'__file__': str(hid_builder), '__name__': '__main__'})
    hid_out = root / 'build/native-hid-input'
    objects = [hid_out / 'NativeHidInput.late.o', hid_out / 'hid-original-bindings.o']

    geni = root / 'drivers/QcomGeniSpi'
    includes = ['-I', str(geni), '-I', str(novatek), '-I', str(board), '-I', str(HERE)]
    for source in (board / 'TouchProbe.cpp', board / 'TouchState.cpp', board / 'HidInputProbe.cpp'):
        dest = out / (source.stem + '.o')
        command = [str(source) if str(x) == str(probe_source) else
                   str(dest) if str(x) == str(probe_obj) else x for x in cxx_command]
        run(command + includes, cwd=cxx_record['directory'])
        objects.append(dest)

    firmware = stock_firmware(os.environ['ELISH_TOUCH_STOCK_BOOT'])
    fw_c = out / 'TouchFirmware.c'
    lines = ['  ' + ','.join(map(str, firmware[i:i + 32])) + ',' for i in range(0, len(firmware), 32)]
    write_synced(fw_c, '#include <stdint.h>\nconst uint8_t native_touch_firmware[] = {\n' +
                 '\n'.join(lines) + '\n};\nconst uint32_t native_touch_firmware_size = sizeof(native_touch_firmware);\n')
    recipes = root / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    record = json.loads((recipes / 'pexpert/DEVELOPMENT/pe_kprintf.o.json').read_text().strip().rstrip(','))
    for source in (geni / 'GeniSpi.c', novatek / 'NvtProtocol.c', board / 'Buttons.c', fw_c):
        dest = out / (source.stem + '.o')
        args = iter(record['arguments'])
        command = []
        for arg in args:
            if arg == record['file']:
                command.append(source)
            elif arg == '-o':
                next(args)
                command += ['-o', dest]
            elif arg == '-Xclang':
                value = next(args)
                if not value.startswith('-W'):
                    command += [arg, value]
            elif not arg.startswith('-W'):
                command.append(arg)
        run(command + includes + ['-Wall', '-Wextra', '-Werror'], cwd=record['directory'])
        objects.append(dest)
    return objects
