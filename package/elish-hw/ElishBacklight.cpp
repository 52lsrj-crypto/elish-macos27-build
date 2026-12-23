// SPDX-License-Identifier: BSD-2-Clause-Patent
// CoreBrightness service pattern from UniXNU-sheng; KTZ8866 LED gating follows Linux.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOMessage.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <IOKit/pwr_mgt/RootDomain.h>
#include <kern/clock.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSSymbol.h>
#include <pexpert/pexpert.h>
#include "GeniI2c.h"

extern "C" size_t qcom_usb_debug_enqueue(const void *, size_t) __attribute__((weak_import));
#ifdef ELISH_NATIVE_TOUCH
extern "C" volatile uint32_t *elish_spmi_observer(unsigned);
extern "C" int elish_spmi_observe_byte(volatile uint32_t *, uint8_t, uint8_t *);
#endif

namespace {
constexpr uint32_t kClockVote = 0x52008, kWrap1Votes = (1u << 20) | (1u << 21) | (1u << 25);
constexpr uint32_t kSeClock = 0x1839c, kSeRcg = 0x183a0;
constexpr uint32_t kNorthTlmm = 0x0f900000, kSouthTlmm = 0x0f500000, kWestTlmm = 0x0f100000;
constexpr uint32_t kRcgFields = 0x371f, kXoUndivided = 1;
constexpr uint32_t kGeniStatus = 0x40, kGeniClockSelect = 0x7c;
constexpr uint8_t kBrtLsb = 0x04, kBrtMsb = 0x05, kLedEnable = 0x08, kLedBit = 1u << 6;
constexpr uint32_t kMaxLevel = 2047, kNoRequest = UINT32_MAX;
uint64_t backlightEntryId;

// CoreBrightness sends FadePeriod in 16.16 seconds.
constexpr uint32_t fadeMilliseconds(uint32_t period) {
    const uint64_t milliseconds = (uint64_t(period) * 1000) >> 16;
    return milliseconds > 5000 ? 5000 : uint32_t(milliseconds);
}

constexpr uint32_t fadeLevel(uint32_t from, uint32_t to, uint32_t elapsed, uint32_t duration) {
    if (elapsed >= duration) return to;
    const uint32_t level = (from * (duration - elapsed) + to * elapsed) / duration;
    return level == 0 && to == 0 && from != 0 ? 1 : level;
}

static_assert(fadeMilliseconds(0x8000) == 500 && fadeMilliseconds(UINT32_MAX) == 5000);
static_assert(fadeLevel(100, 0, 50, 100) == 50 && fadeLevel(1, 0, 99, 100) == 1 &&
              fadeLevel(1, 0, 100, 100) == 0 && fadeLevel(0, 80, 20, 40) == 40 &&
              fadeLevel(0, 100, 0, 0) == 100);

IOMemoryMap *map(uint64_t base, uint64_t size) {
    IODeviceMemory *memory = IODeviceMemory::withRange(base, size);
    IOMemoryMap *mapping = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(memory);
    return mapping;
}

uint32_t readRegister(void *base, uint32_t reg) {
    return static_cast<volatile uint32_t *>(base)[reg / 4];
}

void writeRegister(void *base, uint32_t reg, uint32_t value) {
    static_cast<volatile uint32_t *>(base)[reg / 4] = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

constexpr uint8_t ledMode(uint8_t old, bool lit) {
    return lit ? old | kLedBit : old & ~kLedBit;
}

static_assert(ledMode(0xff, false) == 0xbf && ledMode(0x15, true) == 0x55);

void log(const char *stage, uint32_t value, uint32_t detail) {
    char message[96];
    const int length = snprintf(message, sizeof(message), "ELISH BACKLIGHT: %s value=%u detail=%#x\n", stage, value, detail);
    if (qcom_usb_debug_enqueue && length > 0 && (size_t)length < sizeof(message)) {
        qcom_usb_debug_enqueue(message, (size_t)length);
    }
}

bool routeI2cPins(uint32_t tile, unsigned first) {
    // The elish DTS uses mux 1, 2 mA and no internal pull on these I²C pin pairs.
    IOMemoryMap *mapping = map(tile + first * 0x1000, 0x2000);
    if (!mapping) return false;
    void *pins = reinterpret_cast<void *>(mapping->getVirtualAddress());
    for (uint32_t offset = 0; offset < 0x2000; offset += 0x1000) {
        const uint32_t cfg = readRegister(pins, offset);
        const uint32_t i2c = (cfg & ~0x3ffu) | (1u << 2);
        if (cfg != i2c) writeRegister(pins, offset, i2c);
    }
    mapping->release();
    return true;
}

bool configureTiming(void *clocks, void *registers, uint32_t rcg) {
    const uint32_t revision = readRegister(registers, GENI_FW_REVISION);
    const uint32_t status = readRegister(registers, kGeniStatus);
    if (((revision >> 8) & 0xff) != GENI_PROTO_I2C || (status & 0x1001) ||
        (readRegister(registers, GENI_IF_DISABLE) & 1u)) {
        log("engine-busy-or-unavailable", revision, status);
        return false;
    }
    if ((readRegister(registers, GENI_CLK_CFG) & 1u) && readRegister(registers, GENI_SCL_COUNTERS)) return true;

    // UEFI left I2C firmware on this engine but no SCL counters. Use the 19.2 MHz
    // XO rate from gcc-sm8250.c and the Linux GENI standard-mode timing table.
    unsigned level = 0;
    if (readRegister(clocks, rcg + 0x14) & 1u) {
        while (level < 8 && (readRegister(clocks, rcg + 0x1c + 4 * level) & kRcgFields) != kXoUndivided) ++level;
        if (level == 8) {
            log("no-xo-level", level, readRegister(clocks, rcg + 4));
            return false;
        }
    } else {
        const uint32_t cfg = readRegister(clocks, rcg + 4);
        writeRegister(clocks, rcg + 4, (cfg & ~kRcgFields) | kXoUndivided);
        writeRegister(clocks, rcg, readRegister(clocks, rcg) | 1u);
        unsigned wait = 0;
        while ((readRegister(clocks, rcg) & 1u) && wait < 200) {
            IODelay(1);
            ++wait;
        }
        if (wait == 200) {
            log("xo-update-timeout", wait, cfg);
            return false;
        }
    }
    writeRegister(registers, 0x28, readRegister(registers, 0x28) | 0x7fu); // engine clock gating
    writeRegister(registers, 0xe30, readRegister(registers, 0xe30) | 0xfu); // DMA clock gating
    writeRegister(registers, 0x24, 0x7fu); // default output control
    writeRegister(registers, 0x20, 1u); // force outputs to default
    writeRegister(registers, 0xe18, 0); // no GSI events in FIFO mode
    writeRegister(registers, kGeniClockSelect, level);
    writeRegister(registers, GENI_CLK_CFG, (7u << 4) | 1u);
    writeRegister(registers, GENI_SCL_COUNTERS, (10u << 20) | (12u << 10) | 26u);
    log("timing-100khz", level, readRegister(registers, GENI_SCL_COUNTERS));
    return true;
}

int waitTransfer(GeniI2c &bus) {
    for (unsigned elapsed = 0; elapsed <= 75; ++elapsed) {
        int result = geni_i2c_poll(&bus);
        if (result == GeniPending && elapsed != 0 && elapsed % 25 == 0) result = geni_i2c_timeout(&bus);
        if (result != GeniPending) return result;
        IOSleep(1);
    }
    return GeniFailed;
}

struct GeniEndpoint {
    IOMemoryMap *engine = nullptr;
    GeniI2c bus = {};
    unsigned se = 0;
};

bool startGeniEndpoint(GeniEndpoint &endpoint, void *clocks, unsigned se, uint32_t base, uint32_t rcg, uint32_t votes,
                       uint32_t wrapperAhb, uint32_t wrapperCore, uint32_t tile, unsigned pin, uint8_t address,
                       uint32_t voteRegister = kClockVote) {
    writeRegister(clocks, voteRegister, readRegister(clocks, voteRegister) | votes);
    const uint32_t branches[] = {rcg - 4, wrapperAhb, wrapperAhb + 4, wrapperCore, wrapperCore + 8};
    for (uint32_t branch : branches) {
        for (unsigned wait = 0; ; ++wait) {
            const uint32_t state = readRegister(clocks, branch);
            if (!(state & (1u << 31)) || (state & 2u)) break;
            if (wait == 200) {
                log("i2c-clock-off", se, branch);
                return false;
            }
            IODelay(1);
        }
    }
    endpoint.se = se;
    endpoint.engine = map(base, 0x4000);
    if (!endpoint.engine) { log("i2c-map-failed", se, base); return false; }
    auto *registers = reinterpret_cast<void *>(endpoint.engine->getVirtualAddress());
    const GeniIo io = {readRegister, writeRegister, registers};
    uint32_t config = 0;
    if (!configureTiming(clocks, registers, rcg) || !routeI2cPins(tile, pin) ||
        geni_i2c_prepare(&endpoint.bus, &io, address, &config)) {
        log("i2c-unavailable", se, readRegister(registers, GENI_FW_REVISION));
        return false;
    }
    writeRegister(registers, GENI_SE_IRQ_EN, readRegister(registers, GENI_SE_IRQ_EN) & ~GENI_SE_M_IRQ_EN);
    return true;
}

void probeDirectChargers() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("elish-direct-charge-probe", &enabled, sizeof(enabled)) || enabled != 1) return;

    log("direct-charge-probe", 15, 0);
    // Xiaomi gcc-kona: SE15 uses Wrap2 S1 (vendor DT clock ID 0x7a).
    constexpr uint32_t voteRegister = 0x52010, votes = (1u << 5) | 0xfu;
    IOMemoryMap *gcc = map(0x100000, voteRegister + sizeof(uint32_t));
    if (!gcc) { log("direct-charge-map-failed", 15, voteRegister); return; }
    auto *clocks = reinterpret_cast<void *>(gcc->getVirtualAddress());
    GeniEndpoint endpoint;
    if (startGeniEndpoint(endpoint, clocks, 15, 0x884000, 0x1e140, votes, 0x1e004, 0x23270,
                          kSouthTlmm, 44, 0x65, voteRegister)) {
        log("direct-charge-bus-ready", 15, 0x884000);
        // Xiaomi bq2597x_charger.c reads part info, charge control and live VBUS status.
        constexpr uint8_t registers[] = {0x13, 0x0c, 0x0d};
        for (uint8_t address = 0x65; address <= 0x66; ++address) {
            endpoint.bus.address = address;
            for (uint8_t reg : registers) {
                const unsigned key = unsigned(address) << 8 | reg;
                if (geni_i2c_start_read(&endpoint.bus, reg) || waitTransfer(endpoint.bus) != GeniDone) {
                    log("direct-charge-read-failed", key, endpoint.bus.error_status);
                    break;
                }
                log("direct-charge-register", key, endpoint.bus.rx & 0xff);
            }
        }
    }
    OSSafeReleaseNULL(endpoint.engine);
    gcc->release();
}

// Xiaomi bq27z561_fg.c: Voltage (mV), Current (signed mA), Remaining/Full Capacity (mAh), SOC (%).
enum GaugeWord { Voltage, Current, Remaining, Full, StateOfCharge, GaugeWordCount };
constexpr uint8_t kGaugeCommands[GaugeWordCount] = {0x08, 0x0c, 0x10, 0x12, 0x2c};

bool readGauge(GeniEndpoint &gauge, uint16_t (&words)[GaugeWordCount]) {
    for (unsigned i = 0; i < GaugeWordCount; ++i) {
        const uint8_t *reg = &kGaugeCommands[i];
        if (geni_i2c_start_read_bytes(&gauge.bus, reg, 1, 2) || waitTransfer(gauge.bus) != GeniDone) {
            log("gauge-read-failed", gauge.se, *reg << 24 | (gauge.bus.error_status & 0xffffff));
            return false;
        }
        words[i] = gauge.bus.rx & 0xffff;
    }
    return words[Voltage] > 0 && words[Voltage] < 5000 && words[Full] > 0 && words[Full] != UINT16_MAX &&
           words[Remaining] <= words[Full] && words[StateOfCharge] <= 100;
}

bool readAmpRegister(GeniI2c &bus, uint32_t reg, uint32_t &value) {
    const uint32_t address = __builtin_bswap32(reg);
    if (geni_i2c_start_read_bytes(&bus, reinterpret_cast<const uint8_t *>(&address), sizeof(address), 4) ||
        waitTransfer(bus) != GeniDone) return false;
    value = __builtin_bswap32(bus.rx);
    return true;
}

bool readAmpId(GeniI2c &bus, uint32_t &id) {
    return readAmpRegister(bus, 0, id) && (id == 0x35a40 || id == 0x35b40);
}

void probeAmpOtp(GeniI2c &bus, unsigned device) {
    constexpr uint32_t status3 = 0x10018, status4 = 0x1001c, revid = 0x4, otpid = 0x10;
    constexpr uint32_t bootDone = 1u << 1, bootError = 1u << 31;
    uint32_t status = 0;
    for (unsigned attempt = 0; attempt < 100; ++attempt) {
        if (readAmpRegister(bus, status4, status) && (status & bootDone)) break;
        IOSleep(1);
    }
    if (!(status & bootDone)) {
        log("amp-otp-timeout", device, status);
        return;
    }
    uint32_t revision = 0, otp = 0;
    if (!readAmpRegister(bus, status3, status) || !readAmpRegister(bus, revid, revision) ||
        !readAmpRegister(bus, otpid, otp)) {
        log("amp-otp-read-failed", device, bus.error_status);
        return;
    }
    log(status & bootError ? "amp-otp-error" : "amp-otp-ready", device, (revision & 0xffff) << 16 | (otp & 0xffff));
}

bool probeAmpAfterReset(GeniI2c &bus, unsigned gpio, uint32_t tile, unsigned device, uint32_t &id) {
    IOMemoryMap *mapping = map(tile + 0x1000 * gpio, 0x1000);
    if (!mapping) return false;
    void *pin = reinterpret_cast<void *>(mapping->getVirtualAddress());
    const uint32_t config = readRegister(pin, 0), data = readRegister(pin, 4);
    log("amp-reset-state", gpio, (config & 0xffff) << 16 | (data & 0xffff));
    bool found = false;
    // Only release an asserted reset on a pin already in GPIO mode, and restore it after reading.
    if (!(config & 0x3c) && !(data & 1u)) {
        writeRegister(pin, 4, data | 2u);
        writeRegister(pin, 0, config | (1u << 9));
        IOSleep(3);
        found = readAmpId(bus, id);
        if (found) probeAmpOtp(bus, device);
        writeRegister(pin, 0, config);
        writeRegister(pin, 4, data);
    }
    mapping->release();
    return found;
}

void probeSpeakerAmps() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("elish-amp-probe", &enabled, sizeof(enabled)) || enabled < 1 || enabled > 2) return;
    IOMemoryMap *gcc = map(0x100000, kClockVote + sizeof(uint32_t));
    if (!gcc) return;
    void *clocks = reinterpret_cast<void *>(gcc->getVirtualAddress());
    // Xiaomi elish DTBO: four CS35L41 per bus, with address-ordered reset pins.
    struct AmpReset { unsigned gpio; uint32_t tile; };
    constexpr struct { unsigned se, base, rcg, pin; AmpReset resets[4]; } buses[] = {
        {1, 0x984000, 0x17140, 4, {{6, kNorthTlmm}, {62, kSouthTlmm}, {69, kSouthTlmm}, {49, kSouthTlmm}}},
        {3, 0x98c000, 0x173a0, 119, {{50, kSouthTlmm}, {78, kNorthTlmm}, {30, kNorthTlmm}, {144, kWestTlmm}}},
    };
    for (const auto &bus : buses) {
        GeniEndpoint endpoint;
        const unsigned votes = (0xfu << 6) | (1u << (10 + bus.se));
        if (startGeniEndpoint(endpoint, clocks, bus.se, bus.base, bus.rcg, votes, 0x17004, 0x23000,
                              kNorthTlmm, bus.pin, 0x40)) {
            for (uint8_t address = 0x40; address <= 0x43; ++address) {
                endpoint.bus.address = address;
                const unsigned device = (bus.se << 8) | address;
                const AmpReset &reset = bus.resets[address - 0x40];
                uint32_t id = 0;
                if (readAmpId(endpoint.bus, id)) {
                    log("amp-id", device, id);
                    if (enabled == 2) probeAmpOtp(endpoint.bus, device);
                } else if (enabled == 2 && probeAmpAfterReset(endpoint.bus, reset.gpio, reset.tile, device, id)) {
                    log("amp-id-after-reset", device, id);
                } else if (id) {
                    log("amp-unexpected-id", device, id);
                } else {
                    log("amp-id-read-failed", device, endpoint.bus.error_status);
                }
            }
        }
        OSSafeReleaseNULL(endpoint.engine);
    }
    gcc->release();
}

constexpr unsigned packPercent(unsigned mainSoc, unsigned mainFull, unsigned subSoc, unsigned subFull) {
    const unsigned full = mainFull + subFull;
    return (mainSoc * mainFull + subSoc * subFull + full / 2) / full;
}

static_assert(packPercent(61, 3370, 53, 3205) == 57);

#ifdef ELISH_NATIVE_TOUCH
// PM8150B SMB5: USBIN INT_RT_STS, DCDC POWER_PATH_STATUS, and CHGR STATUS_1.
constexpr unsigned kUsbPpid = 0x213, kDcdcPpid = 0x211, kChargerPpid = 0x210;
constexpr uint8_t kUsbPlugged = 1u << 4, kUseUsb = 1u << 4, kUseDc = 1u << 3, kValidInput = 1u;

constexpr bool smb5Charging(uint8_t status) {
    const unsigned phase = status & 7u;
    return phase >= 1 && phase <= 4; // trickle, pre-charge, full-on, or taper
}

static_assert(smb5Charging(0x81) && smb5Charging(4) && !smb5Charging(5) && !smb5Charging(7));

constexpr unsigned chargerFlags(uint8_t usb, uint8_t path, uint8_t status) {
    const bool usbPresent = usb & kUsbPlugged;
    const bool dcSelected = path & kUseDc;
    const bool connected = usbPresent || dcSelected;
    const bool online = (path & kValidInput) && ((usbPresent && (path & kUseUsb)) || dcSelected);
    return unsigned(connected) | (unsigned(online) << 1) | (unsigned(online && smb5Charging(status)) << 2);
}

static_assert(chargerFlags(0x10, 0x95, 3) == 7 && chargerFlags(0, 0x95, 3) == 0 &&
              chargerFlags(0x10, 0x95, 5) == 3 && chargerFlags(0x10, 0, 3) == 1 &&
              chargerFlags(0, 0x09, 3) == 7);

constexpr uint32_t chargerSample(uint32_t previous, uint8_t usb, uint8_t path, uint8_t status,
                                 bool pathValid, bool statusValid) {
    // Preserve prior phase/path through transient errors only while the cable state is unchanged.
    if (previous == UINT32_MAX || (((previous >> 16) ^ usb) & kUsbPlugged)) previous = 0;
    return uint32_t(usb) << 16 | uint32_t(pathValid ? path : uint8_t(previous >> 8)) << 8 |
           (statusValid ? status : uint8_t(previous));
}

static_assert(chargerSample(0x109503, 0, 0, 0, false, false) == 0 &&
              chargerSample(0x109503, 0x10, 0, 0, false, false) == 0x109503 &&
              chargerSample(0x109503, 0, 0x95, 3, true, true) == 0x9503 &&
              chargerSample(UINT32_MAX, 0x10, 0, 0, false, false) == 0x100000);
#endif
}

class ElishBattery : public IOPMPowerSource {
    OSDeclareDefaultStructors(ElishBattery)
    GeniEndpoint mainGauge, subGauge;
    IOWorkLoop *loop = nullptr;
    IOTimerEventSource *timer = nullptr;
    bool attachedTimer = false;
    bool published = false;

#ifdef ELISH_NATIVE_TOUCH
    volatile uint32_t *usbObserver = nullptr;
    volatile uint32_t *dcdcObserver = nullptr;
    volatile uint32_t *chargerObserver = nullptr;
    uint32_t previousCharger = UINT32_MAX;
    unsigned gaugeTicks = 0;
    unsigned chargerReadErrors = 0;
    bool directChargeProbed = false;

    bool sampleCharger() {
        uint8_t usb = 0, path = 0, status = 0;
        const unsigned usbError = usbObserver ? elish_spmi_observe_byte(usbObserver, 0x10, &usb) : 3;
        const unsigned pathError = dcdcObserver ? elish_spmi_observe_byte(dcdcObserver, 0x0b, &path) : 3;
        const unsigned statusError = chargerObserver ? elish_spmi_observe_byte(chargerObserver, 0x06, &status) : 3;
        const unsigned errors = (usbError << 16) | (pathError << 8) | statusError;
        if (errors != chargerReadErrors) {
            log(errors ? "smb5-read-failed" : "smb5-read-recovered", 0, errors);
            chargerReadErrors = errors;
        }
        if (usbError) return false;
        // shortcut: only SMB5 charging phases are reported until the direct chargers are integrated.
        const uint32_t raw = chargerSample(previousCharger, usb, path, status, !pathError, !statusError);
        if (raw == previousCharger) return false;
        previousCharger = raw;
        const unsigned flags = chargerFlags(usb, uint8_t(raw >> 8), uint8_t(raw));
        const bool connected = (flags & 1u) != 0;
        setExternalConnected(connected);
        if (const OSSymbol *key = OSSymbol::withCString("AppleRawExternalConnected")) {
            setPSProperty(key, connected ? kOSBooleanTrue : kOSBooleanFalse);
            key->release();
        }
        // The input can supply power before SMB5 marks its selected path online.
        setExternalChargeCapable(connected);
        setIsCharging((flags & 4u) != 0);
        log("smb5", flags, raw);
        return true;
    }
#endif

    static void sample(OSObject *owner, IOTimerEventSource *sender) {
        auto *self = static_cast<ElishBattery *>(owner);
#ifdef ELISH_NATIVE_TOUCH
        const bool chargerChanged = self->sampleCharger();
        sender->setTimeoutMS(1000);
        if (self->gaugeTicks) {
            --self->gaugeTicks;
            if (chargerChanged && self->published) self->updateStatus();
            return;
        }
        self->gaugeTicks = 29;
        if (self->published && !self->directChargeProbed) {
            self->directChargeProbed = true;
            probeDirectChargers();
        }
#else
        sender->setTimeoutMS(30000);
#endif
        uint16_t main[GaugeWordCount], sub[GaugeWordCount];
        if (readGauge(self->mainGauge, main) && readGauge(self->subGauge, sub)) {
            const unsigned percent = packPercent(main[StateOfCharge], main[Full], sub[StateOfCharge], sub[Full]);
            const unsigned voltage = main[Voltage] > sub[Voltage] ? main[Voltage] : sub[Voltage];
            self->setBatteryInstalled(true);
            self->setVoltage(voltage);
            self->setAmperage(int16_t(main[Current]) + int16_t(sub[Current]));
            self->setCurrentCapacity(percent);
            self->setMaxCapacity(100);
            self->setTimeRemaining(-1);
            self->setAtWarnLevel(percent <= 15);
            self->setAtCriticalLevel(percent <= 5);
            self->setProperty("AppleRawCurrentCapacity", main[Remaining] + sub[Remaining], 32);
            self->setProperty("AppleRawMaxCapacity", main[Full] + sub[Full], 32);
            self->updateStatus();
            if (!self->published) {
                self->registerService();
                self->published = true;
                log("battery-published", percent, voltage);
            }
        }
#ifdef ELISH_NATIVE_TOUCH
        else if (chargerChanged && self->published) self->updateStatus();
#endif
    }

public:
    bool start(IOService *provider) override {
        IOMemoryMap *gcc = map(0x100000, kClockVote + sizeof(uint32_t));
        if (!gcc) return false;
        auto *clocks = reinterpret_cast<void *>(gcc->getVirtualAddress());
        const bool mainReady = startGeniEndpoint(mainGauge, clocks, 13, 0xa94000, 0x18600, (0xfu << 18) | (1u << 27),
                                                 0x18004, 0x23138, kSouthTlmm, 36, 0x55);
        const bool subReady = startGeniEndpoint(subGauge, clocks, 0, 0x980000, 0x17010, 0x1fu << 6,
                                                0x17004, 0x23000, kNorthTlmm, 28, 0x55);
        gcc->release();
        if (!mainReady || !subReady || !IOPMPowerSource::start(provider)) return false;
#ifdef ELISH_NATIVE_TOUCH
        usbObserver = elish_spmi_observer(kUsbPpid);
        dcdcObserver = elish_spmi_observer(kDcdcPpid);
        chargerObserver = elish_spmi_observer(kChargerPpid);
#endif
        setName("ElishBattery");
        setProperty("Built-In", true);
        loop = IOWorkLoop::workLoop();
        timer = IOTimerEventSource::timerEventSource(this, &ElishBattery::sample);
        if (!loop || !timer || loop->addEventSource(timer) != kIOReturnSuccess) return false;
        attachedTimer = true;
        timer->setTimeoutMS(1);
        return true;
    }

    void free() override {
        if (attachedTimer) loop->removeEventSource(timer);
        OSSafeReleaseNULL(timer);
        OSSafeReleaseNULL(loop);
        OSSafeReleaseNULL(mainGauge.engine);
        OSSafeReleaseNULL(subGauge.engine);
        IOPMPowerSource::free();
    }

    void stop(IOService *provider) override {
        if (attachedTimer) {
            loop->removeEventSource(timer);
            timer->cancelTimeout();
            attachedTimer = false;
        }
        IOPMPowerSource::stop(provider);
    }
};

OSDefineMetaClassAndStructors(ElishBattery, IOPMPowerSource)

void startBattery(IOService *platform) {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("elish-battery-probe", &enabled, sizeof(enabled)) || enabled != 1) return;
    ElishBattery *battery = OSTypeAlloc(ElishBattery);
    if (!battery) return;
    if (battery->init() && battery->attach(platform) && !battery->start(platform)) battery->detach(platform);
    battery->release();
}

class ElishBacklight : public IOService {
    OSDeclareDefaultStructors(ElishBacklight)
    IOMemoryMap *engine = nullptr;
    IOWorkLoop *loop = nullptr;
    IOTimerEventSource *worker = nullptr;
    IONotifier *sleepNotifier = nullptr;
    GeniI2c bus = {};
    uint32_t pendingRequest = kNoRequest;
    uint32_t currentLevel = 0, fadeFrom = 0, fadeTo = 0, fadeDuration = 0;
    uint64_t fadeStart = 0;
    bool attachedWorker = false;
    bool published = false;
    bool lit = false;
    bool systemAsleep = false, sleepApplied = false;
    const OSMetaClass *appleClass = nullptr;

    // Only the work loop performs transfers. Cancel and abort are also bounded by the core.
    bool transfer(uint8_t reg, uint8_t &value, bool writing) {
        if (writing ? geni_i2c_start_write(&bus, reg, value) : geni_i2c_start_read(&bus, reg)) return false;
        if (waitTransfer(bus) != GeniDone) {
            log(writing ? "write-failed" : "read-failed", reg, bus.error_status);
            return false;
        }
        if (!writing) value = bus.data;
        return true;
    }

    bool read(uint8_t reg, uint8_t &value) { return transfer(reg, value, false); }
    bool write(uint8_t reg, uint8_t value) { return transfer(reg, value, true); }

    bool publish(uint32_t level) {
        OSDictionary *brightness = OSDictionary::withCapacity(3);
        OSDictionary *parameters = OSDictionary::withCapacity(1);
        OSNumber *min = OSNumber::withNumber(0ULL, 32);
        OSNumber *max = OSNumber::withNumber((uint64_t)kMaxLevel, 32);
        OSNumber *value = OSNumber::withNumber((uint64_t)level, 32);
        const bool ok = brightness && parameters && min && max && value &&
            brightness->setObject("min", min) && brightness->setObject("max", max) &&
            brightness->setObject("value", value) && parameters->setObject("brightness", brightness) &&
            setProperty("IODisplayParameters", parameters);
        OSSafeReleaseNULL(brightness);
        OSSafeReleaseNULL(parameters);
        OSSafeReleaseNULL(min);
        OSSafeReleaseNULL(max);
        OSSafeReleaseNULL(value);
        return ok;
    }

    void startService() {
        uint8_t low, high, enable;
        if (!read(kBrtLsb, low) || !read(kBrtMsb, high) || !read(kLedEnable, enable)) return;
        const uint32_t level = (uint32_t)high << 3 | (low & 7);
        const OSSymbol *name = OSSymbol::withCString("AppleARMBacklight");
        appleClass = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
        OSSafeReleaseNULL(name);
        if (!appleClass || !publish(level) || !setProperty("backlight-control", true)) {
            log("service-unavailable", level, enable);
            return;
        }
        lit = (enable & kLedBit) != 0;
        currentLevel = lit ? level : 0;
        fadeTo = currentLevel;
        if (IOService::getPMRootDomain()) {
            sleepNotifier = registerSleepWakeInterest(&sleepWake, this);
        }
        log("system-pm", sleepNotifier != nullptr, 0);
        __atomic_store_n(&published, true, __ATOMIC_RELEASE);
        __atomic_store_n(&backlightEntryId, getRegistryEntryID(), __ATOMIC_RELEASE);
        registerService();
        log("ready", level, enable);
    }

    bool apply(uint32_t level) {
        // Keep panel bias, sink settings and boot-time calibration. On wake program the
        // requested level before reenabling the LEDs, so the previous level cannot flash.
        const bool turnOn = level != 0;
        if (level == currentLevel && turnOn == lit) return true;
        if (level && (!write(kBrtLsb, level & 7) || !write(kBrtMsb, level >> 3))) return false;
        if (turnOn != lit) {
            uint8_t enable = 0;
            if (!read(kLedEnable, enable) || !write(kLedEnable, ledMode(enable, turnOn))) return false;
            if (!read(kLedEnable, enable) || ((enable & kLedBit) != 0) != turnOn) {
                log("verify-failed", level, enable);
                return false;
            }
            lit = turnOn;
            log(lit ? "on" : "off", level, enable);
        }
        currentLevel = level;
        return true;
    }

    static IOReturn sleepWake(void *target, void *, UInt32 message, IOService *, void *, vm_size_t) {
        const bool sleeping = message == kIOMessageSystemWillSleep;
        if (!sleeping && message != kIOMessageSystemWillNotSleep && message != kIOMessageSystemHasPoweredOn) {
            return kIOReturnSuccess;
        }
        auto *self = static_cast<ElishBacklight *>(target);
        log("system-pm-event", sleeping, message);
        __atomic_store_n(&self->systemAsleep, sleeping, __ATOMIC_RELEASE);
        self->worker->setTimeoutUS(1);
        return kIOReturnSuccess;
    }

    static void work(OSObject *owner, IOTimerEventSource *timer) {
        auto *self = static_cast<ElishBacklight *>(owner);
        if (!self->published) {
            self->startService();
            return;
        }
        const uint32_t request = __atomic_exchange_n(&self->pendingRequest, kNoRequest, __ATOMIC_ACQUIRE);
        const uint64_t now = mach_absolute_time();
        if (request != kNoRequest) {
            self->fadeFrom = self->currentLevel;
            self->fadeTo = request & kMaxLevel;
            self->fadeDuration = self->fadeFrom == self->fadeTo ? 0 : request >> 11;
            self->fadeStart = now;
        }
        const bool sleeping = __atomic_load_n(&self->systemAsleep, __ATOMIC_ACQUIRE);
        if (sleeping || self->sleepApplied) {
            // A brightness request received during sleep is saved for wake.
            self->fadeDuration = 0;
            if (self->apply(sleeping ? 0 : self->fadeTo)) self->sleepApplied = sleeping;
            else timer->setTimeoutMS(50);
        } else if (request != kNoRequest || self->fadeDuration) {
            uint64_t ns = 0;
            absolutetime_to_nanoseconds(now - self->fadeStart, &ns);
            const uint64_t ms = ns / 1000000;
            const uint32_t elapsed = ms < self->fadeDuration ? uint32_t(ms) : self->fadeDuration;
            const bool finalStep = elapsed == self->fadeDuration;
            const uint32_t level = fadeLevel(self->fadeFrom, self->fadeTo, elapsed, self->fadeDuration);
            if (!self->apply(level) || finalStep) {
                if (self->currentLevel == self->fadeTo) log("applied", self->fadeTo, self->fadeDuration);
                self->fadeDuration = 0;
            } else {
                timer->setTimeoutMS(16);
            }
        }
        if (__atomic_load_n(&self->pendingRequest, __ATOMIC_ACQUIRE) != kNoRequest ||
            sleeping != __atomic_load_n(&self->systemAsleep, __ATOMIC_ACQUIRE)) {
            timer->setTimeoutUS(1);
        }
    }

public:
    bool startBacklight() {
        IOMemoryMap *gcc = map(0x100000, kClockVote + sizeof(uint32_t));
        if (!gcc) return false;
        void *clocks = reinterpret_cast<void *>(gcc->getVirtualAddress());
        writeRegister(clocks, kClockVote, readRegister(clocks, kClockVote) | kWrap1Votes);
        unsigned wait = 0;
        while ((readRegister(clocks, kSeClock) & (1u << 31)) && wait < 200) {
            IODelay(1);
            ++wait;
        }
        if (wait == 200) {
            log("clock-off", wait, kSeClock);
            gcc->release();
            return false;
        }

        engine = map(0xa8c000, 0x4000);
        void *registers = engine ? reinterpret_cast<void *>(engine->getVirtualAddress()) : nullptr;
        const bool timed = registers && configureTiming(clocks, registers, kSeRcg);
        gcc->release();
        if (!timed || !routeI2cPins(kSouthTlmm, 60)) return false;
        const GeniIo io = {readRegister, writeRegister, registers};
        uint32_t config;
        if (geni_i2c_prepare(&bus, &io, 0x11, &config)) {
            log("engine-not-ready", config, readRegister(registers, GENI_SCL_COUNTERS));
            return false;
        }
        writeRegister(registers, GENI_SE_IRQ_EN, readRegister(registers, GENI_SE_IRQ_EN) & ~GENI_SE_M_IRQ_EN);
        loop = IOWorkLoop::workLoop();
        worker = IOTimerEventSource::timerEventSource(this, &ElishBacklight::work);
        if (!loop || !worker || loop->addEventSource(worker) != kIOReturnSuccess) return false;
        attachedWorker = true;
        worker->setTimeoutUS(1);
        return true;
    }

    IOReturn setProperties(OSObject *properties) override {
        OSDictionary *dictionary = OSDynamicCast(OSDictionary, properties);
        if (!dictionary) return kIOReturnBadArgument;
        if (!__atomic_load_n(&published, __ATOMIC_ACQUIRE)) return kIOReturnNotReady;
        OSNumber *brightness = OSDynamicCast(OSNumber, dictionary->getObject("brightness"));
        if (!brightness) return IOService::setProperties(properties);
        const int32_t requested = (int32_t)brightness->unsigned32BitValue();
        const uint32_t level = requested <= 0 ? 0 : (uint32_t)requested > kMaxLevel ? kMaxLevel : (uint32_t)requested;
        OSNumber *fade = OSDynamicCast(OSNumber, dictionary->getObject("FadePeriod"));
        const uint32_t duration = fade ? fadeMilliseconds(fade->unsigned32BitValue()) : 0;
        log("request", level, duration);
        __atomic_store_n(&pendingRequest, (duration << 11) | level, __ATOMIC_RELEASE);
        worker->setTimeoutUS(1);
        return kIOReturnSuccess;
    }

    void free() override {
        if (sleepNotifier) sleepNotifier->remove();
        if (attachedWorker) loop->removeEventSource(worker);
        OSSafeReleaseNULL(worker);
        OSSafeReleaseNULL(loop);
        OSSafeReleaseNULL(engine);
        IOService::free();
    }
};

// Answer the native class query without copying or altering a vtable.
ElishBacklight::MetaClass ElishBacklight::gMetaClass;
const OSMetaClass * const ElishBacklight::metaClass = &ElishBacklight::gMetaClass;
const OSMetaClass * const ElishBacklight::superClass = &IOService::gMetaClass;
ElishBacklight::ElishBacklight(const OSMetaClass *meta) : IOService(meta) {}
ElishBacklight::~ElishBacklight() {}
const OSMetaClass *ElishBacklight::getMetaClass() const {
    return __atomic_load_n(&published, __ATOMIC_ACQUIRE) ? appleClass : &gMetaClass;
}
OSMetaClassConstructorInit(ElishBacklight, IOService, )
OSDefineDefaultStructors(ElishBacklight, IOService)

extern "C" void elish_backlight_properties_trace(unsigned keys, unsigned result, int pid, const char *target,
                                                  bool deniedByMac) {
    if (!qcom_usb_debug_enqueue) return;
    char message[160];
    const int length = snprintf(message, sizeof(message),
        "ELISH BACKLIGHT: set-properties value=%u detail=%#x pid=%d target=%.48s mac-denied=%u\n",
        keys, result, pid, target, unsigned(deniedByMac));
    if (length > 0 && (size_t)length < sizeof(message)) qcom_usb_debug_enqueue(message, size_t(length));
}

extern "C" bool elish_backlight_display_request(IORegistryEntry *entry, OSObject *object)
{
    const uint64_t id = __atomic_load_n(&backlightEntryId, __ATOMIC_ACQUIRE);
    if (!id || entry->getRegistryEntryID() != id) return false;
    auto *properties = OSDynamicCast(OSDictionary, object);
    if (!properties || !OSDynamicCast(OSNumber, properties->getObject("brightness"))) return false;
    OSObject *fade = properties->getObject("FadePeriod");
    return fade ? properties->getCount() == 2 && OSDynamicCast(OSNumber, fade) : properties->getCount() == 1;
}

extern "C" void elish_backlight_start() {
    IOService *platform = IOService::getPlatform();
    if (!platform) return;
    startBattery(platform);
    probeSpeakerAmps();
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("elish-backlight", &enabled, sizeof(enabled)) || enabled != 1) return;
    ElishBacklight *backlight = OSTypeAlloc(ElishBacklight);
    if (!backlight) return;
    if (backlight->init() && backlight->attach(platform)) {
        if (!backlight->startBacklight()) backlight->detach(platform);
    }
    backlight->release();
}
