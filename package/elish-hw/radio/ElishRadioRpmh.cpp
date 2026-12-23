// SPDX-License-Identifier: BSD-2-Clause-Patent
// Adapt the gts7xlwifi RPMh transaction to elish's XNU mappings.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <machine/machine_routines.h>
#include <kern/clock.h>
#include <string.h>

namespace {
struct Window { uintptr_t phys; unsigned size; IOMemoryMap *mapping; };
Window windows[] = {{0x0c3f0000, 0x1000, nullptr}, {0x80860000, 0x20000, nullptr},
                    {0x18220000, 0x4000, nullptr}};
uint32_t busy;

uintptr_t mapped(uintptr_t phys)
{
    for (const auto &w : windows)
        if (phys >= w.phys && phys - w.phys <= w.size - sizeof(uint32_t))
            return w.mapping->getVirtualAddress() + phys - w.phys;
    panic("elish RPMh: unmapped address %lx", (unsigned long)phys);
}

uint32_t MmioRead32(uintptr_t phys)
{
    return *reinterpret_cast<volatile uint32_t *>(mapped(phys));
}

uint16_t MmioRead16(uintptr_t phys)
{
    return static_cast<uint16_t>(MmioRead32(phys & ~uintptr_t{3}) >> ((phys & 2) * 8));
}

void MemoryFence() { __asm__ volatile("dsb sy" ::: "memory"); }

void MmioWrite32(uintptr_t phys, uint32_t value)
{
    MemoryFence();
    *reinterpret_cast<volatile uint32_t *>(mapped(phys)) = value;
    MemoryFence();
}

uint64_t GetPerformanceCounter() { return mach_absolute_time(); }
uint64_t GetTimeInNanoSecond(uint64_t delta)
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(delta, &ns);
    return ns;
}

void MicroSecondDelay(unsigned us) { IODelay(us); }
bool SaveAndDisableInterrupts() { return ml_set_interrupts_enabled(false); }
void SetInterruptState(bool enabled) { ml_set_interrupts_enabled(enabled); }

#define STATIC static
#define CONST const
#define VOID void
#define BIT0 (1U << 0)
#define BIT1 (1U << 1)
#define BIT2 (1U << 2)
#define BIT3 (1U << 3)
#define BIT8 (1U << 8)
#define BIT16 (1U << 16)
#define BIT24 (1U << 24)
#define MAX_UINT32 UINT32_MAX
using UINT8 = uint8_t;
using UINT16 = uint16_t;
using UINT32 = uint32_t;
using UINT64 = uint64_t;
using UINTN = uintptr_t;
using BOOLEAN = bool;
using EFI_STATUS = int;
enum { EFI_SUCCESS, EFI_TIMEOUT, EFI_DEVICE_ERROR, EFI_INVALID_PARAMETER, EFI_UNSUPPORTED,
       EFI_NOT_FOUND, EFI_ACCESS_DENIED, EFI_COMPROMISED_DATA, EFI_NOT_READY, EFI_ALREADY_STARTED };
#define EFI_ERROR(x) ((x) != EFI_SUCCESS)
void debug(unsigned, const char *, ...) {}
#define DEBUG_WARN 0
#define DEBUG(x) debug x
#include "T970Rpmh.inc"
}

extern "C" void elish_radio_rpmh_lock()
{
    uint32_t idle = 0;
    while (!__atomic_compare_exchange_n(&busy, &idle, 1u, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) {
        idle = 0;
        IOSleep(1);
    }
}

extern "C" void elish_radio_rpmh_unlock()
{
    __atomic_store_n(&busy, 0u, __ATOMIC_RELEASE);
}

extern "C" int t970_rpmh_write(const char *name, uint32_t word, uint32_t value)
{
    elish_radio_rpmh_lock();
    int result = T970RpmhWrite(name, word, value);
    elish_radio_rpmh_unlock();
    return result;
}

extern "C" bool elish_radio_rpmh_map()
{
    for (auto &w : windows) {
        IODeviceMemory *memory = IODeviceMemory::withRange(w.phys, w.size);
        if (memory) {
            w.mapping = memory->map(kIOMapAnywhere | kIOMapInhibitCache);
            memory->release();
        }
        if (!w.mapping)
            return false;
    }
    return true;
}

// The reference board reaches these through its firmware/addon components; here they read the stock firmware the build embeds
// (ElishRadioFirmware.h). A name the build did not carry reports "no such file", so a missing blob is a missing feature, not a
// failed boot.
#include "ElishRadioFirmware.h"

extern "C" int sheng_fw_open(const char *path, void **handle, uint64_t *size)
{
    if (!path || !handle || !size) return -1;
    const char *base = path;
    for (const char *at = path; *at; ++at)
        if (*at == '/') base = at + 1;
    // The ath11k shim requests bdwlan.elf for board ID 0xff; Xiaomi CNSS2 selects K81A on elish.
    if (!strcmp(path, "/private/var/ngpu/firmware/qca6390/bdwlan.elf")) base = "bd_k81a.elf";
    for (unsigned i = 0; i < elish_radio_firmware_count; ++i) {
        const char *a = base, *b = elish_radio_firmware[i].name;
        while (*a && *a == *b) ++a, ++b;
        if (*a || *b) continue;
        *handle = reinterpret_cast<void *>(uintptr_t(i + 1));
        *size = elish_radio_firmware[i].size;
        return 0;
    }
    return -2;
}

extern "C" int sheng_fw_read(void *handle, uint64_t offset, void *to, size_t length)
{
    const uintptr_t index = reinterpret_cast<uintptr_t>(handle);
    if (!to || index == 0 || index > elish_radio_firmware_count) return -1;
    const ElishRadioFirmware &file = elish_radio_firmware[index - 1];
    if (offset > file.size || length > file.size - offset) return -1;
    memcpy(to, file.data + offset, length);
    return 0;
}

extern "C" void sheng_fw_close(void *handle) { (void)handle; }
