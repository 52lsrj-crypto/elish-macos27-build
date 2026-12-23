#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build Xiaomi Pad 5 Pro (elish, SM8250-AC) Milestone-2 macOS 27.3 (26C5035r) display archive.

Links ONLY the real Milestone-2 CPU-GOP bring-up stack into:
  build/native-legacy-display/libNativeLegacyDisplay.late.a

Included modules (all ABI-verified directly against macOS 27.3 26C5035r kernelcache):
  - GopFramebuffer/NativeLegacyDisplay.cpp (IOMobileFramebufferLegacy, 483 slots, 0x23a0)
  - GopFramebuffer/NativeGOPPresenter.cpp (late-init)
  - LegacyDefaultSurface27.cpp (BGRA IOSurface factory)
  - kits/elish/LegacyDisplayProbe.cpp (1600x2560 @ 275 PPI; triggers SW-PAC patcher,
    NativeUfs/NativeRamBlock, SoftwareAES, and AppleKeyStoreState)
  - SoftwareAES/NativeAES.cpp (IOAESAccelerator, 285 slots, 0x120, PAC diversity verified)
  - kits/elish/SoftwareAesProbe.cpp
  - AppleKeyStoreState/NativeKeyStoreEvents.cpp (late-init)
  - kits/elish/KeyStoreProbe.cpp
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/native-legacy-display'
OUT.mkdir(parents=True, exist_ok=True)
WORK = OUT / 'elish-m2'
WORK.mkdir(exist_ok=True)

sys.path.insert(0, str(ROOT / 'kits/XnuPrelink'))
from native_prelink import macho  # noqa: E402


def run(cmd, **kw):
    return subprocess.check_output([str(x) for x in cmd], timeout=120, **kw)


def require(cond, msg):
    if not cond:
        raise SystemExit(f'build-elish-display: {msg}')


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def macho_any(data: bytes):
    if len(data) >= 12 and struct.unpack_from('<I', data, 8)[0] & 0xFF == 2:
        data = data[:8] + bytes(4) + data[12:]
    return macho(data)


def text_bytes(path: Path) -> bytes:
    d = path.read_bytes()
    info = macho_any(d)
    sec = next(s for g in info['segments'] for s in g['sections'] if s['name'] == '__text')
    return d[sec['fileoff']:sec['fileoff'] + sec['size']]


def find_llvm_tool(name: str) -> Path:
    found = shutil.which(name)
    if found:
        return Path(found)
    tc = os.environ.get('UNIXNU_TOOLCHAIN')
    if tc and (Path(tc) / 'bin' / name).is_file():
        return Path(tc) / 'bin' / name
    return Path(run(['brew', '--prefix', 'llvm'], text=True).strip()) / 'bin' / name


def find_kernelcache() -> Path:
    cands = []
    for env_key in ('ELISH_MACOS_KERNELCACHE', 'PIPA_MACOS_KERNELCACHE'):
        if os.environ.get(env_key):
            cands.append(Path(os.environ[env_key]))
    if os.environ.get('UNIXNU_OUT'):
        cands.append(Path(os.environ['UNIXNU_OUT']) / 'ipsw/26C5035r/kernelcache.decompressed')
    cands.extend([
        ROOT / 'ipsw/26C5035r/kernelcache.decompressed',
        ROOT.parent / 'ipsw/26C5035r/kernelcache.decompressed',
    ])
    for p in ROOT.parents:
        cands.append(p / 'out/ipsw/26C5035r/kernelcache.decompressed')
        cands.append(p / 'ipsw/26C5035r/kernelcache.decompressed')
    found = next((p for p in cands if p.is_file()), None)
    require(found is not None, f'26C5035r kernelcache.decompressed not found (searched: {[str(c) for c in cands[:6]]})')
    return found


def find_kit_dir() -> Path:
    cands = [ROOT / 'kits/elish']
    if os.environ.get('UNIXNU_DEVICE'):
        cands.insert(0, Path(os.environ['UNIXNU_DEVICE']) / 'package')
    found = next((p for p in cands if (p / 'LegacyDisplayProbe.cpp').is_file()), None)
    require(found is not None, f'elish package dir with LegacyDisplayProbe.cpp not found (searched: {cands})')
    return found


def main():
    objcopy = find_llvm_tool('llvm-objcopy')
    recipe_path = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    require(recipe_path.is_file(), f'missing compile recipe: {recipe_path}')
    r = json.loads(recipe_path.read_text().strip().rstrip(','))

    clang_bin = r['arguments'][0]
    target_flag = next((a for a in r['arguments'] if a.startswith('--target=')), '--target=arm64e-apple-ios27.0')

    kit_dir = find_kit_dir()
    kc_path = find_kernelcache()
    gop_dir = ROOT / 'drivers/GopFramebuffer'
    aes_dir = ROOT / 'drivers/SoftwareAES'
    aks_dir = ROOT / 'drivers/AppleKeyStoreState'

    require((gop_dir / 'NativeLegacyDisplay.cpp').is_file(), f'missing {gop_dir}/NativeLegacyDisplay.cpp')
    require('NATIVE_LEGACY_MACOS' in (gop_dir / 'NativeLegacyDisplay.cpp').read_text(errors='ignore'),
            f'{gop_dir}/NativeLegacyDisplay.cpp lacks NATIVE_LEGACY_MACOS support')
    require((aes_dir / 'NativeAES.cpp').is_file() and (aes_dir / 'OriginalAESABI.h').is_file(),
            f'missing {aes_dir}/NativeAES.cpp or OriginalAESABI.h')
    require((aks_dir / 'NativeKeyStoreEvents.cpp').is_file(), f'missing {aks_dir}/NativeKeyStoreEvents.cpp')

    # Build base C++ command from XNU IOPlatformExpert recipe
    cmd = []
    args = r['arguments']
    i = 0
    placeholder = '__ELISH_SRC__'
    while i < len(args):
        val = args[i]
        if val == r['file']:
            cmd.append(placeholder)
        elif val == '-o':
            cmd += ['-o', '__ELISH_OBJ__']
            i += 1
        elif val == '-Xclang' and i + 1 < len(args) and args[i + 1].startswith('-W'):
            i += 1
        elif not val.startswith('-W'):
            cmd.append(val)
        i += 1
    cmd += [
        '-Wall', '-Wextra', '-Werror',
        '-Wno-unused-parameter', '-Wno-unnecessary-virtual-specifier',
        '-Wno-c99-designator', '-Wno-reorder-init-list',
        '-Wno-deprecated-enum-enum-conversion', '-Wno-deprecated-anon-enum-enum-conversion',
        '-Wno-deprecated-volatile', '-Wno-unknown-warning-option',
        '-Wno-missing-designated-field-initializers', '-Wno-unused-but-set-global',
        '-I', str(ROOT / '.cache/xnu-work/osfmk'),
        '-I', str(kit_dir),
    ]

    def cxx(src: Path, obj: Path, extra=()):
        c = [str(src) if x == placeholder else str(obj) if x == '__ELISH_OBJ__' else x for x in cmd] + list(extra)
        run(c, cwd=r['directory'])

    # Parse 26C5035r kernelcache
    kc_data = kc_path.read_bytes()

    def fileset_entries(blob: bytes):
        nc = struct.unpack_from('<I', blob, 16)[0]
        at = 32
        ents = {}
        for _ in range(nc):
            c, sz = struct.unpack_from('<II', blob, at)
            if c == 0x80000035:
                vm, fo, so = struct.unpack_from('<QQI', blob, at + 8)
                eid = blob[at + so:blob.index(b'\0', at + so)].decode()
                ents[eid] = (vm, fo)
            at += sz
        return ents

    def segs(blob: bytes):
        nc = struct.unpack_from('<I', blob, 16)[0]
        at = 32
        out_s = []
        for _ in range(nc):
            c, sz = struct.unpack_from('<II', blob, at)
            if c == 0x19:
                out_s.append(struct.unpack_from('<QQQQ', blob, at + 24))
            at += sz
        return out_s

    kc_segs = segs(kc_data)
    kc_kbase = min(vm for vm, vs, fo, fs in kc_segs if vm >= 0xFFFFFE0000000000 and fs > 0)

    def kc_read(va: int, n: int) -> bytes:
        for vm, vs, fo, fs in kc_segs:
            if vm <= va and va + n <= vm + min(vs, fs):
                return kc_data[fo + va - vm:fo + va - vm + n]
        raise SystemExit(f'26C5035r kernelcache: {va:#x} not file-backed')

    kc_ents = fileset_entries(kc_data)

    def entry_syms(eid: str):
        _, foff = kc_ents[eid]
        nc = struct.unpack_from('<I', kc_data, foff + 16)[0]
        p = foff + 32
        out_sym = {}
        for _ in range(nc):
            c, sz = struct.unpack_from('<II', kc_data, p)
            if c == 0x2:
                sy, cnt, sto, _ = struct.unpack_from('<4I', kc_data, p + 8)
                for idx in range(cnt):
                    ix, _, _, _, va = struct.unpack_from('<IBBHQ', kc_data, sy + idx * 16)
                    if va:
                        nm = kc_data[sto + ix:kc_data.index(b'\0', sto + ix)].decode('ascii', 'ignore')
                        out_sym[nm] = va
            p += sz
        return out_sym

    FAMILY = 'com.apple.iokit.IOMobileGraphicsFamily'
    board_kernel = ROOT.parent / 'kernel/kernel.macho'
    if board_kernel.exists():
        km_ents = fileset_entries(board_kernel.read_bytes())
        slide = km_ents[FAMILY][0] - kc_ents[FAMILY][0]
    else:
        slide = 0x000001F000000000

    objs = []
    src_hashes = {}

    def stage_late(src: Path, stem: str, extra=()):
        o = WORK / f'{stem}.o'
        lo = WORK / f'{stem}.late.o'
        cxx(src, o, extra=extra)
        run([objcopy, '--remove-section=__DATA,__mod_init_func',
             f'--globalize-symbol=__GLOBAL__sub_I_{src.name}', o, lo])
        require(text_bytes(o) == text_bytes(lo), f'{stem}: text changed during late-init staging')
        objs.append(lo)
        return o, lo

    def parse_vtable_relocs(o_path: Path, ztv_name: str, count: int):
        raw = o_path.read_bytes()
        img = macho_any(raw)
        st = next(p for c, p, _ in img['commands'] if c == 2)
        sy, scnt, strs, _ = struct.unpack_from('<4I', raw, st + 8)
        syms = []
        for idx in range(scnt):
            ix, kind, _, _, va = struct.unpack_from('<IBBHQ', raw, sy + idx * 16)
            syms.append((raw[strs + ix:raw.index(b'\0', strs + ix)].decode(), va, kind))
        vtable_va = next(va for nm, va, _ in syms if nm == ztv_name)
        relocs = {}
        vsec = None
        for seg in img['segments']:
            for sec in seg['sections']:
                if sec['va'] <= vtable_va < sec['va'] + sec['size']:
                    vsec = sec
                    ro, rc = struct.unpack_from('<2I', raw, sec['command_offset'] + 56)
                    for idx in range(rc):
                        off, bits = struct.unpack_from('<2I', raw, ro + idx * 8)
                        rtype = bits >> 28
                        if (bits >> 27) & 1 and rtype in (0, 11) and ((bits >> 25) & 3) == 3:
                            relocs[sec['va'] + off] = syms[bits & 0xFFFFFF][0]
        slots = [relocs.get(vtable_va + 16 + j * 8) for j in range(count)]
        require(all(slots) and (vtable_va + 16 + count * 8) not in relocs,
                f'{ztv_name}: expected exact {count} slots (missing={[j for j, x in enumerate(slots) if not x][:8]})')
        return raw, syms, vsec, vtable_va, slots

    def emit_bindings(prefix: str, bind_map: dict, data_syms: set, filter_undef=None):
        atxt = '.text\n.p2align 2\n'
        aaddr = ''
        for nm, va in sorted(bind_map.items()):
            if filter_undef is not None and nm not in filter_undef:
                continue
            if nm in data_syms:
                aaddr += f'.globl {nm}\n.set {nm}, {va + slide:#x}\n'
            else:
                aaddr += f'.globl {nm}.original\n.set {nm}.original, {va + slide:#x}\n'
                atxt += f'.globl {nm}\n{nm}:\n bti c\n b {nm}.original\n'
        bs = WORK / f'{prefix}-bindings.S'
        as_ = WORK / f'{prefix}-addresses.S'
        bs.write_text(atxt)
        as_.write_text(aaddr)
        for s_in, o_out in ((bs, WORK / f'{prefix}-bindings.o'), (as_, WORK / f'{prefix}-addresses.o')):
            run([clang_bin, target_flag, '-c', s_in, '-o', o_out])
            objs.append(o_out)

    # 1) IOMobileFramebufferLegacy (483 slots, 0x23a0)
    mfg_syms = entry_syms(FAMILY)
    ioav_syms = entry_syms('com.apple.iokit.IOAVFamily')
    surf_syms = entry_syms('com.apple.iokit.IOSurface')
    ztv_va = mfg_syms['__ZTV25IOMobileFramebufferLegacy']
    slot_vas = []
    for si in range(484):
        rw = struct.unpack('<Q', kc_read(ztv_va + 16 + si * 8, 8))[0]
        if si == 483:
            require(rw == 0, '26C5035r IOMobileFramebufferLegacy vtable must terminate at slot 483')
            break
        if rw == 0:
            slot_vas.append(0)
        elif (rw >> 63) & 1:
            slot_vas.append(kc_kbase + (rw & 0xFFFFFFFF))
        else:
            slot_vas.append(rw | 0xFFFFFE0000000000 if rw < 0xFFFF000000000000 else rw)
    pure_26 = [318, 320, 361, 362, 428, 429, 462, 463, 470]
    pure_target = slot_vas[318]
    require([j for j, v in enumerate(slot_vas) if v == pure_target] == pure_26, '26C5035r pure virtual slot mismatch')

    abi_h = '''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Generated statically from macOS 27.3 (26C5035r) IOMobileGraphicsFamily for elish.
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define NATIVE_LEGACY_CANCEL_SWAPS 1
#define NATIVE_LEGACY_LEAVES(LEAF)
extern "C" OSObject *native_legacy_default_surface_create(OSObject *,uint32_t,uint32_t);
static constexpr unsigned kLegacyCurrentSwap=8192,kLegacyVsyncClients=8312,
    kLegacyDefaultSurface=8472,kLegacySwapInfoTime=264,kLegacySwapInfoHeld=9114;
static constexpr unsigned kRequestRect0=17,kRequestRect1=81,kRequestSwapInfoA=1072,
    kRequestSwapInfoB=1136,kRequestMasks=1144,kRequestOptions=1156,kRequestDropReasons=1164,
    kRequestDims=1168,kRequestSurfaces=3336,kRequestNext=4040;
static constexpr unsigned kNotifyAsyncReference=24,kNotifyMask=120,kNotifyLastTime=128;
struct OriginalLegacySwapRequest;
struct OriginalLegacyStateRequest { uint32_t skipRequested,requested,skipPowered,powered; uint8_t changed; uint8_t pad[11]; };
class IOMobileFramebufferLegacy : public IOService {
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[0x23a0-sizeof(IOService)];
public:
 bool installDefaultSurface(uint32_t width,uint32_t height) {
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *root=nullptr,*surface=nullptr;
  memcpy(&surface,self+kLegacyDefaultSurface,sizeof(surface));
  if(surface)return true;
  memcpy(&root,self+8448,sizeof(root));
  if(!root)return false;
  surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  return true;
 }
 void installBootDimensions(uint32_t width,uint32_t height) {
  *reinterpret_cast<uint32_t *>(reinterpret_cast<unsigned char *>(this)+8624)=width;
  *reinterpret_cast<uint32_t *>(reinterpret_cast<unsigned char *>(this)+8628)=height;
 }
 const OriginalLegacySwapRequest *pendingSwapRequest() const {
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+8200,sizeof(request));return request;
 }
 static const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *request) {
  if(!request)return nullptr;
  const OriginalLegacySwapRequest *next=nullptr;
  memcpy(&next,reinterpret_cast<const unsigned char *>(request)+4040,sizeof(next));return next;
 }
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+8192,8);memcpy(&head,self+8200,8);memcpy(&tail,self+8208,8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+4040,8);memcpy(&previous,bytes+4048,8);
  if(previous!=self+8200)return false;
  if(next) {
   const void *link=self+8200;
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+4048,&link,8);
  } else if(tail!=bytes+4040)return false;
  memcpy(self+8192,&request,8);
  if(next) {memcpy(self+8200,&next,8);}
  else {const void *empty=nullptr,*emptyTail=self+8200;memcpy(self+8200,&empty,8);memcpy(self+8208,&emptyTail,8);}
  return true;
 }
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
    named_slots = {
        289: ' virtual IOReturn setDisplayDevice(uint32_t);\n',
        290: ' virtual bool isMainDisplay();\n',
        291: ' virtual IOReturn setDigitalOutMode(uint32_t,uint32_t);\n',
        294: ' virtual IOReturn getDotPitch(uint32_t *);\n',
        307: ' virtual IOReturn setGammaTable(void *);\n',
        312: ' virtual IOReturn setColorRemapMode(uint32_t);\n',
        313: ' virtual IOReturn getColorRemapMode(uint32_t *);\n',
        318: ' virtual IOReturn setNotifyTagMaskGated(uint32_t,void *,uint32_t)=0;\n',
        320: ' virtual IOReturn supportedFrameInfo(uint32_t,uint32_t *,char *,uint32_t *)=0;\n',
        343: ' virtual IOReturn swapSetColorMatrix(void *,uint32_t,uint32_t);\n',
        361: ' virtual IOReturn factoryPortal(void *,task_t)=0;\n',
        362: ' virtual IOReturn executeFactoryConfigurations()=0;\n',
        365: ' virtual void getDisplayDimensions(uint32_t *,uint32_t *);\n',
        409: ' virtual bool startHardware();\n',
        411: ' virtual void kickSwapQueue();\n',
        416: ' virtual void completeCurrentSwap();\n',
        417: ' virtual bool validateSwap(const OriginalLegacySwapRequest *);\n',
        420: ' virtual void create_default_fb_surface();\n',
        423: ' virtual bool getRefreshAttributes(uint64_t *,bool);\n',
        428: ' virtual IOReturn setFrameInfoNotificationState(void *,bool)=0;\n',
        429: ' virtual IOReturn doSwapInfoNotify(void *,const void *)=0;\n',
        461: ' virtual bool finfoSupportIOSharedQueue();\n',
        462: ' virtual IOReturn collectCompletionReports(uint32_t,void *,uint32_t *,uint32_t)=0;\n',
        463: ' virtual IOReturn notifyCrcReady(uint32_t)=0;\n',
        470: ' virtual bool cancelSwapsAfterTimeout()=0;\n',
        479: ' virtual int applyStateRequest(OriginalLegacyStateRequest *,bool);\n',
    }
    for si in range(272, 483):
        abi_h += named_slots.get(si, f' virtual __attribute__((deprecated("Unclassified ABI"))) void opaque{si}();\n')
    abi_h += '};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)==0x23a0,"Actual 26C5035r original instance extent");\n'
    (OUT / 'OriginalLegacyFramebufferABI.h').write_text(abi_h)

    nld_o, _ = stage_late(gop_dir / 'NativeLegacyDisplay.cpp', 'NativeLegacyDisplay',
                          extra=('-DNATIVE_LEGACY_MACOS=1', '-I', str(OUT), '-I', str(gop_dir)))
    _, nld_syms, _, _, compiled_483 = parse_vtable_relocs(nld_o, '__ZTV19NativeLegacyDisplay', 483)
    b26 = {
        '__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass': mfg_syms['__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass'],
        '__ZN25IOMobileFramebufferLegacyD2Ev': mfg_syms['__ZN25IOMobileFramebufferLegacyD2Ev'],
        '__ZN25IOMobileFramebufferLegacy10gMetaClassE': mfg_syms['__ZN25IOMobileFramebufferLegacy10gMetaClassE'],
        '__ZTV25IOMobileFramebufferLegacy': ztv_va,
        '_native_legacy_swap_info_dispatch': mfg_syms['__ZN25IOMobileFramebufferLegacy31swap_info_notify_dispatch_gatedEPNS_12SwapInfoBlobE'],
        '_native_legacy_hotplug_notify': mfg_syms['__ZN25IOMobileFramebufferLegacy14hotPlug_notifyEy'],
        '_native_legacy_vsync_notify': mfg_syms['__ZN25IOMobileFramebufferLegacy26swap_notify_dispatch_gatedEyyy'],
        '_native_legacy_set_refresh_properties': mfg_syms['__ZN25IOMobileFramebufferLegacy27setDisplayRefreshPropertiesEv'],
        '_native_legacy_ioav_timing': ioav_syms['__ZN22IOAVVideoTimingElement8withDataEPK19IOAVVideoTimingData16IOAVStandardType23IOAVVideoTimingStandard'],
        '_native_legacy_ioav_timing_colors': ioav_syms['__ZN22IOAVVideoTimingElement16setColorElementsEP7OSArray'],
        '_native_legacy_ioav_color': ioav_syms['__ZN21IOAVVideoColorElement16withCapabilitiesE16IOAVStandardTypej22IOAVVideoPixelEncoding26IOAVVideoColorDynamicRange18IOAVVideoColorEOTF20IOAVVideoColorimetrybPK12OSDictionaryS7_S7_PK5OSSet'],
        '_native_legacy_surface_create': surf_syms['__ZN13IOSurfaceRoot13createSurfaceEP4taskP12OSDictionary'],
        '_native_legacy_surface_allocate': surf_syms['__ZN9IOSurface8allocateEv'],
        '_native_legacy_surface_descriptor': surf_syms['__ZNK9IOSurface19getMemoryDescriptorEv'],
        '_native_legacy_surface_width': surf_syms['__ZNK9IOSurface8getWidthEv'],
        '_native_legacy_surface_height': surf_syms['__ZNK9IOSurface9getHeightEv'],
        '_native_legacy_surface_stride': surf_syms['__ZNK9IOSurface14getBytesPerRowEv'],
        '_native_legacy_surface_allocation': surf_syms['__ZNK9IOSurface12getAllocSizeEv'],
        '_native_legacy_surface_format': surf_syms['__ZNK9IOSurface14getPixelFormatEv'],
        '_native_legacy_surface_planes': surf_syms['__ZNK9IOSurface13getPlaneCountEv'],
    }
    for si, nm in enumerate(compiled_483):
        if '25IOMobileFramebufferLegacy' in nm:
            require(si not in pure_26, f'Pure virtual slot {si} left unbound: {nm}')
            b26[nm] = slot_vas[si]
    undef_legacy = {nm for nm, _, k in nld_syms if k == 1 and '25IOMobileFramebufferLegacy' in nm}
    require(not (undef_legacy - set(b26)), f'Unbound IOMobileFramebufferLegacy symbols: {sorted(undef_legacy - set(b26))}')
    emit_bindings('display', b26, {'__ZN25IOMobileFramebufferLegacy10gMetaClassE', '__ZTV25IOMobileFramebufferLegacy'})

    def src_key(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT))
        except ValueError:
            cand = ROOT / 'kits/elish' / p.name
            if cand.is_file():
                return str(cand.relative_to(ROOT))
            return str(p)

    # 2) NativeGOPPresenter + LegacyDisplayProbe + LegacyDefaultSurface27
    stage_late(gop_dir / 'NativeGOPPresenter.cpp', 'NativeGOPPresenter', extra=('-I', str(gop_dir)))
    probe_src = kit_dir / 'LegacyDisplayProbe.cpp'
    probe_o = WORK / 'LegacyDisplayProbe.o'
    ath11k_a = next((p for p in (
        Path(os.environ['ELISH_ATH11K_WIFI_ARCHIVE']) if os.environ.get('ELISH_ATH11K_WIFI_ARCHIVE') else None,
        ROOT / 'build/pipa-ath11k-wifi/libPipaAth11kWifi.a',
    ) if p and p.is_file() and p.stat().st_size > 65536), None)
    use_pipa_wifi = bool(
        ath11k_a
        and (kit_dir / 'PipaEthernet.cpp').is_file()
        and (kit_dir / 'PipaWifiPcie.cpp').is_file()
        and (kit_dir / 'PipaAirport.cpp').is_file()
    )
    probe_extra = ('-DNATIVE_LEGACY_MACOS=1', '-DELISH_USE_PIPA_WIFI=1') if use_pipa_wifi else ('-DNATIVE_LEGACY_MACOS=1',)
    cxx(probe_src, probe_o, extra=probe_extra)
    objs.append(probe_o)
    src_hashes[src_key(probe_src)] = sha(probe_src)

    defsurf_src = WORK / 'LegacyDefaultSurface27.cpp'
    defsurf_src.write_text('''// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" OSObject *native_legacy_surface_create(OSObject *,void *,OSDictionary *);
extern "C" IOReturn native_legacy_surface_allocate(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" OSObject *native_legacy_default_surface_create(OSObject *root,uint32_t width,uint32_t height) {
    if(!root || !width || !height || width>16384 || height>16384)return nullptr;
    const uint64_t stride=(uint64_t(width)*4+127)&~uint64_t(127);
    const uint64_t bytes=(stride*height+4095)&~uint64_t(4095);
    OSDictionary *properties=OSDictionary::withCapacity(6);
    if(!properties)return nullptr;
    const char *keys[]={"IOSurfaceWidth","IOSurfaceHeight","IOSurfaceBytesPerRow",
                        "IOSurfaceBytesPerElement","IOSurfacePixelFormat","IOSurfaceAllocSize"};
    const uint64_t values[]={width,height,stride,4,0x42475241,bytes};
    bool valid=true;
    for(unsigned i=0;i<6 && valid;++i) {
        OSNumber *number=OSNumber::withNumber(values[i],64);
        valid=number && properties->setObject(keys[i],number);
        if(number)number->release();
    }
    OSObject *surface=valid?native_legacy_surface_create(root,nullptr,properties):nullptr;
    properties->release();
    if(!surface){printf("elish-fb: default surface factory failed\\n");return nullptr;}
    IOReturn status=native_legacy_surface_allocate(surface);
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
    valid=status==kIOReturnSuccess && memory && memory->getLength()>=bytes &&
          native_legacy_surface_width(surface)==width && native_legacy_surface_height(surface)==height &&
          native_legacy_surface_stride(surface)==stride && native_legacy_surface_format(surface)==0x42475241 &&
          native_legacy_surface_planes(surface)==0;
    printf("elish-fb: default surface %p status 0x%x valid %u %ux%u stride %llu bytes %llu\\n",
           surface,status,valid,width,height,stride,bytes);
    if(!valid){surface->release();return nullptr;}
    return surface;
}
''')
    defsurf_o = WORK / 'LegacyDefaultSurface27.o'
    cxx(defsurf_src, defsurf_o)
    objs.append(defsurf_o)

    # 3) SoftwareAES (285 slots, 0x120, PAC diversity verified)
    aes_syms = entry_syms('com.apple.iokit.IOCryptoAcceleratorFamily')
    aztv_va = aes_syms['__ZTV16IOAESAccelerator']
    aslot_vas, aslot_divs = [], []
    for si in range(286):
        rw = struct.unpack_from('<Q', kc_read(aztv_va + 16 + si * 8, 8), 0)[0]
        if si == 285:
            require(rw == 0, '26C5035r IOAESAccelerator vtable must terminate at slot 285')
            break
        aslot_divs.append((rw >> 32) & 0xFFFF)
        if rw == 0:
            aslot_vas.append(0)
        elif (rw >> 63) & 1:
            aslot_vas.append(kc_kbase + (rw & 0x3FFFFFFF))
        else:
            aslot_vas.append(rw | 0xFFFFFE0000000000 if rw < 0xFFFF000000000000 else rw)
    aes_o, _ = stage_late(aes_dir / 'NativeAES.cpp', 'NativeAES',
                          extra=('-DNATIVE_AES_DARWIN26=1', '-I', str(aes_dir)))
    araw, asyms, avsec, avtable, acomp = parse_vtable_relocs(aes_o, '__ZTV9NativeAES', 285)
    for si in range(285):
        w_off = avsec['fileoff'] + (avtable + 16 + si * 8 - avsec['va'])
        got_div = (struct.unpack_from('<Q', araw, w_off)[0] >> 32) & 0xFFFF
        require(got_div == aslot_divs[si],
                f'NativeAES vtable slot {si} ({acomp[si]}) PAC diversity mismatch: {got_div:#06x} != {aslot_divs[si]:#06x}')
    abind = {
        '__ZN16IOAESAcceleratorC2EPK11OSMetaClass': aes_syms['__ZN16IOAESAcceleratorC2EPK11OSMetaClass'],
        '__ZN16IOAESAcceleratorD2Ev': aes_syms['__ZN16IOAESAcceleratorD2Ev'],
        '__ZN16IOAESAccelerator10gMetaClassE': aes_syms['__ZN16IOAESAccelerator10gMetaClassE'],
        '__ZTV16IOAESAccelerator': aztv_va,
    }
    for si, nm in enumerate(acomp):
        if '16IOAESAccelerator' in nm or '19IOCryptoAccelerator' in nm:
            abind[nm] = aslot_vas[si]
    aundef = {nm for nm, _, k in asyms if k == 1 and ('16IOAESAccelerator' in nm or '19IOCryptoAccelerator' in nm)}
    for nm in list(aundef):
        if nm not in abind and nm in aes_syms:
            abind[nm] = aes_syms[nm]
    require(not (aundef - set(abind)), f'Unbound IOAESAccelerator symbols: {sorted(aundef - set(abind))}')
    emit_bindings('aes', abind, {'__ZN16IOAESAccelerator10gMetaClassE', '__ZTV16IOAESAccelerator'}, filter_undef=aundef)

    aes_probe_src = kit_dir / 'SoftwareAesProbe.cpp'
    aes_probe_o = WORK / 'SoftwareAesProbe.o'
    cxx(aes_probe_src, aes_probe_o)
    objs.append(aes_probe_o)
    src_hashes[src_key(aes_probe_src)] = sha(aes_probe_src)

    # 4) AppleKeyStoreState (NativeKeyStoreEvents.cpp late-init + KeyStoreProbe.cpp)
    stage_late(aks_dir / 'NativeKeyStoreEvents.cpp', 'NativeKeyStoreEvents', extra=('-I', str(aks_dir)))
    aks_probe_src = kit_dir / 'KeyStoreProbe.cpp'
    aks_probe_o = WORK / 'KeyStoreProbe.o'
    cxx(aks_probe_src, aks_probe_o)
    objs.append(aks_probe_o)
    src_hashes[src_key(aks_probe_src)] = sha(aks_probe_src)

    # 5) en0 IOEthernetController (PipaEthernet.cpp when libPipaAth11kWifi.a is staged, else ElishEthernet.cpp),
    #    ABI-verified vs 26C5035r IONetworkingFamily
    eth_src = kit_dir / ('PipaEthernet.cpp' if use_pipa_wifi else 'ElishEthernet.cpp')
    eth_stem = eth_src.stem
    eth_ctrl_cls = 'PipaEthernetController' if use_pipa_wifi else 'ElishEthernetController'
    eth_iface_cls = 'PipaWifiInterface' if use_pipa_wifi else 'ElishEthernetInterface'
    eth_size_defs = (
        ('-DPIPA_ETHERNET_CONTROLLER_SIZE=0x118', '-DPIPA_ETHERNET_INTERFACE_SIZE=0x148')
        if use_pipa_wifi else
        ('-DELISH_ETHERNET_CONTROLLER_SIZE=0x118', '-DELISH_ETHERNET_INTERFACE_SIZE=0x148')
    )
    if eth_src.is_file() and 'com.apple.iokit.IONetworkingFamily' in kc_ents:
        net_syms = entry_syms('com.apple.iokit.IONetworkingFamily')
        ionet_cands = []
        for env_key in ('ELISH_IONETWORKING_FAMILY', 'PIPA_IONETWORKING_FAMILY'):
            if os.environ.get(env_key):
                ionet_cands.append(Path(os.environ[env_key]))
        ionet_cands.append(ROOT / '.cache/IONetworkingFamily-188')
        if os.environ.get('UNIXNU_DEVICE'):
            ionet_cands.append(Path(os.environ['UNIXNU_DEVICE']) / '.cache/IONetworkingFamily-188')
        ionet = next((p for p in ionet_cands if (p / 'IONetworkController.h').is_file()), None)
        require(ionet is not None,
                f'IONetworkingFamily-188 headers not found (set ELISH_IONETWORKING_FAMILY; searched {[str(c) for c in ionet_cands]})')
        macsdk = run(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], text=True).strip()
        ionet_inc = WORK / 'ionet-include/IOKit'
        ionet_inc.mkdir(parents=True, exist_ok=True)
        net_link = ionet_inc / 'network'
        if net_link.is_symlink() or net_link.exists():
            net_link.unlink()
        net_link.symlink_to(ionet.resolve())

        def family_slots(cls: str, count: int):
            base = net_syms[f'__ZTV{len(cls)}{cls}']
            out_slots = []
            for si in range(count + 1):
                rw = struct.unpack('<Q', kc_read(base + 16 + si * 8, 8))[0]
                if si == count:
                    require(rw == 0, f'26C5035r {cls} vtable must terminate at slot {count}')
                    break
                require((rw >> 63) and ((rw >> 48) & 1) and not ((rw >> 49) & 3),
                        f'26C5035r {cls} slot {si}: expected signed vtable entry')
                out_slots.append((kc_kbase + (rw & 0x3FFFFFFF), (rw >> 32) & 0xFFFF))
            return out_slots

        eslots = family_slots('IOEthernetController', 400)
        islots = family_slots('IOEthernetInterface', 346)
        epure = eslots[362][0]  # getHardwareAddress is pure

        eth_o = WORK / f'{eth_stem}.o'
        eth_lo = WORK / f'{eth_stem}.late.o'
        cxx(eth_src, eth_o, extra=(
            '-I', str(WORK / 'ionet-include'),
            '-idirafter', f'{macsdk}/System/Library/Frameworks/Kernel.framework/Headers',
            '-Wno-overloaded-virtual', '-Wno-inconsistent-missing-override',
            '-Wno-error=deprecated-declarations',
            *eth_size_defs,
        ))
        run([objcopy, '--remove-section=__DATA,__mod_init_func',
             f'--globalize-symbol=__GLOBAL__sub_I_{eth_stem}.cpp', eth_o, eth_lo])
        require(text_bytes(eth_o) == text_bytes(eth_lo), f'{eth_stem}: text changed during late-init staging')

        eraw = eth_o.read_bytes()
        eimg = macho_any(eraw)
        est = next(p for c, p, _ in eimg['commands'] if c == 2)
        esy, escnt, estrs, _ = struct.unpack_from('<4I', eraw, est + 8)
        esyms = []
        for eidx in range(escnt):
            eix, ekind, _, _, eva = struct.unpack_from('<IBBHQ', eraw, esy + eidx * 16)
            esyms.append((eraw[estrs + eix:eraw.index(b'\0', estrs + eix)].decode(), eva, ekind))
        efamily = tuple(f'{len(c)}{c}' for c in (
            'IONetworkController', 'IOEthernetController', 'IONetworkMedium',
            'IONetworkInterface', 'IOEthernetInterface'))

        def is_family(nm: str) -> bool:
            return any(c in nm for c in efamily)

        ebind = {nm: va for nm, va in net_syms.items() if is_family(nm)}
        eundef = {nm for nm, _, k in esyms if k == 1 and is_family(nm)}

        def check_vtable(cls: str, base: str, slots):
            _, _, evsec, evt, enames = parse_vtable_relocs(eth_o, f'__ZTV{len(cls)}{cls}', len(slots))
            own = (f'__ZN{len(cls)}{cls}', f'__ZNK{len(cls)}{cls}')
            mine = {}
            for si, nm in enumerate(enames):
                w = struct.unpack_from('<Q', eraw, evsec['fileoff'] + (evt + 16 + si * 8 - evsec['va']))[0]
                require((w >> 63) and ((w >> 32) & 0xFFFF) == slots[si][1],
                        f'{cls} vtable slot {si} ({nm}) PAC diversity {(w >> 32) & 0xFFFF:#06x} != {slots[si][1]:#06x}')
                if nm.startswith(own):
                    prefix = own[0] if nm.startswith(own[0]) else own[1]
                    mine[nm[len(prefix):]] = si
                elif is_family(nm):
                    require(slots[si][0] != epure, f'{cls} vtable slot {si} ({nm}) is pure in the collection')
                    require(ebind.setdefault(nm, slots[si][0]) == slots[si][0],
                            f'{cls} vtable slot {si} ({nm}) mismatch vs original entry')
                else:
                    require(si < 272, f'{cls} vtable slot {si} ({nm}) outside IOService slots')
            for nm in sorted(eundef - set(ebind)):
                tail = next((nm[len(q):] for q in (f'__ZN{len(base)}{base}', f'__ZNK{len(base)}{base}') if nm.startswith(q)), None)
                if tail in mine:
                    ebind[nm] = slots[mine[tail]][0]

        check_vtable(eth_ctrl_cls, 'IOEthernetController', eslots)
        check_vtable(eth_iface_cls, 'IOEthernetInterface', islots)
        eundef = {nm for nm in eundef if not (nm.endswith('.ptrauth') and nm[:-len('.ptrauth')] in ebind)}
        require(not (eundef - set(ebind)), f'Unbound IONetworkingFamily symbols: {sorted(eundef - set(ebind))}')
        etxt = '.text\n.p2align 2\n'
        eaddr = ''
        for nm in sorted(eundef):
            va = ebind[nm]
            if nm.endswith('10gMetaClassE') or nm.startswith('__ZTV'):
                eaddr += f'.globl {nm}\n.set {nm}, {va + slide:#x}\n'
            else:
                eaddr += f'.globl {nm}.original\n.set {nm}.original, {va + slide:#x}\n'
                etxt += f'.globl {nm}\n{nm}:\n bti c\n b {nm}.original\n'
        ebind_s = WORK / 'eth-bindings.S'
        eaddr_s = WORK / 'eth-addresses.S'
        ebind_s.write_text(etxt)
        eaddr_s.write_text(eaddr)
        for s_in, o_out in ((ebind_s, WORK / 'eth-bindings.o'), (eaddr_s, WORK / 'eth-addresses.o')):
            run([clang_bin, target_flag, '-c', s_in, '-o', o_out])
            objs.append(o_out)
        objs.append(eth_lo)
        src_hashes[src_key(eth_src)] = sha(eth_src)
        print(f'PASS: 26C5035r {eth_ctrl_cls} (400 slots) and {eth_iface_cls} (346 slots) staged, {len(eundef)} family bindings, PAC diversity verified')

    # 5b) Full live QCA6390 Wi-Fi (PipaWifiPcie + PipaAirport + libPipaAth11kWifi.a)
    if use_pipa_wifi:
        ath11k_inc_cands = []
        if os.environ.get('UNIXNU_DEVICE'):
            ath11k_inc_cands.append(Path(os.environ['UNIXNU_DEVICE']) / 'drivers/PipaAth11kWifi/include')
        ath11k_inc_cands.append(ROOT / 'drivers/PipaAth11kWifi/include')
        ath11k_inc = next((p for p in ath11k_inc_cands if p.is_dir()), None)
        require(ath11k_inc is not None, f'PipaAth11kWifi/include not found (searched {[str(c) for c in ath11k_inc_cands]})')
        wifi_inc = ('-I', str(kit_dir), '-I', str(kit_dir / 'elish-hw'), '-I', str(ath11k_inc))
        for stem in ('PipaWifiPcie', 'PipaAirport'):
            w_src = kit_dir / f'{stem}.cpp'
            w_o = WORK / f'{stem}.o'
            cxx(w_src, w_o, extra=wifi_inc)
            objs.append(w_o)
            src_hashes[src_key(w_src)] = sha(w_src)
        a_dir = WORK / 'ath11k-objs'
        if a_dir.exists():
            shutil.rmtree(a_dir)
        a_dir.mkdir(parents=True)
        run(['xcrun', 'ar', 'x', ath11k_a], cwd=a_dir)
        a_objs = sorted(p for p in a_dir.iterdir() if p.suffix == '.o')
        require(len(a_objs) >= 50, f'Expected >=50 objects in {ath11k_a}, got {len(a_objs)}')
        objs.extend(a_objs)
        print(f'PASS: 26C5035r live QCA6390 Wi-Fi (PipaWifiPcie + PipaAirport + {len(a_objs)} ath11k/Ath12kWifi objects) staged')

    # 6) Adreno 650 kernel driver (GpuProbe.cpp + embedded GMU/SQE/ZAP firmware + 26C5035r AGXAccelerator)
    gmu_fw = next((p for p in (
        Path(os.environ['ELISH_GMU_FIRMWARE']) if os.environ.get('ELISH_GMU_FIRMWARE') else None,
        ROOT / '.cache/firmware/gpu/a650_gmu.bin',
    ) if p and p.is_file()), None)
    sqe_fw = next((p for p in (
        Path(os.environ['ELISH_SQE_FIRMWARE']) if os.environ.get('ELISH_SQE_FIRMWARE') else None,
        ROOT / '.cache/firmware/linux-firmware/a650_sqe.fw',
    ) if p and p.is_file()), None)
    zap_fw = next((p for p in (
        Path(os.environ['ELISH_ZAP_FIRMWARE']) if os.environ.get('ELISH_ZAP_FIRMWARE') else None,
        ROOT / '.cache/firmware/gpu/a650_zap.elf',
    ) if p and p.is_file()), None)
    gpu_src = kit_dir / 'GpuProbe.cpp'
    if gmu_fw and sqe_fw and zap_fw and gpu_src.is_file():
        adreno_dir = next((p for p in (
            Path(os.environ['ELISH_ADRENO650_DIR']) if os.environ.get('ELISH_ADRENO650_DIR') else None,
            ROOT / 'drivers/Adreno650',
        ) if p and (p / 'NativeAdrenoGpuContext.h').is_file()), None)
        smmu_dir = next((p for p in (
            Path(os.environ['ELISH_SMMU4K_DIR']) if os.environ.get('ELISH_SMMU4K_DIR') else None,
            ROOT / 'kits/ArmSmmu4K',
        ) if p and list(p.glob('ArmSmmu4K*.h'))), None)
        gmu_hdr_dir = kit_dir / 'elish-hw' if (kit_dir / 'elish-hw/A650Gmu.h').is_file() else kit_dir
        require(adreno_dir is not None, 'Adreno650 dir not found (set ELISH_ADRENO650_DIR)')
        require(smmu_dir is not None, 'ArmSmmu4K dir not found (set ELISH_SMMU4K_DIR)')

        gpu_o = WORK / 'GpuProbe.o'
        cxx(gpu_src, gpu_o, extra=(
            '-I', str(gmu_hdr_dir),
            '-I', str(adreno_dir),
            '-I', str(smmu_dir),
            '-I', str(ROOT / 'kits/AdrenoFirmware'),
            '-I', str(ROOT / 'kits/AdrenoPM4'),
        ))
        objs.append(gpu_o)
        src_hashes[src_key(gpu_src)] = sha(gpu_src)

        # Embed firmware images into C objects using XNU's C compile recipe
        c_recipe_path = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
        require(c_recipe_path.is_file(), f'missing C compile recipe: {c_recipe_path}')
        cr = json.loads(c_recipe_path.read_text().strip().rstrip(','))

        def cc_embed(c_src: Path, c_obj: Path):
            ccmd = []
            cargs = cr['arguments']
            ci = 0
            while ci < len(cargs):
                cv = cargs[ci]
                if cv == cr['file']:
                    ccmd.append(str(c_src))
                elif cv in ('-o', '-MF', '-MT', '-MJ'):
                    if cv == '-o':
                        ccmd += ['-o', str(c_obj)]
                    ci += 1
                elif cv == '-Xclang' and ci + 1 < len(cargs) and cargs[ci + 1].startswith('-W'):
                    ci += 1
                elif not cv.startswith('-W'):
                    ccmd.append(cv)
                ci += 1
            run(ccmd, cwd=cr['directory'])
            objs.append(c_obj)

        for sym_prefix, fw_path, stem in (
            ('native_gpu_gmu_firmware', gmu_fw, 'GmuFirmware'),
            ('native_gpu_sqe_firmware', sqe_fw, 'SqeFirmware'),
            ('native_gpu_zap_firmware', zap_fw, 'ZapFirmware'),
        ):
            blob = fw_path.read_bytes()
            if stem == 'ZapFirmware':
                require(len(blob) >= 52 and blob[:5] == b'\x7fELF\x01', f'{fw_path} is not a 32-bit ELF')
            else:
                require(len(blob) >= 16 and len(blob) % 4 == 0, f'{fw_path} invalid firmware length')
            fw_c = WORK / f'{stem}.c'
            fw_c.write_text(
                f'// {fw_path.name}, sha256 {sha(fw_path)}\n#include <stdint.h>\n'
                f'const uint8_t {sym_prefix}[] __attribute__((aligned(16))) = {{{",".join(map(str, blob))}}};\n'
                f'const uint32_t {sym_prefix}_size = {len(blob)};\n'
            )
            cc_embed(fw_c, WORK / f'{stem}.o')
        print(f'PASS: embedded Adreno 650 firmware (gmu={gmu_fw.stat().st_size:,} B, sqe={sqe_fw.stat().st_size:,} B, zap={zap_fw.stat().st_size:,} B)')

        # Stage macOS 27.3 (26C5035r) AGXAccelerator (IOGraphicsFamily::IOAccelerator, size 136, 272 slots)
        accel_plan_p = next((p for p in (
            ROOT / 'scripts/data/ioaccelerator-base-abi-26C5035r.json',
            Path(os.environ['UNIXNU_CORE']) / 'scripts/data/ioaccelerator-base-abi-26C5035r.json' if os.environ.get('UNIXNU_CORE') else None,
        ) if p and p.is_file()), None)
        require(accel_plan_p is not None, 'missing ioaccelerator-base-abi-26C5035r.json')
        aplan = json.loads(accel_plan_p.read_text())
        require(aplan.get('base_class') == 'IOAccelerator' and aplan.get('instance_bytes') == 136
                and aplan.get('virtual_entries') == 272 and not aplan.get('operational_overrides'),
                f'Unexpected 26C5035r IOAccelerator ABI plan: {accel_plan_p}')
        (WORK / 'OriginalAcceleratorABI.h').write_text(
            '// SPDX-License-Identifier: MIT\n'
            '#pragma once\n'
            '#include <IOKit/IOService.h>\n'
            'class IOAccelerator : public IOService {\n'
            ' OSDeclareAbstractStructors(IOAccelerator)\n'
            '};\n'
            '#define NATIVE_ACCELERATOR_BASE IOAccelerator\n'
            'static_assert(sizeof(IOService)==136 && sizeof(NATIVE_ACCELERATOR_BASE)==136,"Qualified original accelerator base extent");\n'
        )
        accel_cpp = WORK / 'NativeAdrenoAccelerator.cpp'
        accel_cpp.write_text(
            '// SPDX-License-Identifier: MIT\n'
            '#include "OriginalAcceleratorABI.h"\n'
            '#include <IOKit/IOUserClient.h>\n'
            'extern "C" IOReturn native_adreno_new_user_client(IOService *,task_t,void *,UInt32,OSDictionary *,IOUserClient **,unsigned);\n'
            'extern "C" boolean_t PE_parse_boot_argn(const char *,void *,int);\n'
            'extern "C" void native_adreno_note_property_read(const char *);\n'
            'class AGXAccelerator : public NATIVE_ACCELERATOR_BASE {\n'
            '    OSDeclareDefaultStructors(AGXAccelerator)\n'
            'public:\n'
            '    IOReturn newUserClient(task_t owningTask,void *securityID,UInt32 type,OSDictionary *properties,\n'
            '        IOUserClient **handler) APPLE_KEXT_OVERRIDE;\n'
            '    OSObject *copyProperty(const OSSymbol *key) const APPLE_KEXT_OVERRIDE;\n'
            '    OSObject *copyProperty(const OSString *key) const APPLE_KEXT_OVERRIDE;\n'
            '    OSObject *copyProperty(const char *key) const APPLE_KEXT_OVERRIDE;\n'
            '};\n'
            'OSDefineMetaClassAndStructors(AGXAccelerator,NATIVE_ACCELERATOR_BASE)\n'
            'IOReturn AGXAccelerator::newUserClient(task_t owningTask,void *securityID,UInt32 type,OSDictionary *properties,\n'
            '    IOUserClient **handler) {\n'
            '    unsigned limit=0;\n'
            '    PE_parse_boot_argn("gpu-metal-opens",&limit,sizeof(limit));\n'
            '    return native_adreno_new_user_client(this,owningTask,securityID,type,properties,handler,limit);\n'
            '}\n'
            'OSObject *AGXAccelerator::copyProperty(const OSSymbol *key) const {\n'
            '    native_adreno_note_property_read(key?key->getCStringNoCopy():nullptr);\n'
            '    return IORegistryEntry::copyProperty(key);\n'
            '}\n'
            'OSObject *AGXAccelerator::copyProperty(const OSString *key) const {\n'
            '    native_adreno_note_property_read(key?key->getCStringNoCopy():nullptr);\n'
            '    return IORegistryEntry::copyProperty(key);\n'
            '}\n'
            'OSObject *AGXAccelerator::copyProperty(const char *key) const {\n'
            '    native_adreno_note_property_read(key);\n'
            '    return IORegistryEntry::copyProperty(key);\n'
            '}\n'
            'extern "C" IOService *native_adreno_accelerator_allocate(void) {return new AGXAccelerator;}\n'
            'extern "C" unsigned native_adreno_accelerator_instance_size(void) {return sizeof(AGXAccelerator);}\n'
        )
        accel_o = WORK / 'NativeAdrenoAccelerator.o'
        accel_lo = WORK / 'NativeAdrenoAccelerator.late.o'
        cxx(accel_cpp, accel_o, extra=('-I', str(WORK), '-Wno-overloaded-virtual'))
        run([objcopy, '--remove-section=__DATA,__mod_init_func',
             '--globalize-symbol=__GLOBAL__sub_I_NativeAdrenoAccelerator.cpp', accel_o, accel_lo])
        require(text_bytes(accel_o) == text_bytes(accel_lo), 'NativeAdrenoAccelerator: text changed during late-init staging')
        araw = accel_o.read_bytes()
        aimg = macho_any(araw)
        ast = next(p for c, p, _ in aimg['commands'] if c == 2)
        asy, ascnt, astrs, _ = struct.unpack_from('<4I', araw, ast + 8)
        asyms = []
        for aidx in range(ascnt):
            aix, akind, _, _, ava = struct.unpack_from('<IBBHQ', araw, asy + aidx * 16)
            asyms.append((araw[astrs + aix:araw.index(b'\0', astrs + aix)].decode(), ava, akind))
        abind = {
            '__ZN13IOAcceleratorC2EPK11OSMetaClass': int(aplan['protected_compatible_constructor_aliases'][0], 16),
            '__ZN13IOAcceleratorD2Ev': int(aplan['nondeleting_destructor'], 16),
            '__ZN13IOAccelerator10gMetaClassE': int(aplan['metaclass'], 16),
        }
        aundef = {nm for nm, _, k in asyms if k == 1 and '13IOAccelerator' in nm}
        require(aundef and not (aundef - set(abind)), f'Unexpected IOAccelerator imports: {sorted(aundef - set(abind))}')
        aslide = int(aplan['collection_slide'], 16)
        atxt, aaddr = '.text\n.p2align 2\n', ''
        for nm, va in sorted(abind.items()):
            if nm not in aundef:
                continue
            if nm.endswith('gMetaClassE'):
                aaddr += f'.globl {nm}\n.set {nm}, {va + aslide:#x}\n'
            else:
                aaddr += f'.globl {nm}.original\n.set {nm}.original, {va + aslide:#x}\n'
                atxt += f'.globl {nm}\n{nm}:\n bti c\n b {nm}.original\n'
        abind_s = WORK / 'accel-bindings.S'
        aaddr_s = WORK / 'accel-addresses.S'
        abind_s.write_text(atxt)
        aaddr_s.write_text(aaddr)
        for s_in, o_out in ((abind_s, WORK / 'accel-bindings.o'), (aaddr_s, WORK / 'accel-addresses.o')):
            run([clang_bin, target_flag, '-c', s_in, '-o', o_out])
            objs.append(o_out)
        objs.append(accel_lo)
        print('PASS: 26C5035r AGXAccelerator (IOGraphicsFamily::IOAccelerator, size 136, 272 slots) staged')

    # 7) elish Novatek NT36523 SPI touch + PM8150 SPMI buttons + 26C5035r IOHIDDevice (ElishMacHidInput)
    touch_fw = next((p for p in (
        Path(os.environ['ELISH_TOUCH_FIRMWARE']) if os.environ.get('ELISH_TOUCH_FIRMWARE') else None,
        ROOT / '.cache/firmware/touch/novatek_nt36523_k81a_fw01.bin',
    ) if p and p.is_file()), None)
    touch_refs = Path(os.environ['ELISH_TOUCH_REFS']) if os.environ.get('ELISH_TOUCH_REFS') else None
    geni_dir = next((p for p in (
        Path(os.environ['ELISH_GENISPI_DIR']) if os.environ.get('ELISH_GENISPI_DIR') else None,
        ROOT / 'drivers/QcomGeniSpi',
    ) if p and (p / 'GeniSpi.c').is_file() and (p / 'GeniSpi.h').is_file()), None)
    hid_src = kit_dir / 'ElishMacHidInput.cpp'
    touch_hw = kit_dir / 'elish-hw/touch'
    if touch_fw and touch_refs and geni_dir and hid_src.is_file() and (touch_hw / 'board.patch').is_file():
        require('com.apple.iokit.IOHIDFamily' in kc_ents, 'missing IOHIDFamily in 26C5035r kernelcache')
        require(sha(touch_fw) == '33d2e0a9217df7e898a96728631f3b6decd85ddb7d4112b38b9d7d6d162d6938',
                f'Unexpected NT36523 firmware SHA-256: {sha(touch_fw)}')
        t_out = WORK / 'elish-touch'
        t_board = t_out / 'board'
        t_nvt = t_out / 'novatek'
        if t_out.exists():
            shutil.rmtree(t_out)
        t_board.mkdir(parents=True)
        t_nvt.mkdir(parents=True)
        for d_dir, repo_name, rev, flist, p_name in (
            (t_board, 'UniXNU-pipa', 'cdb3d62771e31d48d832853ee0c90964346d78da',
             ['TouchProbe.cpp', 'TouchBoard.h', 'SmmuBypass.h', 'TouchState.cpp', 'HidInputProbe.cpp', 'Buttons.c', 'ButtonsCore.h'],
             'board.patch'),
            (t_nvt, 'PipaNovatekTouch', '0025115b7125b53e582f7c6934bb27610d001647',
             ['NvtProtocol.c', 'NvtProtocol.h', 'LICENSE', 'NOTICE'],
             'novatek.patch'),
        ):
            for fname in flist:
                sp = ('package/' + fname) if d_dir == t_board else fname
                (d_dir / fname).write_bytes(run(['git', '-C', touch_refs / repo_name, 'show', f'{rev}:{sp}']))
            env_patch = dict(os.environ, GIT_CEILING_DIRECTORIES=str(t_out))
            subprocess.run(['git', 'apply', str(touch_hw / p_name)], cwd=d_dir, env=env_patch, check=True)

        # Build macOS 27.3 IOHIDFamily::IOHIDDevice ABI header (334 slots, 0xd0)
        hid_syms = entry_syms('com.apple.iokit.IOHIDFamily')
        hztv_va = hid_syms['__ZTV11IOHIDDevice']
        hslot_vas, hslot_divs = [], []
        for si in range(335):
            rw = struct.unpack_from('<Q', kc_read(hztv_va + 16 + si * 8, 8), 0)[0]
            if si == 334:
                require(rw == 0, '26C5035r IOHIDDevice vtable must terminate at slot 334')
                break
            hslot_divs.append((rw >> 32) & 0xffff)
            if rw == 0:
                hslot_vas.append(0)
            elif (rw >> 63) & 1:
                hslot_vas.append(kc_kbase + (rw & 0x3fffffff))
            else:
                hslot_vas.append(rw | 0xfffffe0000000000 if rw < 0xffff000000000000 else rw)
        require(len(hslot_vas) == 334, '26C5035r IOHIDDevice must have 334 vtable slots')

        hid_abi = (
            '// SPDX-License-Identifier: BSD-2-Clause-Patent\n'
            '// Generated statically from macOS 27.3 (26C5035r) IOHIDFamily IOHIDDevice.\n'
            '#pragma once\n'
            '#include <IOKit/IOService.h>\n'
            '#include <IOKit/IOMemoryDescriptor.h>\n'
            'class IOHIDElementPrivate;\n'
            'class IOHIDEventQueue;\n'
            'class IOHIDCompletion;\n'
            'class IOBufferMemoryDescriptor;\n'
            'enum IOHIDReportType {\n'
            '    kIOHIDReportTypeInput = 0,\n'
            '    kIOHIDReportTypeOutput = 1,\n'
            '    kIOHIDReportTypeFeature = 2\n'
            '};\n'
            'class IOHIDDevice : public IOService {\n'
            '    OSDeclareAbstractStructors(IOHIDDevice)\n'
            '    unsigned char originalHidPrivate[0xd0 - sizeof(IOService)];\n'
            'public:\n'
            '    using IOService::setProperty;\n'
            '    using IOService::matchPropertyTable;\n'
            '    using IOService::newUserClient;\n'
            '    kern_return_t Dispatch(const IORPC rpc) override;\n'
            '    void free() override;\n'
            '    bool init(OSDictionary *properties = nullptr) override;\n'
            '    bool setProperty(const OSSymbol *aKey, OSObject *anObject) override;\n'
            '    bool willTerminate(IOService *provider, IOOptionBits options) override;\n'
            '    bool didTerminate(IOService *provider, IOOptionBits options, bool *defer) override;\n'
            '    IOReturn configureReport(IOReportChannelList *channels, IOReportConfigureAction action, void *result, void *destination) override;\n'
            '    IOReturn updateReport(IOReportChannelList *channels, IOReportUpdateAction action, void *result, void *destination) override;\n'
            '    bool start(IOService *provider) override;\n'
            '    void stop(IOService *provider) override;\n'
            '    bool handleOpen(IOService *forClient, IOOptionBits options, void *arg) override;\n'
            '    void handleClose(IOService *forClient, IOOptionBits options) override;\n'
            '    bool handleIsOpen(const IOService *forClient) const override;\n'
            '    bool matchPropertyTable(OSDictionary *table, SInt32 *score) override;\n'
            '    IOReturn message(UInt32 type, IOService *provider, void *argument = nullptr) override;\n'
            '    IOReturn newUserClient(task_t owningTask, void *securityID, UInt32 type, OSDictionary *properties, IOUserClient **handler) override;\n'
        )
        hid_named = {
            275: '    virtual OSString *newTransportString() const;\n',
            276: '    virtual OSString *newManufacturerString() const;\n',
            277: '    virtual OSString *newProductString() const;\n',
            278: '    virtual OSNumber *newVendorIDNumber() const;\n',
            279: '    virtual OSNumber *newProductIDNumber() const;\n',
            284: '    virtual IOReturn newReportDescriptor(IOMemoryDescriptor **descriptor) const = 0;\n',
            285: '    virtual IOReturn handleReport(IOMemoryDescriptor *report, IOHIDReportType reportType = kIOHIDReportTypeInput, IOOptionBits options = 0);\n',
            287: '    virtual IOReturn setReport(IOMemoryDescriptor *report, IOHIDReportType reportType, IOOptionBits options = 0);\n',
        }
        for si in range(272, 334):
            hid_abi += hid_named.get(si, f'    virtual void opaqueHid{si}();\n')
        hid_abi += '};\nstatic_assert(sizeof(IOHIDDevice) == 0xd0, "26C5035r IOHIDDevice size");\n'
        (t_out / 'OriginalHidDeviceMacABI.h').write_text(hid_abi)

        # Compile ElishMacHidInput.cpp and verify all 334 vtable slots + PAC diversities
        hid_o = t_out / 'ElishMacHidInput.o'
        hid_lo = t_out / 'ElishMacHidInput.late.o'
        cxx(hid_src, hid_o, extra=('-I', str(t_out), '-Wno-overloaded-virtual'))
        run([objcopy, '--remove-section=__DATA,__mod_init_func',
             '--globalize-symbol=__GLOBAL__sub_I_ElishMacHidInput.cpp', hid_o, hid_lo])
        require(text_bytes(hid_o) == text_bytes(hid_lo), 'ElishMacHidInput: text changed during late-init staging')
        hraw = hid_o.read_bytes()
        himg = macho_any(hraw)
        hst = next(p for c, p, _ in himg['commands'] if c == 2)
        hsy, hscnt, hstrs, _ = struct.unpack_from('<4I', hraw, hst + 8)
        hsyms = []
        for hidx in range(hscnt):
            hix, hkind, _, _, hva = struct.unpack_from('<IBBHQ', hraw, hsy + hidx * 16)
            hsyms.append((hraw[hstrs + hix:hraw.index(b'\0', hstrs + hix)].decode(), hva, hkind))
        _, _, hvsec, hvtable, hcomp = parse_vtable_relocs(hid_o, '__ZTV16ElishMacHidInput', 334)
        for si in (12, 22, 77, 79, 132, 133, 137, 138, 190, 191, 195, 196, 197, 205, 236, 244, 275, 276, 277, 278, 279, 284, 285):
            w_val = struct.unpack_from('<Q', hraw, hvsec['fileoff'] + (hvtable + 16 + si * 8 - hvsec['va']))[0]
            got_div = (w_val >> 32) & 0xffff
            require(got_div == hslot_divs[si],
                    f'ElishMacHidInput vtable slot {si} ({hcomp[si]}) PAC diversity mismatch: got {got_div:#06x} != {hslot_divs[si]:#06x}')
        hbind = {
            '__ZN11IOHIDDeviceC2EPK11OSMetaClass': hid_syms['__ZN11IOHIDDeviceC2EPK11OSMetaClass'],
            '__ZN11IOHIDDeviceD2Ev': hid_syms['__ZN11IOHIDDeviceD2Ev'],
            '__ZN11IOHIDDevice10gMetaClassE': hid_syms['__ZN11IOHIDDevice10gMetaClassE'],
            '__ZTV11IOHIDDevice': hztv_va,
            '__ZN11IOHIDDevice5startEP9IOService': hid_syms['__ZN11IOHIDDevice5startEP9IOService'],
            '__ZN11IOHIDDevice4stopEP9IOService': hid_syms['__ZN11IOHIDDevice4stopEP9IOService'],
            '__ZN11IOHIDDevice4freeEv': hid_syms['__ZN11IOHIDDevice4freeEv'],
        }
        for si, nm in enumerate(hcomp):
            if '11IOHIDDevice' in nm:
                require(si != 284, f'Pure virtual slot 284 left unbound: {nm}')
                hbind[nm] = hslot_vas[si]
        hundef = {nm for nm, _, k in hsyms if k == 1 and '11IOHIDDevice' in nm}
        hundef = {nm for nm in hundef if not (nm.endswith('.ptrauth') and nm[:-len('.ptrauth')] in hbind)}
        require(not (hundef - set(hbind)), f'Unbound IOHIDDevice symbols: {sorted(hundef - set(hbind))}')
        hdata = {'__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice'}
        htxt, haddr = '.text\n.p2align 2\n', ''
        for nm, va in sorted(hbind.items()):
            if nm not in hundef:
                continue
            if nm in hdata:
                haddr += f'.globl {nm}\n.set {nm}, {va + slide:#x}\n'
            else:
                haddr += f'.globl {nm}.original\n.set {nm}.original, {va + slide:#x}\n'
                htxt += f'.globl {nm}\n{nm}:\n bti c\n b {nm}.original\n'
        hbind_s, haddr_s = t_out / 'hid-bindings.S', t_out / 'hid-addresses.S'
        hbind_s.write_text(htxt)
        haddr_s.write_text(haddr)
        for s_in, o_out in ((hbind_s, t_out / 'hid-bindings.o'), (haddr_s, t_out / 'hid-addresses.o')):
            run([clang_bin, target_flag, '-c', s_in, '-o', o_out])
            objs.append(o_out)
        objs.append(hid_lo)
        src_hashes[src_key(hid_src)] = sha(hid_src)

        # Compile TouchProbe.cpp + TouchState.cpp (C++)
        t_inc = ('-I', str(geni_dir), '-I', str(t_nvt), '-I', str(t_board), '-I', str(touch_hw))
        for t_src in (t_board / 'TouchProbe.cpp', t_board / 'TouchState.cpp'):
            t_o = t_out / (t_src.stem + '.o')
            cxx(t_src, t_o, extra=t_inc)
            objs.append(t_o)

        # Compile GeniSpi.c + NvtProtocol.c + Buttons.c + TouchFirmware.c (C)
        t_c_recipe = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
        require(t_c_recipe.is_file(), f'missing C compile recipe: {t_c_recipe}')
        tcr = json.loads(t_c_recipe.read_text().strip().rstrip(','))
        t_blob = touch_fw.read_bytes()
        tfw_c = t_out / 'TouchFirmware.c'
        tfw_c.write_text(
            f'// {touch_fw.name}, sha256 {sha(touch_fw)}\n#include <stdint.h>\n'
            f'const uint8_t native_touch_firmware[] __attribute__((aligned(16))) = {{{",".join(map(str, t_blob))}}};\n'
            f'const uint32_t native_touch_firmware_size = {len(t_blob)};\n'
        )
        for c_src in (geni_dir / 'GeniSpi.c', t_nvt / 'NvtProtocol.c', t_board / 'Buttons.c', tfw_c):
            c_o = t_out / (c_src.stem + '.o')
            ccmd = []
            cargs = tcr['arguments']
            ci = 0
            while ci < len(cargs):
                cv = cargs[ci]
                if cv == tcr['file']:
                    ccmd.append(str(c_src))
                elif cv in ('-o', '-MF', '-MT', '-MJ'):
                    if cv == '-o':
                        ccmd += ['-o', str(c_o)]
                    ci += 1
                elif cv == '-Xclang' and ci + 1 < len(cargs) and cargs[ci + 1].startswith('-W'):
                    ci += 1
                elif not cv.startswith('-W'):
                    ccmd.append(cv)
                ci += 1
            run(ccmd + list(t_inc), cwd=tcr['directory'])
            objs.append(c_o)
        print(f'PASS: 26C5035r elish NT36523 touch ({len(t_blob):,} B) + PM8150 Buttons + ElishMacHidInput (334 slots, 0xd0, PAC diversity verified) staged')

    # 8) elish QCA6390 Wi-Fi (PCIe0 + MHI) + Bluetooth (QUP0 SE6 GENI UART + QcaBluetooth) + embedded stock radio firmware
    radio_dir = kit_dir / 'elish-hw/radio'
    radio_fw_dir = Path(os.environ['ELISH_RADIO_FIRMWARE_DIR']) if os.environ.get('ELISH_RADIO_FIRMWARE_DIR') else None
    qbt_dir = Path(os.environ['ELISH_QCA_BLUETOOTH_DIR']) if os.environ.get('ELISH_QCA_BLUETOOTH_DIR') else None
    if radio_dir.is_dir() and qbt_dir and (qbt_dir / 'src/qbt_core.c').is_file() and (radio_dir / 'ElishRadioRpmh.cpp').is_file():
        r_out = WORK / 'elish-radio'
        if r_out.exists():
            shutil.rmtree(r_out)
        r_out.mkdir(parents=True)
        run(['python3', qbt_dir / 'tools/prepare-linux.py'], text=True)
        qbt_linux = (qbt_dir / 'src/qbt_linux.c').read_text()
        require(qbt_linux.count('QCA_WCN7850') == 2, 'qbt_linux.c no longer names WCN7850 exactly twice: review QCA6390 copy')
        qbt6390 = r_out / 'qbt_linux_qca6390.c'
        qbt6390.write_text('/* Generated by build-elish-display.py: SoC type QCA6390. */\n' +
                           qbt_linux.replace('QCA_WCN7850', 'QCA_QCA6390'))
        qbt_inc = []
        for nm in ('include', 'src', 'shim', 'out/linux'):
            qbt_inc += ['-I', str(qbt_dir / nm)]
        r_inc = ('-I', str(radio_dir), '-I', str(kit_dir / 'elish-hw/touch'), *qbt_inc,
                 '-Wno-unused-function', '-Wno-sign-compare', '-Wno-missing-field-initializers',
                 '-Wno-unused-but-set-variable')
        for stem in ('T970WifiProbe', 'T970Bluetooth', 'ElishRadioRpmh'):
            r_src = radio_dir / f'{stem}.cpp'
            r_o = r_out / f'{stem}.o'
            cxx(r_src, r_o, extra=r_inc)
            objs.append(r_o)
            src_hashes[src_key(r_src)] = sha(r_src)

        # Generate embedded radio firmware table (empty if ELISH_RADIO_FIRMWARE_DIR is omitted)
        fw_files = sorted(p for p in radio_fw_dir.iterdir() if p.is_file()) if (radio_fw_dir and radio_fw_dir.is_dir()) else []
        gen = [
            '/* Generated by build-elish-display.py from stock QCA6390 radio firmware; do not edit. */',
            '#include "ElishRadioFirmware.h"',
        ]
        for idx, fp in enumerate(fw_files):
            blob = fp.read_bytes()
            gen.append(f'static const unsigned char elish_fw_{idx}[] __attribute__((aligned(16))) = {{{",".join(map(str, blob))}}};')
        gen.append('const struct ElishRadioFirmware elish_radio_firmware[] = {')
        if fw_files:
            for idx, fp in enumerate(fw_files):
                gen.append(f'  {{"{fp.name}", elish_fw_{idx}, sizeof(elish_fw_{idx})}},')
        else:
            gen.append('  {0, 0, 0},')
        gen.append('};')
        gen.append(f'const unsigned elish_radio_firmware_count = {len(fw_files)};')
        rfw_c = r_out / 'RadioFirmware.c'
        rfw_c.write_text('\n'.join(gen) + '\n')

        r_c_recipe = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/kern_exec.o.json'
        require(r_c_recipe.is_file(), f'missing C compile recipe: {r_c_recipe}')
        rcr = json.loads(r_c_recipe.read_text().strip().rstrip(','))

        def cc_radio(c_src: Path, c_obj: Path, extra=()):
            ccmd = []
            cargs = rcr['arguments']
            ci = 0
            while ci < len(cargs):
                cv = cargs[ci]
                if cv == rcr['file']:
                    ccmd.append(str(c_src))
                elif cv in ('-o', '-MF', '-MT', '-MJ'):
                    if cv == '-o':
                        ccmd += ['-o', str(c_obj)]
                    ci += 1
                elif cv == '-Xclang' and ci + 1 < len(cargs) and cargs[ci + 1].startswith('-W'):
                    ci += 1
                elif not cv.startswith('-W'):
                    ccmd.append(cv)
                ci += 1
            run(ccmd + list(qbt_inc) + ['-I', str(c_src.parent), *extra,
                '-Wno-unused-parameter', '-Wno-sign-compare', '-Wno-missing-field-initializers',
                '-Wno-unused-but-set-variable', '-mgeneral-regs-only'], cwd=rcr['directory'])
            objs.append(c_obj)

        cc_radio(rfw_c, r_out / 'RadioFirmware.o', ('-I', str(radio_dir)))
        for c_src in (qbt_dir / 'src/qbt_core.c', qbt_dir / 'src/qbt_geni.c', qbt6390,
                      qbt_dir / 'out/linux/btqca.c', qbt_dir / 'src/qbt_transport.c'):
            cc_radio(c_src, r_out / f'qbt-{c_src.stem}.o')
        print(f'PASS: 26C5035r elish QCA6390 Wi-Fi/BT staged ({len(fw_files)} firmware blobs: {[p.name for p in fw_files]})')

    # 9) elish SM8250 EPSS CPU DVFS governor (ElishCpuFreq.cpp, thermal-protected, opt-in via cpufreq=4 cpufreq-cap=2000)
    cpufreq_src = kit_dir / 'elish-hw/ElishCpuFreq.cpp'
    if cpufreq_src.is_file():
        cpufreq_o = WORK / 'ElishCpuFreq.o'
        cxx(cpufreq_src, cpufreq_o, extra=('-Dsheng_cpufreq_probe=elish_cpufreq_start', '-Wno-unused-function'))
        objs.append(cpufreq_o)
        src_hashes[src_key(cpufreq_src)] = sha(cpufreq_src)
        print('PASS: 26C5035r elish ElishCpuFreq (EPSS DVFS + TSENS thermal guard) staged')

    # Archive into build/native-legacy-display/libNativeLegacyDisplay.late.a
    archive = OUT / 'libNativeLegacyDisplay.late.a'
    archive.unlink(missing_ok=True)
    run(['xcrun', 'ar', 'rcs', archive, *objs])
    report = {
        'mode': 'elish-m2-macos27.3-cpu-gop',
        'kernelcache': str(kc_path),
        'slide': hex(slide),
        'archive_sha256': sha(archive),
        'objects': [o.name for o in objs],
        'source_sha256': src_hashes,
    }
    (OUT / 'build-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f'PASS: {archive} ({archive.stat().st_size:,} B, {len(objs)} objects, SHA-256 {report["archive_sha256"]})')


if __name__ == '__main__':
    main()
