#!/usr/bin/env python3
"""Offline verification and host-readiness checker for elish-macos27-port.

Works on Python 3.9+ (does not require tomllib) so it runs out of the box on macOS
Command Line Tools Python as well as Python 3.11+.
"""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PARENT = ROOT.parent


def run_step(label, cmd):
    print(f'[RUN] {label}')
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f'[FAIL] {label} (exit {proc.returncode})')
        if proc.stdout:
            print(proc.stdout.strip())
        if proc.stderr:
            print(proc.stderr.strip())
        return False
    summary = (proc.stdout or '').strip().splitlines()
    if summary:
        print(f'[PASS] {label}: {summary[-1]}')
    else:
        print(f'[PASS] {label}')
    return True


def check_tool(name, required_for):
    path = shutil.which(name)
    status = f'OK ({path})' if path else 'MISSING'
    print(f'  {name:24s} {status:44s} [{required_for}]')
    return bool(path)


def check_xnu_patches():
    xnu = PARENT / 'xnu-12377.121.6'
    unixnu = PARENT / 'UniXNU'
    if not (xnu.is_dir() and unixnu.is_dir()):
        print('[SKIP] xnu-12377.121.6 or UniXNU sibling checkout missing')
        return True

    print('[RUN] Full 181-patch xnu-12377.121.6 series apply check')
    subprocess.run(['git', '-C', str(xnu), 'checkout', '-f', 'ac9718fb1af618d5ce8678d0dc6e8a58f252216f'],
                   check=True, capture_output=True)
    subprocess.run(['git', '-C', str(xnu), 'clean', '-fd'], check=True, capture_output=True)

    series_list = [
        ('arch', unixnu / 'profiles/arch/arm64e/patches/xnu/series'),
        ('soc', ROOT / 'socs/sm8250/patches/xnu-12377/series'),
        ('os', unixnu / 'profiles/os/macos-27.3-26C5035r/patches/xnu/series'),
        ('device', ROOT / 'patches/xnu-12377/series'),
    ]
    total = passed = 0
    failed = []
    for layer, spath in series_list:
        sdir = spath.parent
        for raw in spath.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('arch:'):
                rel = line[len('arch:'):]
                ppath = (unixnu / 'profiles/arch/arm64e' / rel).resolve()
                if not ppath.exists():
                    ppath = unixnu / 'patches' / line.split('patches/', 1)[-1]
            else:
                ppath = (sdir / line).resolve()
            total += 1
            proc = subprocess.run(['git', '-C', str(xnu), 'apply', '--whitespace=nowarn', str(ppath)],
                                  capture_output=True, text=True)
            if proc.returncode == 0:
                passed += 1
            else:
                failed.append((layer, line, (proc.stderr or proc.stdout).strip().splitlines()[:3]))

    # Leave XNU checkout clean after verification.
    subprocess.run(['git', '-C', str(xnu), 'checkout', '-f', 'ac9718fb1af618d5ce8678d0dc6e8a58f252216f'],
                   check=True, capture_output=True)
    subprocess.run(['git', '-C', str(xnu), 'clean', '-fd'], check=True, capture_output=True)

    if failed:
        print(f'[FAIL] XNU patch series: {passed}/{total} applied, {len(failed)} failed')
        for layer, line, err in failed:
            print(f'  [{layer}] {line}: {" | ".join(err)}')
        return False
    print(f'[PASS] XNU patch series: {passed}/{total} patches applied cleanly (0 failures)')
    return True


def check_uefi_overlay():
    overlay = PARENT / 'elish-uefi'
    if not overlay.is_dir():
        print('[SKIP] elish-uefi sibling checkout missing')
        return True
    print('[RUN] elish-uefi overlay static audit')
    pkg = overlay / 'Platforms/Xiaomi/elishPkg'
    required = [
        pkg / 'elish.dsc',
        pkg / 'elish.fdf',
        pkg / 'Include/DXE.inc',
        overlay / 'Resources/Configs/elish.toml',
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        print(f'[FAIL] elish-uefi missing files: {missing}')
        return False
    fdf = (pkg / 'elish.fdf').read_text()
    toml_txt = (overlay / 'Resources/Configs/elish.toml').read_text()
    warnings = []
    if 'pipa/AcpiTables.inf' in fdf:
        warnings.append('elish.fdf still references `pipa/AcpiTables.inf` (known upstream WIP)')
    if 'pagesize = 2048' in toml_txt:
        warnings.append('elish.toml has pagesize=2048 / base=0x10000000 (UniXNU-elish board.toml uses pagesize=4096 / base=0 / tags_offset=0x1e00000)')
    print(f'[PASS] elish-uefi overlay files present ({len(required)}/4); warnings={len(warnings)}')
    for w in warnings:
        print(f'  [WARN] {w}')
    return True


def main():
    print('=== 1. elish macOS 27.3 ADT, SW-PAC, XNU patch & UEFI checks ===')
    results = [
        run_step(
            'ADT generation & byte verify (macos-27)',
            [
                sys.executable, 'scripts/make-elish-macos-adt.py',
                '--macos-identity',
                '--dram-size', '0x200000000',
                '--owned-memory-size', '0x100000000',
                '--loader-inputs',
                '--packed-data-ramdisk',
                '--trust-cache',
                '--root-policies',
                '--unique-chip-id', '0123456789abcdef',
                '--chip-id', '6050',
                '--verify',
                '--output', 'build/elish/boot/macos27.adt',
            ],
        ),
        run_step(
            'ADT generation & byte verify (ipados-17)',
            [
                sys.executable, 'scripts/make-elish-macos-adt.py',
                '--ipad-identity',
                '--dram-size', '0x200000000',
                '--owned-memory-size', '0x100000000',
                '--verify',
                '--output', 'build/elish/boot/ipados17.adt',
            ],
        ),
        run_step('SW-PAC Tier 1 instruction/container tests', [sys.executable, 'scripts/test-rewrite-arm64e-pac.py']),
        run_step('SW-PAC Tier 1 rootfs pipeline tests', [sys.executable, 'scripts/test-prepare-arm64e-rootfs.py']),
    ]

    cc = shutil.which('clang')
    if cc:
        for name, src in [
            ('SW-PAC Tier 3 emulator host tests', 'package/SwPacTests.c'),
            ('SW-PAC Tier 2 patcher host tests', 'package/SwPacPatcherTests.c'),
        ]:
            out = ROOT / 'build' / (Path(src).stem)
            out.parent.mkdir(parents=True, exist_ok=True)
            ok = run_step(f'Compile {name}', [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-o', str(out), src])
            if ok:
                ok = run_step(f'Execute {name}', [str(out)])
            results.append(ok)
        # Verify freestanding arm64e Mach-O compilation of Tier 2 dynamic patcher
        patcher_obj = ROOT / 'build' / 'PipaSwPacPatcher_arm64e.o'
        results.append(run_step(
            'Cross-compile SW-PAC Tier 2 patcher (arm64e Mach-O)',
            [
                cc, '--target=arm64e-apple-macos26.0', '-std=c++17', '-O2',
                '-Wall', '-Wextra', '-Werror', '-ffreestanding', '-fno-exceptions', '-fno-rtti',
                '-c', '-o', str(patcher_obj), 'package/PipaSwPacPatcher.cpp',
            ],
        ))
    else:
        print('[SKIP] clang not found; C11 host tests skipped')

    results.append(check_xnu_patches())
    results.append(check_uefi_overlay())

    print('\n=== 2. Host toolchain readiness for full xnu-12377 / UEFI / boot.img build ===')
    check_tool('git', 'fetch repos & submodules')
    check_tool('clang', 'host tests & arm64e objects')
    check_tool('xcodebuild', 'UniXNU macOS kernel step')
    check_tool('mig', 'XNU Mach interface generator')
    check_tool('iig', 'XNU DriverKit generator (needs Xcode.app)')
    check_tool('ld64.lld', 'Mach-O linker (LLVM)')
    check_tool('lld-link', 'UEFI CLANGPDB build (LLVM)')
    check_tool('dtc', 'DTS -> DTB compilation')
    check_tool('mformat', 'FAT ESP payload (mtools)')
    check_tool('adb', 'on-device log & partition inspection')
    check_tool('fastboot', 'temporary boot.img testing')
    check_tool('qemu-system-aarch64', 'optional QEMU boot smoke test')
    check_tool('gh', 'optional GitHub Actions macos-26 runner')
    print(f'  {"python3":24s} {sys.version.split()[0]:44s} [UniXNU needs >= 3.11 for tomllib]')
    xcode_app = Path('/Applications/Xcode.app').exists()
    print(f'  {"/Applications/Xcode.app":24s} {"OK" if xcode_app else "MISSING":44s} [iphoneos SDK / iig / ld-classic]')

    print('\n=== 3. Summary ===')
    if all(results):
        print('ALL OFFLINE VERIFICATION CHECKS PASSED.')
        return 0
    print('ONE OR MORE OFFLINE VERIFICATION CHECKS FAILED.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
