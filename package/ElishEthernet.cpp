// SPDX-License-Identifier: BSD-2-Clause-Patent
// Minimal real IONetworkingFamily IOEthernetController subclass (en0) for
// Xiaomi Pad 5 Pro Wi-Fi (elish, SM8250-AC) on macOS 27.3 (26C5035r).
//
// Publishes IOBuiltin=true, IOPrimaryInterface=true, and a deterministic
// locally-administered IOMACAddress so IOTimeSyncClockManager / clocksyncd
// derives a TimeSync clock ID and unblocks WindowServer past client calls 2-3.
// No Wi-Fi (QCA6390) dependency is wired here; radio integration comes later.
#include <IOKit/IOLib.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOWorkLoop.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSKext.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <string.h>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-anon-enum-enum-conversion"   // the family's headers mix anonymous enums
#define __PRIVATE_SPI__   // the shipped family uses IONetworkController's reserved slots 2-5
#include <IOKit/network/IOEthernetController.h>
#include <IOKit/network/IOEthernetInterface.h>
#include <IOKit/network/IONetworkMedium.h>
#pragma clang diagnostic pop

// Subclasses are allocated with the exact sizes from the 26C5035r kernelcache collection.
static_assert(sizeof(IOEthernetController) == ELISH_ETHERNET_CONTROLLER_SIZE, "IOEthernetController size mismatch vs 26C5035r");
static_assert(sizeof(IOEthernetInterface) == ELISH_ETHERNET_INTERFACE_SIZE, "IOEthernetInterface size mismatch vs 26C5035r");

extern "C" {
#include <sys/errno.h>
#include <sys/kpi_mbuf.h>
#include <net/kpi_interface.h>
}

extern kmod_info_t g_kernel_kmod_info;
extern "C" void elish_ethernet_static_init(void) __asm__("__GLOBAL__sub_I_ElishEthernet.cpp");

class ElishEthernetInterface : public IOEthernetInterface {
    OSDeclareDefaultStructors(ElishEthernetInterface)
public:
    IOReturn attachToDataLinkLayer(IOOptionBits options, void *parameter) override {
        const IOReturn result = IOEthernetInterface::attachToDataLinkLayer(options, parameter);
        if (result == kIOReturnSuccess) {
            char name[16];
            snprintf(name, sizeof name, "%s%u", getNamePrefix(), getUnitNumber());
            setProperty("IOInterfaceName", name);
        }
        return result;
    }
};

OSDefineMetaClassAndStructors(ElishEthernetInterface, IOEthernetInterface)

class ElishEthernetController : public IOEthernetController {
    OSDeclareDefaultStructors(ElishEthernetController)
private:
    IOWorkLoop *fWorkLoop;
    IONetworkInterface *fIface;
    const IONetworkMedium *fMedium;
public:
    IONetworkInterface *createInterface() override;
    bool createWorkLoop() override;
    IOWorkLoop *getWorkLoop() const override;
    bool start(IOService *provider) override;
    void free() override;
    UInt32 outputPacket(__mbuf *m, void *param) override;
    const OSString *newVendorString() const override;
    const OSString *newModelString() const override;
    IOReturn enable(IONetworkInterface *netif) override;
    IOReturn disable(IONetworkInterface *netif) override;
    IOReturn getHardwareAddress(IOEthernetAddress *addrP) override;
    IOReturn setMulticastMode(bool active) override;
    IOReturn setPromiscuousMode(bool active) override;
};

OSDefineMetaClassAndStructors(ElishEthernetController, IOEthernetController)

namespace {
// Locally administered deterministic MAC ("ELISH" = 45:4c:49:53:48)
const uint8_t kElishMac[6] = { 0x02, 0x45, 0x4c, 0x49, 0x53, 0x48 };
} // namespace

bool ElishEthernetController::createWorkLoop() {
    if (!fWorkLoop) fWorkLoop = IOWorkLoop::workLoop();
    return fWorkLoop != nullptr;
}

IONetworkInterface *ElishEthernetController::createInterface() {
    ElishEthernetInterface *made = OSTypeAlloc(ElishEthernetInterface);
    if (made && !made->init(this)) OSSafeReleaseNULL(made);
    return made;
}

IOWorkLoop *ElishEthernetController::getWorkLoop() const {
    return fWorkLoop;
}

bool ElishEthernetController::start(IOService *provider) {
    if (!IOEthernetController::start(provider)) {
        IOLog("ElishEthernet: IOEthernetController::start failed\n");
        return false;
    }
    setProperty("IOBuiltin", kOSBooleanTrue);
    setProperty("IOPrimaryInterface", kOSBooleanTrue);
    if (OSData *macData = OSData::withBytes(kElishMac, sizeof kElishMac)) {
        setProperty("IOMACAddress", macData);
        macData->release();
    }
    if (OSDictionary *media = OSDictionary::withCapacity(1)) {
        IONetworkMedium *autoMed = IONetworkMedium::medium(
            IOMediumType(kIOMediumEthernetAuto), 1000ULL * 1000 * 1000);
        if (autoMed && IONetworkMedium::addMedium(media, autoMed) && publishMediumDictionary(media)) {
            fMedium = IONetworkMedium::getMediumWithType(getMediumDictionary(), autoMed->getType());
        }
        OSSafeReleaseNULL(autoMed);
        media->release();
    }
    if (!fMedium) {
        IOLog("ElishEthernet: warning - no EthernetAuto medium\n");
    }
    if (!attachInterface(&fIface, false) || !fIface) {
        IOLog("ElishEthernet: attachInterface failed\n");
        return false;
    }
    fIface->setProperty("IOBuiltin", kOSBooleanTrue);
    fIface->setProperty("IOPrimaryInterface", kOSBooleanTrue);
    fIface->registerService();
    registerService();
    IOLog("ElishEthernet: attached IOEthernetInterface %p (MAC %02x:%02x:%02x:%02x:%02x:%02x, IOBuiltin=true)\n",
          fIface, kElishMac[0], kElishMac[1], kElishMac[2], kElishMac[3], kElishMac[4], kElishMac[5]);
    return true;
}

void ElishEthernetController::free() {
    OSSafeReleaseNULL(fIface);
    OSSafeReleaseNULL(fWorkLoop);
    IOEthernetController::free();
}

UInt32 ElishEthernetController::outputPacket(__mbuf *m, void *param) {
    (void)param;
    if (m) freePacket(m, 0);
    return 0; // kIOReturnOutputSuccess
}

const OSString *ElishEthernetController::newVendorString() const {
    return OSString::withCString("Xiaomi");
}

const OSString *ElishEthernetController::newModelString() const {
    return OSString::withCString("Xiaomi Pad 5 Pro (elish) Virtual Ethernet");
}

IOReturn ElishEthernetController::enable(IONetworkInterface *netif) {
    (void)netif;
    // Report valid + active link so IOTimeSyncFamily/configd finish clock initialization
    // before QCA6390 Wi-Fi is brought up.
    setLinkStatus(kIONetworkLinkValid | kIONetworkLinkActive, fMedium, 1000000000ULL, nullptr);
    return kIOReturnSuccess;
}

IOReturn ElishEthernetController::disable(IONetworkInterface *netif) {
    (void)netif;
    setLinkStatus(kIONetworkLinkValid, nullptr, 0, nullptr);
    return kIOReturnSuccess;
}

IOReturn ElishEthernetController::getHardwareAddress(IOEthernetAddress *addrP) {
    if (!addrP) return kIOReturnBadArgument;
    memcpy(addrP->bytes, kElishMac, sizeof kElishMac);
    return kIOReturnSuccess;
}

IOReturn ElishEthernetController::setMulticastMode(bool active) {
    (void)active;
    return kIOReturnSuccess;
}

IOReturn ElishEthernetController::setPromiscuousMode(bool active) {
    (void)active;
    return kIOReturnSuccess;
}

extern "C" void elish_ethernet_probe(void) {
    static bool started = false;
    if (started) return;
    started = true;
    const kern_return_t kext = OSKextLoadKextWithIdentifier("com.apple.iokit.IONetworkingFamily");
    if (kext) {
        IOLog("ElishEthernet: IONetworkingFamily load failed: 0x%x\n", (unsigned)kext);
        return;
    }
    const OSSymbol *sym = OSSymbol::withCString("IOEthernetController");
    const OSMetaClass *parent = sym ? OSMetaClass::getMetaClassWithName(sym) : nullptr;
    OSSafeReleaseNULL(sym);
    if (!parent || parent->getClassSize() != ELISH_ETHERNET_CONTROLLER_SIZE) {
        IOLog("ElishEthernet: IOEthernetController missing or size mismatch (%u != %u)\n",
              parent ? (unsigned)parent->getClassSize() : 0u, (unsigned)ELISH_ETHERNET_CONTROLLER_SIZE);
        return;
    }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        IOLog("ElishEthernet: preModLoad failed\n");
        return;
    }
    elish_ethernet_static_init();
    const IOReturn loaded = OSMetaClass::postModLoad(handle);
    if (loaded) {
        IOLog("ElishEthernet: postModLoad failed: 0x%x\n", (unsigned)loaded);
        return;
    }
    ElishEthernetController *ctrl = new ElishEthernetController;
    if (!ctrl) {
        IOLog("ElishEthernet: alloc failed\n");
        return;
    }
    if (!ctrl->init(nullptr)) {
        IOLog("ElishEthernet: init failed\n");
        ctrl->release();
        return;
    }
    IOService *platform = IOService::getPlatform();
    if (!platform || !ctrl->attach(platform)) {
        IOLog("ElishEthernet: attach failed\n");
        ctrl->release();
        return;
    }
    if (!ctrl->start(platform)) {
        IOLog("ElishEthernet: start failed\n");
        ctrl->detach(platform);
        ctrl->release();
        return;
    }
    IOLog("ElishEthernet: en0 controller started cleanly\n");
}
