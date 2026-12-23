#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Inject a non-deferred in-kernel IOHIDEventDriver personality for Transport=SPI
into __PRELINK_INFO.__info of a macOS 27.3 (26C5035r) fileset kernel.macho.

The stripped macOS 27.3 kernel.macho omits com.apple.iokit.IOHIDEventDriver and
com.apple.iokit.IOHIDEventDriverSafeBoot from __PRELINK_INFO.__info, leaving only
a game-controller personality under com.apple.iokit.IOHIDFamily. Mirrors the
USB personality injection in UniXNU-pipa-macos27/scripts/patch-xhci-single-ir.py.
"""
import argparse
import plistlib
import struct
from pathlib import Path


def inject_hid_personality(km_bytes: bytes) -> tuple[bytes, int, int]:
    buf = bytearray(km_bytes)
    magic, _, _, ftype, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", buf, 0)
    if magic != 0xFEEDFACF or ftype != 0xC:
        raise SystemExit(f"Expected 64-bit MH_FILESET Mach-O, got magic={magic:#x} filetype={ftype:#x}")
    loc = None
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", buf, off)
        if cmd == 0x19 and cmdsize >= 72:
            segname, _, _, _, _, _, _, nsects, _ = struct.unpack_from("<16sQQQQIIII", buf, off + 8)
            if segname.rstrip(b"\0") == b"__PRELINK_INFO":
                soff = off + 72
                for _ in range(nsects):
                    sname, _, _, ssz, sfo = struct.unpack_from("<16s16sQQI", buf, soff)
                    if sname.rstrip(b"\0") == b"__info":
                        loc = (sfo, ssz)
                    soff += 80
        off += cmdsize
    if loc is None:
        raise SystemExit("__PRELINK_INFO.__info not found")
    sfo, ssz = loc
    raw = bytes(buf[sfo : sfo + ssz])
    nul = raw.find(b"\0")
    pl = plistlib.loads(raw[:nul] if nul >= 0 else raw)
    hid_entry = next(
        d for d in pl["_PrelinkInfoDictionary"]
        if isinstance(d, dict) and d.get("CFBundleIdentifier") == "com.apple.iokit.IOHIDFamily"
    )
    pers = hid_entry.setdefault("IOKitPersonalities", {})
    pers["Elish SPI HID Event Driver"] = {
        "CFBundleIdentifier": "com.apple.iokit.IOHIDFamily",
        "IOClass": "IOHIDEventDriver",
        "IOPersonalityPublisher": "com.apple.iokit.IOHIDFamily",
        "IOProviderClass": "IOHIDInterface",
        "IOProbeScore": 100000,
        "Transport": "SPI",
        "DeviceUsagePairs": [
            {"DeviceUsagePage": 1, "DeviceUsage": 2},
            {"DeviceUsagePage": 1, "DeviceUsage": 1},
            {"DeviceUsagePage": 1, "DeviceUsage": 6},
            {"DeviceUsagePage": 12, "DeviceUsage": 1},
        ],
    }
    new_xml = plistlib.dumps(pl, fmt=plistlib.FMT_XML)
    if len(new_xml) + 1 > ssz:
        raise SystemExit(f"__PRELINK_INFO.__info overflow: {len(new_xml) + 1} > {ssz}")
    buf[sfo : sfo + ssz] = new_xml + b"\x00" * (ssz - len(new_xml))
    return bytes(buf), len(new_xml), ssz


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("kernel", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    out, xml_len, sec_len = inject_hid_personality(args.kernel.read_bytes())
    target = args.output or args.kernel
    target.write_bytes(out)
    print(f"PASS: injected 'Elish SPI HID Event Driver' into {target} ({xml_len:,}/{sec_len:,} B)")


if __name__ == "__main__":
    main()
