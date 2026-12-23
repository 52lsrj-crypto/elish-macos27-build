// SPDX-License-Identifier: BSD-2-Clause-Patent
// macOS 27.3 (26C5035r) IOHIDFamily::IOHIDDevice bridge for Xiaomi Pad 5 Pro (elish)
// Novatek NT36523 touchscreen (TouchState.cpp) + PM8150 SPMI buttons (Buttons.c).
//
// Modeled directly on the macOS 27.3-verified PipaMacHidInput layout:
//   Report ID 1: Standard Boot Keyboard (8 B)
//   Report ID 2: Consumer Control (1 B: bit 0 Menu, bit 1 Power, bit 2 Vol+, bit 3 Vol-)
//   Report ID 3: Absolute Mouse / Pointer (5 B: buttons 1..3, Abs X 0..32767, Abs Y 0..32767)
//
// Accessibility / on-screen keyboard:
//   - Pressing Volume Up + Volume Down together sends Option-Command-F5 (Accessibility Shortcuts),
//     from which macOS's built-in Accessibility Keyboard can be enabled with touch.
//   - Optional boot-arg `elish-a11y=1` (or frame count >= 120) sends Option-Command-F5 once
//     automatically after the display begins presenting frames.
//   - Optional boot-arg `elish-touch-rot=0..3` rotates touch coordinates (default 0 = native portrait).
#include "OriginalHidDeviceMacABI.h"
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <libkern/OSKextLib.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <stdint.h>
#include <string.h>

extern "C" {
extern kmod_info_t g_kernel_kmod_info;
extern void elish_mac_hid_static_init(void) __asm__("__GLOBAL__sub_I_ElishMacHidInput.cpp");
extern volatile uint32_t native_touch_seq, native_touch_count, native_touch_hid_reports;
extern volatile int native_touch_xs[12], native_touch_ys[12], native_touch_ids[12];
extern volatile uint32_t native_legacy_transfer_calls;
void native_touch_set_sink(void (*sink)(void *), void *context);
void native_buttons_set_sink(void (*callback)(void *, uint32_t), void *context);
void elish_hid_buttons_observed(unsigned mask, int result);
int printf(const char *, ...);
}

namespace {

constexpr uint32_t kTouchRawMaxX = 30480u;
constexpr uint32_t kTouchRawMaxY = 20320u;
constexpr uint16_t kHidMaxCoord = 32767u;
constexpr uint32_t kChordWindowMs = 150u;
constexpr uint32_t kBtnVolUp = 1u << 2;
constexpr uint32_t kBtnVolDown = 1u << 3;
constexpr uint32_t kBtnVolBoth = kBtnVolUp | kBtnVolDown;

// Proven macOS 27.3 (26C5035r) combined HID report descriptor (from PipaMacHidInput.cpp):
//   Report 1: Standard Boot Keyboard (8 bytes)
//   Report 2: Consumer Control (1 byte: Menu/Home, Power, Volume Up, Volume Down)
//   Report 3: Absolute Mouse / Pointer (5 bytes: Buttons 1..3 + pad, Abs X 0..32767, Abs Y 0..32767)
static const uint8_t kMacHidReportDescriptor[] = {
    // Report 1: Keyboard
    0x05, 0x01,       // Usage Page (Generic Desktop)
    0x09, 0x06,       // Usage (Keyboard)
    0xA1, 0x01,       // Collection (Application)
    0x85, 0x01,       //   Report ID (1)
    0x05, 0x07,       //   Usage Page (Keyboard/Keypad)
    0x19, 0xE0,       //   Usage Minimum (Left Control)
    0x29, 0xE7,       //   Usage Maximum (Right GUI)
    0x15, 0x00,       //   Logical Minimum (0)
    0x25, 0x01,       //   Logical Maximum (1)
    0x75, 0x01,       //   Report Size (1)
    0x95, 0x08,       //   Report Count (8)
    0x81, 0x02,       //   Input (Data, Var, Abs)
    0x75, 0x08,       //   Report Size (8)
    0x95, 0x01,       //   Report Count (1)
    0x81, 0x03,       //   Input (Const, Var, Abs)
    0x19, 0x00,       //   Usage Minimum (0)
    0x29, 0x65,       //   Usage Maximum (101)
    0x15, 0x00,       //   Logical Minimum (0)
    0x25, 0x65,       //   Logical Maximum (101)
    0x75, 0x08,       //   Report Size (8)
    0x95, 0x06,       //   Report Count (6)
    0x81, 0x00,       //   Input (Data, Array)
    0xC0,             // End Collection

    // Report 2: Consumer Control (hardware buttons)
    0x05, 0x0C,       // Usage Page (Consumer)
    0x09, 0x01,       // Usage (Consumer Control)
    0xA1, 0x01,       // Collection (Application)
    0x85, 0x02,       //   Report ID (2)
    0x09, 0x40,       //   Usage (Menu)              - bit 0
    0x09, 0x30,       //   Usage (Power)             - bit 1
    0x09, 0xE9,       //   Usage (Volume Increment)  - bit 2
    0x09, 0xEA,       //   Usage (Volume Decrement)  - bit 3
    0x15, 0x00,       //   Logical Minimum (0)
    0x25, 0x01,       //   Logical Maximum (1)
    0x75, 0x01,       //   Report Size (1)
    0x95, 0x04,       //   Report Count (4)
    0x81, 0x02,       //   Input (Data, Var, Abs)
    0x75, 0x04,       //   Report Size (4)
    0x95, 0x01,       //   Report Count (1)
    0x81, 0x03,       //   Input (Const, Var, Abs)
    0xC0,             // End Collection

    // Report 3: Absolute Mouse / Pointer
    0x05, 0x01,       // Usage Page (Generic Desktop)
    0x09, 0x02,       // Usage (Mouse)
    0xA1, 0x01,       // Collection (Application)
    0x09, 0x01,       //   Usage (Pointer)
    0xA1, 0x00,       //   Collection (Physical)
    0x85, 0x03,       //     Report ID (3)
    0x05, 0x09,       //     Usage Page (Button)
    0x19, 0x01,       //     Usage Minimum (Button 1)
    0x29, 0x03,       //     Usage Maximum (Button 3)
    0x15, 0x00,       //     Logical Minimum (0)
    0x25, 0x01,       //     Logical Maximum (1)
    0x75, 0x01,       //     Report Size (1)
    0x95, 0x03,       //     Report Count (3)
    0x81, 0x02,       //     Input (Data, Var, Abs)
    0x75, 0x05,       //     Report Size (5)
    0x95, 0x01,       //     Report Count (1)
    0x81, 0x03,       //     Input (Const, Var, Abs)
    0x05, 0x01,       //     Usage Page (Generic Desktop)
    0x09, 0x30,       //     Usage (X)
    0x09, 0x31,       //     Usage (Y)
    0x15, 0x00,       //     Logical Minimum (0)
    0x26, 0xFF, 0x7F, //     Logical Maximum (32767)
    0x35, 0x00,       //     Physical Minimum (0)
    0x46, 0xFF, 0x7F, //     Physical Maximum (32767)
    0x75, 0x10,       //     Report Size (16)
    0x95, 0x02,       //     Report Count (2)
    0x81, 0x02,       //     Input (Data, Var, Abs)
    0xC0,             //   End Collection (Physical)
    0xC0,             // End Collection (Application)
};

static inline uint16_t scaleCoord(int value, uint32_t maxVal) {
    if (value <= 0) return 0u;
    uint32_t u = static_cast<uint32_t>(value);
    if (u >= maxVal) return kHidMaxCoord;
    return static_cast<uint16_t>((static_cast<uint64_t>(u) * kHidMaxCoord) / maxVal);
}

static inline void mapCoords(uint32_t rot, int rawX, int rawY, uint16_t &outX, uint16_t &outY) {
    uint16_t sx = scaleCoord(rawX, kTouchRawMaxX);
    uint16_t sy = scaleCoord(rawY, kTouchRawMaxY);
    switch (rot & 3u) {
    case 1u:  // 90 deg CW
        outX = static_cast<uint16_t>(kHidMaxCoord - sy);
        outY = sx;
        break;
    case 2u:  // 180 deg
        outX = static_cast<uint16_t>(kHidMaxCoord - sx);
        outY = static_cast<uint16_t>(kHidMaxCoord - sy);
        break;
    case 3u:  // 270 deg CW
        outX = sy;
        outY = static_cast<uint16_t>(kHidMaxCoord - sx);
        break;
    default:  // 0 deg (native portrait 1600x2560)
        outX = sx;
        outY = sy;
        break;
    }
}

static IORegistryEntry *findChildClass(IORegistryEntry *parent, const char *clsName, unsigned depth) {
    if (!parent || !depth) return nullptr;
    OSIterator *it = parent->getChildIterator(gIOServicePlane);
    if (!it) return nullptr;
    IORegistryEntry *found = nullptr;
    while (OSObject *child = it->getNextObject()) {
        IORegistryEntry *entry = OSDynamicCast(IORegistryEntry, child);
        if (!entry) continue;
        if (entry->metaCast(clsName)) {
            found = entry;
            break;
        }
        if ((found = findChildClass(entry, clsName, depth - 1))) break;
    }
    OSSafeReleaseNULL(it);
    return found;
}

}  // namespace

class ElishMacHidInput : public IOHIDDevice {
    OSDeclareDefaultStructors(ElishMacHidInput)

    IOWorkLoop *fInputLoop = nullptr;
    IOTimerEventSource *fMatchTimer = nullptr;
    IOTimerEventSource *fVolHoldTimer = nullptr;
    IOTimerEventSource *fVolChordTimer = nullptr;
    IOTimerEventSource *fA11yTimer = nullptr;

    unsigned fMatchTries = 0;
    bool fEventDriverLogged = false;

    uint32_t fLastSeq = 0;
    uint32_t fTouchDispatches = 0;
    uint16_t fLastX = 0;
    uint16_t fLastY = 0;
    bool fWasDown = false;

    bool fVolChordDown = false;
    bool fVolChordPressed = false;
    bool fVolHeld = false;
    uint32_t fHeldMask = 0;

    unsigned fA11yTargetFrame = 120;
    bool fA11yPressed = false;
    bool fA11yDone = false;

    static void matchTick(OSObject *owner, IOTimerEventSource *timer);
    static void volHoldTick(OSObject *owner, IOTimerEventSource *timer);
    static void volChordTick(OSObject *owner, IOTimerEventSource *timer);
    static void a11yTick(OSObject *owner, IOTimerEventSource *timer);
    static IOReturn touchAction(OSObject *owner, void *, void *, void *, void *);
    static IOReturn buttonsAction(OSObject *owner, void *mask, void *, void *, void *);
    static void touchNotify(void *context);
    static void buttonsNotify(void *context, uint32_t mask);

    IOReturn sendKeyboardReport(uint8_t modifiers, uint8_t key);
    IOReturn sendPointerReport(uint8_t buttons, uint16_t x, uint16_t y);
    IOReturn sendButtonsReport(uint32_t bits);
    void sendA11yChord();
    void touchSend();

public:
    uint32_t fRotation = 0;

    IOWorkLoop *getWorkLoop() const override { return fInputLoop; }
    bool start(IOService *provider) override;
    void stop(IOService *provider) override;
    void free() override;

    OSString *newTransportString() const override;
    OSString *newManufacturerString() const override;
    OSString *newProductString() const override;
    OSNumber *newVendorIDNumber() const override;
    OSNumber *newProductIDNumber() const override;
    IOReturn newReportDescriptor(IOMemoryDescriptor **descriptor) const override;
};

OSDefineMetaClassAndStructors(ElishMacHidInput, IOHIDDevice)

OSString *ElishMacHidInput::newTransportString() const {
    return OSString::withCString("SPI");
}

OSString *ElishMacHidInput::newManufacturerString() const {
    return OSString::withCString("Novatek");
}

OSString *ElishMacHidInput::newProductString() const {
    return OSString::withCString("Xiaomi Pad 5 Pro Touch & Keys");
}

OSNumber *ElishMacHidInput::newVendorIDNumber() const {
    return OSNumber::withNumber(0x0603ULL, 32u);
}

OSNumber *ElishMacHidInput::newProductIDNumber() const {
    return OSNumber::withNumber(0x5961ULL, 32u);
}

IOReturn ElishMacHidInput::newReportDescriptor(IOMemoryDescriptor **descriptor) const {
    if (!descriptor) return kIOReturnBadArgument;
    *descriptor = IOBufferMemoryDescriptor::withBytes(
        kMacHidReportDescriptor, sizeof(kMacHidReportDescriptor), kIODirectionNone);
    return *descriptor ? kIOReturnSuccess : kIOReturnNoMemory;
}

IOReturn ElishMacHidInput::sendKeyboardReport(uint8_t modifiers, uint8_t key) {
    uint8_t report[9] = { 1u, modifiers, 0u, key, 0u, 0u, 0u, 0u, 0u };
    IOBufferMemoryDescriptor *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
    IOReturn result = buffer ? handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
    OSSafeReleaseNULL(buffer);
    return result;
}

IOReturn ElishMacHidInput::sendPointerReport(uint8_t buttons, uint16_t x, uint16_t y) {
    uint8_t report[6] = {
        3u,
        buttons,
        static_cast<uint8_t>(x & 0xFFu),
        static_cast<uint8_t>((x >> 8) & 0xFFu),
        static_cast<uint8_t>(y & 0xFFu),
        static_cast<uint8_t>((y >> 8) & 0xFFu),
    };
    IOBufferMemoryDescriptor *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
    IOReturn result = buffer ? handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
    OSSafeReleaseNULL(buffer);
    return result;
}

IOReturn ElishMacHidInput::sendButtonsReport(uint32_t bits) {
    uint8_t report[2] = { 2u, static_cast<uint8_t>(bits & 0x0Eu) };
    IOBufferMemoryDescriptor *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
    IOReturn result = buffer ? handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
    OSSafeReleaseNULL(buffer);
    elish_hid_buttons_observed(bits & 0x0Eu, static_cast<int>(result));
    return result;
}

void ElishMacHidInput::sendA11yChord() {
    if (!fVolChordTimer) return;
    fVolChordPressed = false;
    fVolChordTimer->setTimeoutMS(150);
}

void ElishMacHidInput::volChordTick(OSObject *owner, IOTimerEventSource *timer) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self) return;
    if (!self->fVolChordPressed) {
        const IOReturn down = self->sendKeyboardReport(0x0Cu, 0x3Eu);
        self->fVolChordPressed = true;
        timer->setTimeoutMS(100);
        printf("ELISH HID: Option-Command-F5 down (0x%x) frame=%u\n",
               static_cast<unsigned>(down), native_legacy_transfer_calls);
    } else {
        const IOReturn up = self->sendKeyboardReport(0u, 0u);
        self->fVolChordPressed = false;
        printf("ELISH HID: Option-Command-F5 up (0x%x) frame=%u\n",
               static_cast<unsigned>(up), native_legacy_transfer_calls);
    }
}

void ElishMacHidInput::touchSend() {
    uint32_t before = native_touch_seq;
    if ((before & 1u) || before == fLastSeq) return;
    __asm__ volatile("dmb ish" ::: "memory");
    unsigned count = native_touch_count;
    int rawX = count ? native_touch_xs[0] : 0;
    int rawY = count ? native_touch_ys[0] : 0;
    __asm__ volatile("dmb ish" ::: "memory");
    if (native_touch_seq != before) return;
    fLastSeq = before;

    IOReturn result = kIOReturnSuccess;
    bool sent = false;
    uint16_t outX = fLastX, outY = fLastY;
    uint8_t outBtn = 0;

    if (count > 0) {
        mapCoords(fRotation, rawX, rawY, outX, outY);
        if (!fWasDown) {
            // Move pointer to landed position before asserting button 1 so macOS clicks there.
            result = sendPointerReport(0u, outX, outY);
            if (result == kIOReturnSuccess) {
                result = sendPointerReport(1u, outX, outY);
            }
            fWasDown = true;
        } else {
            result = sendPointerReport(1u, outX, outY);
        }
        outBtn = 1u;
        fLastX = outX;
        fLastY = outY;
        sent = true;
    } else if (fWasDown) {
        result = sendPointerReport(0u, fLastX, fLastY);
        fWasDown = false;
        sent = true;
    }

    if (sent) {
        uint32_t n = ++fTouchDispatches;
        if (result == kIOReturnSuccess) {
            native_touch_hid_reports = native_touch_hid_reports + 1;
        }
        if (n == 1 || (n % 1000) == 0 || result != kIOReturnSuccess) {
            printf("ELISH HID: touch#%u btn=%u x=%u y=%u rc=0x%x\n",
                   n, outBtn, outX, outY, static_cast<unsigned>(result));
        }
    }
}

IOReturn ElishMacHidInput::touchAction(OSObject *owner, void *, void *, void *, void *) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self) return kIOReturnSuccess;
    self->touchSend();
    return kIOReturnSuccess;
}

void ElishMacHidInput::volHoldTick(OSObject *owner, IOTimerEventSource *) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self || !self->fVolHeld) return;
    self->fVolHeld = false;
    self->sendButtonsReport(self->fHeldMask);
}

void ElishMacHidInput::a11yTick(OSObject *owner, IOTimerEventSource *timer) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self || self->fA11yDone) return;
    if (!self->fA11yPressed && native_legacy_transfer_calls < self->fA11yTargetFrame) {
        timer->setTimeoutMS(1000);
        return;
    }
    const bool pressed = !self->fA11yPressed;
    const IOReturn rc = pressed ? self->sendKeyboardReport(0x0Cu, 0x3Eu) : self->sendKeyboardReport(0u, 0u);
    printf("ELISH HID: auto a11y shortcut %s rc=0x%x frame=%u\n",
           pressed ? "down" : "up", static_cast<unsigned>(rc), native_legacy_transfer_calls);
    self->fA11yPressed = pressed;
    if (pressed) {
        timer->setTimeoutMS(120);
    } else {
        self->fA11yDone = true;
    }
}

IOReturn ElishMacHidInput::buttonsAction(OSObject *owner, void *mask, void *, void *, void *) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self) return kIOReturnSuccess;
    const uint32_t bits = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(mask)) & 0x0Eu;

    // Volume Up + Volume Down chord -> Option-Command-F5 (Accessibility Shortcuts / On-Screen Keyboard).
    if ((bits & kBtnVolBoth) == kBtnVolBoth && !self->fVolChordDown) {
        self->fVolChordDown = true;
        if (self->fVolHeld) {
            self->fVolHeld = false;
            if (self->fVolHoldTimer) self->fVolHoldTimer->cancelTimeout();
        } else {
            self->sendButtonsReport(0u);
        }
    }
    if (self->fVolChordDown) {
        if (bits) return kIOReturnSuccess;
        self->fVolChordDown = false;
        self->fHeldMask = 0;
        self->sendA11yChord();
        return kIOReturnSuccess;
    }
    if (self->fVolHeld) {
        self->fVolHeld = false;
        if (self->fVolHoldTimer) self->fVolHoldTimer->cancelTimeout();
        self->sendButtonsReport(self->fHeldMask);
    } else if (self->fVolHoldTimer && (bits & kBtnVolBoth) && !(self->fHeldMask & kBtnVolBoth)) {
        self->fVolHeld = true;
        self->fHeldMask = bits;
        self->fVolHoldTimer->setTimeoutMS(kChordWindowMs);
        return kIOReturnSuccess;
    }
    self->fHeldMask = bits;
    self->sendButtonsReport(bits);
    return kIOReturnSuccess;
}

void ElishMacHidInput::touchNotify(void *context) {
    auto *self = static_cast<ElishMacHidInput *>(context);
    if (self && self->fInputLoop) {
        self->fInputLoop->runAction(&ElishMacHidInput::touchAction, self);
    }
}

void ElishMacHidInput::buttonsNotify(void *context, uint32_t mask) {
    auto *self = static_cast<ElishMacHidInput *>(context);
    if (self && self->fInputLoop) {
        self->fInputLoop->runAction(&ElishMacHidInput::buttonsAction, self,
                                    reinterpret_cast<void *>(static_cast<uintptr_t>(mask)));
    }
}

void ElishMacHidInput::matchTick(OSObject *owner, IOTimerEventSource *timer) {
    auto *self = OSDynamicCast(ElishMacHidInput, owner);
    if (!self || self->fEventDriverLogged) return;
    if (IORegistryEntry *drv = findChildClass(self, "IOHIDEventService", 4)) {
        OSObject *pageObj = drv->copyProperty("PrimaryUsagePage");
        OSObject *usageObj = drv->copyProperty("PrimaryUsage");
        const auto *page = OSDynamicCast(OSNumber, pageObj);
        const auto *usage = OSDynamicCast(OSNumber, usageObj);
        printf("ELISH HID: matched %s after %u ms (page=0x%x usage=0x%x)\n",
               drv->getMetaClass()->getClassName(),
               self->fMatchTries * 500u,
               page ? page->unsigned32BitValue() : 0u,
               usage ? usage->unsigned32BitValue() : 0u);
        OSSafeReleaseNULL(pageObj);
        OSSafeReleaseNULL(usageObj);
        self->fEventDriverLogged = true;
        return;
    }
    if (++self->fMatchTries < 60) {
        timer->setTimeoutMS(500);
    } else {
        printf("ELISH HID: no IOHIDEventService matched after 30000 ms\n");
    }
}

bool ElishMacHidInput::start(IOService *provider) {
    fInputLoop = IOWorkLoop::workLoop();
    if (!fInputLoop) return false;
    unsigned rot = 0;
    if (PE_parse_boot_argn("elish-touch-rot", &rot, sizeof(rot))) {
        fRotation = rot & 3u;
    }
    if (!setProperty("HIDDefaultBehavior", kOSBooleanTrue)) return false;
    setProperty("Built-In", kOSBooleanTrue);
    setProperty("DisplayIntegrated", kOSBooleanTrue);
    if (!IOHIDDevice::start(provider)) return false;
    registerService();

    fMatchTimer = IOTimerEventSource::timerEventSource(this, &ElishMacHidInput::matchTick);
    if (fMatchTimer && fInputLoop->addEventSource(fMatchTimer) == kIOReturnSuccess) {
        fMatchTimer->setTimeoutMS(200);
    } else {
        OSSafeReleaseNULL(fMatchTimer);
    }

    fVolHoldTimer = IOTimerEventSource::timerEventSource(this, &ElishMacHidInput::volHoldTick);
    if (fVolHoldTimer && fInputLoop->addEventSource(fVolHoldTimer) != kIOReturnSuccess) {
        OSSafeReleaseNULL(fVolHoldTimer);
    }

    fVolChordTimer = IOTimerEventSource::timerEventSource(this, &ElishMacHidInput::volChordTick);
    if (fVolChordTimer && fInputLoop->addEventSource(fVolChordTimer) != kIOReturnSuccess) {
        OSSafeReleaseNULL(fVolChordTimer);
    }

    unsigned a11y = 0;
    if (PE_parse_boot_argn("elish-a11y", &a11y, sizeof(a11y))
        && (a11y == 1 || (a11y >= 120 && a11y <= 3000))) {
        if (a11y != 1) fA11yTargetFrame = a11y;
        fA11yTimer = IOTimerEventSource::timerEventSource(this, &ElishMacHidInput::a11yTick);
        if (fA11yTimer && fInputLoop->addEventSource(fA11yTimer) == kIOReturnSuccess) {
            fA11yTimer->setTimeoutMS(1000);
            printf("ELISH HID: auto a11y shortcut armed (target frame %u)\n", fA11yTargetFrame);
        } else {
            OSSafeReleaseNULL(fA11yTimer);
        }
    }

    native_touch_set_sink(&ElishMacHidInput::touchNotify, this);
    native_buttons_set_sink(&ElishMacHidInput::buttonsNotify, this);
    printf("ELISH HID: started (rot=%u, HIDDefaultBehavior=true, vol-chord=Opt+Cmd+F5)\n", fRotation);
    return true;
}

void ElishMacHidInput::stop(IOService *provider) {
    native_touch_set_sink(nullptr, nullptr);
    native_buttons_set_sink(nullptr, nullptr);
    if (fMatchTimer) {
        fMatchTimer->cancelTimeout();
        if (fInputLoop) fInputLoop->removeEventSource(fMatchTimer);
        OSSafeReleaseNULL(fMatchTimer);
    }
    if (fVolHoldTimer) {
        fVolHoldTimer->cancelTimeout();
        if (fInputLoop) fInputLoop->removeEventSource(fVolHoldTimer);
        OSSafeReleaseNULL(fVolHoldTimer);
    }
    if (fVolChordTimer) {
        fVolChordTimer->cancelTimeout();
        if (fInputLoop) fInputLoop->removeEventSource(fVolChordTimer);
        OSSafeReleaseNULL(fVolChordTimer);
    }
    if (fA11yTimer) {
        fA11yTimer->cancelTimeout();
        if (fInputLoop) fInputLoop->removeEventSource(fA11yTimer);
        OSSafeReleaseNULL(fA11yTimer);
    }
    IOHIDDevice::stop(provider);
}

void ElishMacHidInput::free() {
    OSSafeReleaseNULL(fInputLoop);
    IOHIDDevice::free();
}

static bool gHidStarted = false;
static ElishMacHidInput *gHidDevice = nullptr;

extern "C" void elish_touch_hid_probe(void) {
    if (gHidStarted) return;
    gHidStarted = true;

    const OSReturn loaded = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
    printf("ELISH HID: IOHIDFamily=%d\n", static_cast<int>(loaded));
    if (loaded != kOSReturnSuccess && loaded != kOSKextReturnStartStopError) return;

    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        printf("ELISH HID: preModLoad failed\n");
        return;
    }
    elish_mac_hid_static_init();
    const OSReturn meta = OSMetaClass::postModLoad(handle);
    if (meta != kOSReturnSuccess) {
        printf("ELISH HID: postModLoad failed=%d\n", static_cast<int>(meta));
        return;
    }

    OSDictionary *match = IOService::serviceMatching("IOHIDResource");
    IOService *res = match ? IOService::waitForMatchingService(match, 5000000000ULL) : nullptr;
    const bool fromHidRes = (res != nullptr);
    if (!res) {
        res = IOService::getResourceService();
        if (res) res->retain();
    }
    OSSafeReleaseNULL(match);
    if (!res) {
        printf("ELISH HID: no IOHIDResource/IOResources\n");
        return;
    }
    printf("ELISH HID: provider=%s (IOHIDResource=%u)\n",
           res->getMetaClass()->getClassName(), fromHidRes ? 1u : 0u);

    ElishMacHidInput *dev = new ElishMacHidInput;
    if (!dev || !dev->init() || !dev->attach(res)) {
        printf("ELISH HID: init/attach failed\n");
        if (dev) dev->release();
        res->release();
        return;
    }
    if (!dev->start(res)) {
        printf("ELISH HID: start failed\n");
        dev->detach(res);
        dev->release();
        res->release();
        return;
    }
    gHidDevice = dev;
    res->release();
}

extern "C" void elish_hid_buttons_observed(unsigned mask, int result) {
    printf("ELISH KEYS: HID mask=%x status=0x%x\n", mask, static_cast<unsigned>(result));
}

extern "C" int native_hid_input_probe(void) {
    elish_touch_hid_probe();
    return gHidDevice ? 1 : 0;
}
