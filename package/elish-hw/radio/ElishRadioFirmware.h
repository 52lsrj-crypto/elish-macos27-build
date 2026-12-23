// SPDX-License-Identifier: BSD-2-Clause-Patent
// The radio firmware this experiment boots from, generated at build time from the tablet's own stock package so no
// proprietary blob enters the repository. sheng_fw_open serves these to the WLAN and Bluetooth engines by basename.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct ElishRadioFirmware {
    const char *name;
    const uint8_t *data;
    uint64_t size;
};

extern const struct ElishRadioFirmware elish_radio_firmware[];
extern const unsigned elish_radio_firmware_count;

#ifdef __cplusplus
}
#endif
