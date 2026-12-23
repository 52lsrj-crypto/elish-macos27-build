#!/usr/bin/env python3
"""Generate the elish (Xiaomi Pad 5 Pro Wi-Fi, SM8250-AC) Apple Device Tree (ADT).

Supports both iPadOS 17.7.11 (--ipad-identity, baseline proven on real elish hardware)
and macOS 27.3 26C5035r (--macos-identity, Mac17,11 / K114cAP, xnu-12377.121.6).

Hardware values verified from elish-XNU/UniXNU-elish (updated 2026-12-19) and
SM8250 mainline constants:
  - DRAM base: 0x80000000; 8 GiB variant size = 0x200000000 (6+128 / 8+256 tiers)
  - arm-io APSS window: 0x17000000 / size 0x08000000
  - GICv3 distributor: 0x17a00000 / 0x10000, redistributor: 0x17a60000 / 0x100000 (stride 0x20000)
  - Hardware arch timer (CNTFRQ_EL0): 19200000 Hz (19.2 MHz).
    macOS 27 scales ticks by exact 5/4 via boot-arg `timebase-hz=24000000` (+ `timebase-user=1`).
  - Kryo 585 cores: 0x000..0x300 Cortex-A55 (E), 0x400..0x700 Cortex-A77 (P)
  - Userdata GPT (LUN 0, elish-XNU/UniXNU-elish): LBA 0x290000..0x3b036ff @ 4096 B/LBA
  - macOS 27 /defaults additions from UniXNU profiles/os/macos-27.3-26C5035r/profile.toml:
    insecure_hpr=1, fp-identity-scrambler-version=2
"""
from pathlib import Path
import argparse
import os
import struct
import uuid
import zlib

ROOT = Path(__file__).resolve().parents[1]

DRAM_BASE = 0x80000000
DEFAULT_DRAM_SIZE = 0x200000000   # 8 GiB elish (8+256GB tier)
ARMIO_BASE = 0x17000000
ARMIO_SIZE = 0x08000000
GIC_DIST = 0x17A00000
GIC_DIST_SIZE = 0x10000
GIC_REDIST = 0x17A60000
GIC_REDIST_SIZE = 0x100000
GIC_REDIST_STRIDE = 0x20000
TIMEBASE = 19200000
LITTLE_CORES = 4
MACOS27_DEFAULT_BOOT_UUID = '84581E99-85BE-4957-AC53-2947E887B3E4'
IPADOS17_DEFAULT_BOOT_UUID = '04769D26-2CA0-4825-B443-E2E5F88300F2'


def node(name, properties=(), children=()):
    properties = [('name', name.encode() + b'\0'), *properties]
    result = struct.pack('<II', len(properties), len(children))
    for key, data in properties:
        encoded = key.encode()
        if len(encoded) > 31:
            raise ValueError(f'ADT property name exceeds 31 bytes: {key}')
        result += struct.pack('<32sI', encoded, len(data))
        result += data + bytes(-len(data) % 4)
    return result + b''.join(children)


def empty_nvram_proxy():
    def header(name, size):
        raw = bytearray(struct.pack('<BBH12s', 0x70, 0, size // 16, name))
        checksum = sum(raw)
        while checksum > 255:
            checksum = (checksum & 255) + (checksum >> 8)
        raw[1] = checksum
        return raw

    image = bytearray(8192)
    image[:16] = header(b'nvram', 32)
    image[32:48] = header(b'common', 16 + 2048)
    free_at = 32 + 16 + 2048
    image[free_at:free_at + 16] = header(b'free', len(image) - free_at)
    struct.pack_into('<I', image, 16, zlib.adler32(image[20:]))
    return [
        ('nvram-bank-size', struct.pack('<I', len(image))),
        ('nvram-bank-count', struct.pack('<I', 1)),
        ('nvram-current-bank', struct.pack('<I', 0)),
        ('nvram-proxy-data', bytes(image)),
    ]


def macos_product_properties():
    """Mac17,11 product properties matching UniXNU profiles/os/macos-27.3-26C5035r/profile.toml."""
    return [
        ('product-name', b'MacBook Pro (14-inch PROLED XDR Display)\0'),
        ('product-description', b'MacBook Pro (14-inch PROLED XDR Display)\0'),
        ('model', b'xiaomi,elish\0'),
        ('fdr-product-type', b'Mac17,11\0'),
        ('sub-product-type', b'Mac17,11\0'),
        ('unique-model', b'K114cAP\0'),
        ('partition-style', b'macOS\0'),
        ('compatible-device-fallback', b'Mac17,7\0'),
        ('compatible-app-variant', b'MacFamily20,1\0'),
        ('app-macho-architecture', b'arm64\0'),
        ('artwork-device-idiom', b'mac\0'),
        ('artwork-display-gamut', b'Rec2020\0'),
        ('ideal-screen-colorspace', b'P3A\0'),
        ('artwork-dynamic-displaymode', b'0\0'),
        ('framebuffer-identifier', b'0\0'),
        ('chrome-identifier', b'0\0'),
        ('graphics-featureset-class', b'APPLE10\0'),
        ('graphics-featureset-fallbacks', b'APPLE9:APPLE8:APPLE7:APPLE6:APPLE5:APPLE4:APPLE3:APPLE3v1:APPLE2:APPLE1:GLES2,0\0'),
        ('mobiledevice-min-ver', b'1857\0'),
        ('udid-version', struct.pack('<I', 2)),
        ('artwork-scale-factor', struct.pack('<I', 2)),
        ('artwork-device-subtype', struct.pack('<I', 1986)),
        ('allow-32bit-apps', struct.pack('<I', 1)),
        ('oled-display', struct.pack('<I', 1)),
        ('has-round-cornered-mac-display', struct.pack('<I', 1)),
        ('partially-occluded-display', struct.pack('<I', 1)),
        ('supports-burnin-mitigation', struct.pack('<I', 1)),
        ('display-mirroring', struct.pack('<I', 1)),
        ('sandman-support', struct.pack('<I', 1)),
        ('lockdown-certtype', struct.pack('<I', 1)),
        ('has-virtualization', struct.pack('<I', 1)),
        ('upgradeable-memory', struct.pack('<I', 0)),
        ('single-stage-boot', struct.pack('<I', 1)),
        ('dual-iboot-support', struct.pack('<I', 1)),
        ('atomic-firmware-update-support', struct.pack('<I', 1)),
        ('ptp-large-files', struct.pack('<I', 1)),
    ]


def parse_adt(blob, offset=0):
    prop_count, child_count = struct.unpack_from('<II', blob, offset)
    pos = offset + 8
    props = {}
    for _ in range(prop_count):
        raw_name, length = struct.unpack_from('<32sI', blob, pos)
        pos += 36
        name = raw_name.split(b'\0', 1)[0].decode('ascii')
        data = blob[pos:pos + length]
        pos += length + (-length % 4)
        props[name] = data
    children = []
    for _ in range(child_count):
        child, pos = parse_adt(blob, pos)
        children.append(child)
    return {'props': props, 'children': children}, pos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        default=ROOT / 'build/elish/boot/macos27.adt')
    parser.add_argument('--dram-size', type=lambda v: int(v, 0),
                        default=DEFAULT_DRAM_SIZE,
                        help='Observed DRAM size (default 0x200000000 for 8 GiB elish)')
    parser.add_argument('--owned-memory-size', type=lambda v: int(v, 0), default=0x100000000,
                        help='DarwinBoot contiguous window request (default 4 GiB for 8 GiB RAM)')
    parser.add_argument('--owned-memory-excluded-ranges', type=int, default=64)
    parser.add_argument('--owned-memory-outside-ranges', type=int, default=64)
    parser.add_argument('--loader-inputs', action='store_true')
    parser.add_argument('--root-match-volume-uuid', default=None)
    parser.add_argument('--unique-chip-id', type=lambda v: int(v, 16), default=None)
    parser.add_argument('--chip-id', type=lambda v: int(v, 0), default=None)
    identity = parser.add_mutually_exclusive_group()
    identity.add_argument('--ipad-identity', action='store_true')
    identity.add_argument('--macos-identity', action='store_true')
    parser.add_argument('--cpu-regs', default='0,0x100,0x200,0x300,0x400,0x500,0x600,0x700')
    parser.add_argument('--psci-method', choices=['smc', 'hvc'], default='smc')
    parser.add_argument('--packed-data-ramdisk', action='store_true')
    parser.add_argument('--persistent-data', action='store_true')
    parser.add_argument('--trust-cache', action='store_true')
    parser.add_argument('--gpu-addon', action='store_true')
    parser.add_argument('--root-policies', action='store_true')
    parser.add_argument('--wlan-node', action='store_true')
    parser.add_argument('--verify', action='store_true',
                        help='Parse and assert the generated ADT structure before exiting')
    args = parser.parse_args()

    if args.dram_size <= 0:
        parser.error('--dram-size must be nonzero (elish 8 GiB = 0x200000000)')
    if (args.unique_chip_id is None) != (args.chip_id is None):
        parser.error('--unique-chip-id and --chip-id must be supplied together')
    if not (0x10000000 <= args.owned_memory_size <= 0x200000000) or args.owned_memory_size % 0x200000:
        parser.error('Owned memory must be 256 MiB..8 GiB aligned to 2 MiB')

    cpu_regs = [int(v, 0) for v in args.cpu_regs.split(',')]
    if (not cpu_regs or cpu_regs[0] != 0 or len(set(cpu_regs)) != len(cpu_regs)
            or len(cpu_regs) > 8 or any(r < 0 or r > 0x700 or r & 0xFF for r in cpu_regs)):
        parser.error('--cpu-regs must list up to 8 distinct Affinity1 cores 0x000..0x700, CPU 0 first')

    is_macos = args.macos_identity
    cpus = [node(f'cpu{i}', [
        ('state', b'running\0' if i == 0 else b'waiting\0'),
        ('reg', struct.pack('<I', reg)),
        ('device_type', b'cpu\0'),
        ('compatible', b'arm,cortex-a55\0' if reg >> 8 < LITTLE_CORES else b'arm,cortex-a77\0'),
        ('cluster-type', struct.pack('<I', ord('E' if reg >> 8 < LITTLE_CORES else 'P'))
         if is_macos else (b'E\0' if reg >> 8 < LITTLE_CORES else b'P\0')),
        ('timebase-frequency', struct.pack('<I', TIMEBASE)),
    ]) for i, reg in enumerate(cpu_regs)]

    if is_macos:
        root_props = [
            ('model', b'Mac17,11\0'),
            ('target-type', b'K114c\0'),
            ('target-sub-type', b'K114cAP\0'),
            ('manufacturer', b'Apple Inc.\0'),
            ('secure-root-prefix', b'md\0'),
            ('compatible', b'K114cAP\0xiaomi,elish\0qcom,sm8250\0'),
            ('#address-cells', struct.pack('<I', 2)),
            ('#size-cells', struct.pack('<I', 2)),
        ]
    elif args.ipad_identity:
        root_props = [
            ('model', b'iPad7,1\0'),
            ('target-type', b'J120\0'),
            ('compatible', b'J120AP\0xiaomi,elish\0qcom,sm8250\0'),
            ('#address-cells', struct.pack('<I', 2)),
            ('#size-cells', struct.pack('<I', 2)),
        ]
    else:
        root_props = [
            ('model', b'elish-first-boot\0'),
            ('compatible', b'xiaomi,elish\0qcom,sm8250\0'),
            ('#address-cells', struct.pack('<I', 2)),
            ('#size-cells', struct.pack('<I', 2)),
        ]

    seed_bytes = 256 if is_macos else 64
    boot_uuid = (str(uuid.UUID(args.root_match_volume_uuid)).upper()
                 if args.root_match_volume_uuid
                 else (MACOS27_DEFAULT_BOOT_UUID if is_macos else IPADOS17_DEFAULT_BOOT_UUID))

    chosen_props = [
        ('random-seed', os.urandom(seed_bytes)),
        ('kernel-ctrr-to-be-enabled', struct.pack('<I', 0)),
        *([('unique-chip-id', struct.pack('<Q', args.unique_chip_id)),
           ('chip-id', struct.pack('<I', args.chip_id))] if args.unique_chip_id is not None else []),
        ('osenvironment', b'main\0'),
        ('crypto-hash-method', b'sha2-384\0'),
        *([('cryptex1-certificate-format', b'x509\0'),
           ('boot-uuid', boot_uuid.encode() + b'\0'),
           ('apfs-preboot-uuid', boot_uuid.encode() + b'\0'),
           ('board-id', struct.pack('<I', 4)),
           ('security-domain', struct.pack('<I', 1)),
           ('certificate-production-status', struct.pack('<I', 0)),
           ('effective-production-status-ap', struct.pack('<I', 0)),
           ('certificate-security-mode', struct.pack('<I', 1)),
           ('effective-security-mode-sep', struct.pack('<I', 1))] if is_macos else []),
        *([('ephemeral-storage', struct.pack('<I', 1))]
          if (args.packed_data_ramdisk and not args.persistent_data) else []),
        ('darwinboot-memory-size', struct.pack('<Q', args.owned_memory_size)),
        *([('darwinboot-memory-excluded', bytes(16 * args.owned_memory_excluded_ranges))]
          if (is_macos and args.owned_memory_excluded_ranges) else []),
        *([('darwinboot-loader-inputs', bytes(64))] if (is_macos and args.loader_inputs) else []),
        *([('darwinboot-memory-outside', bytes(16 * args.owned_memory_outside_ranges))]
          if (is_macos and args.owned_memory_outside_ranges) else []),
        ('dram-base', struct.pack('<Q', DRAM_BASE)),
        ('dram-size', struct.pack('<Q', args.dram_size)),
        ('root-matching', (
            '<dict><key>IOProviderClass</key><string>IOMedia</string>'
            '<key>IOPropertyMatch</key><dict><key>UUID</key><string>'
            + boot_uuid + '</string></dict></dict>\0'
        ).encode()),
        ('amfi-only-platform-code', struct.pack('<I', 1)),
        *empty_nvram_proxy(),
    ]

    memory_map = []
    if args.packed_data_ramdisk:
        memory_map.append(('PackedRAMDisk', bytes(16)))
    if args.trust_cache:
        memory_map.append(('TrustCache', bytes(16)))
    if args.gpu_addon:
        memory_map.append(('GpuAddon', bytes(16)))
    if args.root_policies:
        memory_map.append(('RootPolicies', bytes(16)))

    chosen_children = [node('memory-map', memory_map), node('manifest-properties')]
    if is_macos:
        chosen_children.append(node('asmb', [
            ('lp-sip0', struct.pack('<Q', 0)),
            ('lp-sip1', struct.pack('<I', 1)),
        ]))

    defaults_props = [('sleep-disabled', struct.pack('<I', 1))]
    if is_macos:
        defaults_props.extend([
            ('insecure_hpr', struct.pack('<I', 1)),
            ('fp-identity-scrambler-version', struct.pack('<I', 2)),
        ])

    if is_macos:
        product_props = macos_product_properties()
    elif args.ipad_identity:
        product_props = [
            ('product-name', b'iPad Pro (12.9-inch) (2nd generation)\0'),
            ('model', b'xiaomi,elish\0'),
            ('artwork-device-idiom', b'pad\0'),
            ('artwork-device-subtype', struct.pack('<I', 2732)),
            ('artwork-scale-factor', struct.pack('<I', 2)),
            ('artwork-display-gamut', b'sRGB\0'),
            ('compatible-device-fallback', b'iPad6,7\0'),
            ('thin-bezel', struct.pack('<I', 1)),
        ]
    else:
        product_props = [('product-name', b'Xiaomi Pad 5 Pro\0'), ('model', b'xiaomi,elish\0')]

    armio_children = [
        node('intc', [
            ('compatible', b'arm,gic-v3\0'),
            ('reg', struct.pack('<4Q',
                                GIC_DIST - ARMIO_BASE, GIC_DIST_SIZE,
                                GIC_REDIST - ARMIO_BASE, GIC_REDIST_SIZE)),
            ('redistributor-stride', struct.pack('<Q', GIC_REDIST_STRIDE)),
        ]),
        node('ufshc', [('compatible', b'qcom,sm8250-ufshc\0')]),
    ]
    if args.wlan_node:
        armio_children.append(node('wlan', [('compatible', b'qcom,qca6390-wlan\0')]))

    tree = node('device-tree', root_props, [
        node('chosen', chosen_props, chosen_children),
        node('cpus', children=cpus),
        *([node('psci', [('compatible', b'arm,psci-1.0\0'),
                         ('method', args.psci_method.encode() + b'\0')])] if len(cpus) > 1 else []),
        node('defaults', defaults_props),
        node('options', []),
        *([node('buttons', [('compatible', b'buttons\0'),
                            ('device_type', b'buttons\0'),
                            ('button-names', b'hold\0voldown\0volup\0'),
                            ('home-button-type', struct.pack('<I', 2))])] if args.ipad_identity else []),
        node('product', product_props),
        node('arm-io', [
            ('device_type', b'arm-io\0'),
            ('#address-cells', struct.pack('<I', 2)),
            ('#size-cells', struct.pack('<I', 2)),
            ('ranges', struct.pack('<QQQ', 0, ARMIO_BASE, ARMIO_SIZE)),
        ], armio_children),
    ])

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(tree)

    if args.verify:
        parsed, end = parse_adt(tree)
        assert end == len(tree), f'trailing bytes: {len(tree) - end}'
        children = {c['props']['name'].rstrip(b'\0').decode(): c for c in parsed['children']}
        assert struct.unpack('<Q', children['chosen']['props']['dram-base'])[0] == DRAM_BASE
        assert struct.unpack('<Q', children['chosen']['props']['dram-size'])[0] == args.dram_size
        assert len(children['chosen']['props']['random-seed']) == seed_bytes
        assert len(children['cpus']['children']) == len(cpu_regs)
        assert struct.unpack('<I', children['cpus']['children'][0]['props']['timebase-frequency'])[0] == TIMEBASE
        if is_macos:
            assert parsed['props']['model'] == b'Mac17,11\0'
            assert children['product']['props']['model'] == b'xiaomi,elish\0'
            assert struct.unpack('<I', children['defaults']['props']['insecure_hpr'])[0] == 1
            assert struct.unpack('<I', children['defaults']['props']['fp-identity-scrambler-version'])[0] == 2
            chosen_kids = {c['props']['name'].rstrip(b'\0').decode(): c for c in children['chosen']['children']}
            assert 'asmb' in chosen_kids
            assert struct.unpack('<I', chosen_kids['asmb']['props']['lp-sip1'])[0] == 1

    mode = 'macos-27' if is_macos else ('ipados-17' if args.ipad_identity else 'minimal')
    print(f'elish ADT ({mode}): {len(tree)} bytes, {len(cpus)} CPUs, '
          f'dram {args.dram_size:#x}, owned {args.owned_memory_size:#x}, '
          f'hw_timebase {TIMEBASE} Hz -> {args.output}')


if __name__ == '__main__':
    main()
