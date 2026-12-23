// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vendored from UniXNU-umi package/UmiSmmuTakeover.h (SM8250, two streams
// mapped to the reserved bypass context bank; umi boots iPadOS from UFS with it).
// Adapted from UniXNU NativeUfs/SmmuTakeover.h: plan both SM8250 streams
// together. Only the last, unused/disabled context may be used for bypass.
#pragma once
static inline bool umiDmaInOwnedMemory(uint64_t address, uint64_t bytes, uint64_t base, uint64_t size)
{
  return bytes && size && size <= UINT64_MAX-base && address >= base &&
         bytes <= size && address-base <= size-bytes;
}

struct UmiSmmuPlan {
  unsigned bank = 0, pages = 0, count = 0;
  unsigned slot[2] = {~0U, ~0U};
  unsigned fwBank[2] = {~0U, ~0U};
  bool reuse[2] = {};
  bool preserveFirmware = false;
  unsigned error = 0;
};
static constexpr uint16_t kUmiUfsStreams[2] = {0xe0, 0x4e0};

template<class Read>
static UmiSmmuPlan planUmiSmmu(uint64_t dma, uint64_t bytes, Read read)
{
  UmiSmmuPlan p;
  uint32_t id0=read(0x20), id1=read(0x24), id2=read(0x28);
  p.count=id0&255;
  p.pages=1U<<(((id1>>28)&7)+1);
  unsigned banks=id1&255;
  if (!(id0&(1U<<30)) || !(id0&(1U<<27)) || !(id2&(1U<<12)) ||
      !p.count || p.count>128 || (id1>>31) || p.pages>128 ||
      banks<2 || banks>128 || (p.pages+banks)*4096>0xd0000) {
    p.error=1; return p;
  }
  const unsigned bits[]={32,36,40,42,44,48};
  for(unsigned shift=0;shift<=8;shift+=4) {
    unsigned code=(id2>>shift)&15;
    if(code>=6 || !bytes || dma>=(1ULL<<bits[code]) ||
       bytes>(1ULL<<bits[code])-dma) { p.error=2; return p; }
  }
  p.bank=banks-1;
  unsigned freeSlots[128], freeCount=0;
  for(unsigned i=0;i<p.count;++i) {
    uint32_t smr=read(0x800+4*i);
    if(!(smr&0x80000000U)) { freeSlots[freeCount++]=i; continue; }
    uint32_t s2cr=read(0xc00+4*i), mask=(smr>>16)&0x7fff;
    unsigned cb=s2cr&255;
    bool translate=((s2cr>>16)&3)==0;
    bool ownBank=translate && cb==p.bank;
    bool owned=false;
    for(unsigned s=0;s<2;++s) {
      if(((smr^kUmiUfsStreams[s])&0xffff&~mask)!=0) continue;
      if(p.reuse[s] || mask || !translate || cb>=banks) { p.error=3; return p; }
      if(!ownBank) {
        // elish firmware leaves 0xe0 on bank 3 and 0x4e0 on bank 2 with SCTLR=0x009f00e0 (M=0 bypass).
        // Accept an existing exact-match TRANSLATE mapping when its context bank is already in bypass (M=0).
        uint32_t fwSctlr=read((p.pages+cb)*4096);
        if(fwSctlr&1U) { p.error=3; return p; }
      }
      p.reuse[s]=true; p.slot[s]=i; p.fwBank[s]=cb; owned=true;
    }
    if(ownBank && !owned) { p.error=4; return p; }
  }
  if(p.reuse[0] && p.reuse[1] && (p.fwBank[0]!=p.bank || p.fwBank[1]!=p.bank)) {
    p.preserveFirmware=true;
    p.bank=p.fwBank[0];
    return p;
  }
  uint32_t sctlr=read((p.pages+p.bank)*4096);
  if((sctlr&1) ||
      ((p.reuse[0]||p.reuse[1]) &&
       (sctlr || read(0x1000+4*p.bank)!=0x10000 ||
        (read(0x1800+4*p.bank)&~1U)))) { p.error=5; return p; }
  for(unsigned s=0;s<2;++s) if(!p.reuse[s]) {
    if(!freeCount) { p.error=6; return p; }
    p.slot[s]=freeSlots[--freeCount];
  }
  return p;
}

// Queue must be stopped before calling. Every write must be ordered by the
// caller. Refused writes stop immediately; no DMA may start on any failure.
template<class Read,class Write>
static unsigned configureUmiSmmu(const UmiSmmuPlan &p,Read read,Write write)
{
  if(p.error) return p.error;
  if(p.preserveFirmware) {
    // Both SM8250 UFS streams are already mapped by firmware to bypass context banks (M=0).
    // Ensure VA64=1 so >32-bit physical addresses pass cleanly without altering other SCTLR bits.
    for(unsigned s=0;s<2;++s) {
      unsigned cb=(p.pages+p.fwBank[s])*4096;
      if(read(0x800+4*p.slot[s])!=(0x80000000U|kUmiUfsStreams[s]) ||
         ((read(0xc00+4*p.slot[s])&255)!=p.fwBank[s]) ||
         (read(cb)&1U)) return 7;
      if(!(read(0x1800+4*p.fwBank[s])&1U)) {
        write(0x1800+4*p.fwBank[s], read(0x1800+4*p.fwBank[s]) | 1U);
      }
    }
    return 0;
  }
  unsigned cb=(p.pages+p.bank)*4096;
  // Recheck the complete plan before the first write, including other streams.
  // DMA range validation was performed by the planner on the actual allocation.
  for(unsigned s=0;s<2;++s) {
    uint32_t smr=read(0x800+4*p.slot[s]);
    if(p.reuse[s] ? (smr!=(0x80000000U|kUmiUfsStreams[s]) ||
         read(0xc00+4*p.slot[s])!=p.bank) : (smr&0x80000000U)) return 7;
  }
  if(read(cb)&1) return 7;
  if(!p.reuse[0] && !p.reuse[1]) write(cb,0);
  if(read(cb)!=0) return 8;
  if(read(0x1800+4*p.bank)!=1) write(0x1800+4*p.bank,1);
  if(!p.reuse[0] && !p.reuse[1]) write(0x1000+4*p.bank,0x10000);
  if(read(0x1800+4*p.bank)!=1 || read(0x1000+4*p.bank)!=0x10000 ||
     read(cb)!=0) return 9;
  // Configure both routes before making either new stream valid.
  for(unsigned s=0;s<2;++s) if(!p.reuse[s]) {
    write(0xc00+4*p.slot[s],p.bank);
    if(read(0xc00+4*p.slot[s])!=p.bank) return 10;
  }
  for(unsigned s=0;s<2;++s) if(!p.reuse[s]) {
    write(0x800+4*p.slot[s],0x80000000U|kUmiUfsStreams[s]);
    if(read(0x800+4*p.slot[s])!=(0x80000000U|kUmiUfsStreams[s]) ||
       read(0xc00+4*p.slot[s])!=p.bank) return 11;
  }
  return 0;
}
