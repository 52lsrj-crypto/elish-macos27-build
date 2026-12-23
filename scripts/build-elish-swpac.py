#!/usr/bin/env python3
"""Compile kits/elish/PipaSwPac.cpp + PipaSwPacPatcher.cpp into build/elish-swpac/libElishSwPac.a.

Keeps -mgeneral-regs-only enabled for both files so the compiler never touches FP/NEON registers
in kernel mode, while scoping `.arch_extension fp` solely to the explicit `str qN`/`ldr qN`
inline-asm register save/restore instructions in a staged copy of PipaSwPac.cpp.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

from kernel_target import TRIPLE, check_object

ROOT = Path(__file__).resolve().parents[1]
kit = ROOT / 'kits/elish'
out = ROOT / 'build/elish-swpac'
out.mkdir(parents=True, exist_ok=True)

recipe = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
if not recipe.is_file():
    sys.exit(f'build-elish-swpac: missing {recipe}')
record = json.loads(recipe.read_text().strip().rstrip(','))

objs = []
for name in ('PipaSwPac.cpp', 'PipaSwPacPatcher.cpp'):
    src = kit / name
    if not src.is_file():
        sys.exit(f'build-elish-swpac: missing {src}')
    compile_src = src
    if name == 'PipaSwPac.cpp':
        txt = src.read_text()
        txt = re.sub(
            r'__asm__\s+volatile\("((?:str|ldr)\s+q\d+,\s*\[%0\])"',
            r'__asm__ volatile(".arch_extension fp\\n" "\1"',
            txt,
        )
        compile_src = out / name
        compile_src.write_text(txt)
    dst = out / (src.stem + '.o')
    args = record['arguments']
    cmd = []
    i = 0
    while i < len(args):
        v = args[i]
        if v == record['file']:
            cmd.append(str(compile_src))
        elif v in ('-o', '-MF', '-MT', '-MJ'):
            if v == '-o':
                cmd.extend(['-o', str(dst)])
            i += 1
        elif v == '-Xclang' and i + 1 < len(args) and args[i + 1].startswith('-W'):
            i += 1
        elif not v.startswith('-W') and v not in ('-MD', '-MP'):
            cmd.append(v)
        i += 1
    cmd.extend([
        '-Wall', '-Wextra', '-Werror',
        '-Wno-unused-parameter',
        '-Wno-c99-designator',
        '-Wno-reorder-init-list',
        '-Wno-deprecated-enum-enum-conversion',
        '-Wno-unnecessary-virtual-specifier',
        '-Wno-unknown-warning-option',
        '-Wno-missing-include-dirs',
        '-I', str(kit),
        '-I', str(ROOT / '.cache/xnu-work/osfmk'),
        '-mgeneral-regs-only',
    ])
    res = subprocess.run(cmd, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (out / f'{src.stem}.compile.log').write_text(res.stdout)
    if res.returncode:
        raise SystemExit(f'{src}:\n' + res.stdout[-4000:])
    check_object(dst.read_bytes(), src.stem)
    objs.append(str(dst))

archive = out / 'libElishSwPac.a'
archive.unlink(missing_ok=True)
subprocess.run(['xcrun', 'ar', 'rcs', str(archive), *objs], check=True)
print(f'elish SW-PAC archive ({TRIPLE}): {archive}')
