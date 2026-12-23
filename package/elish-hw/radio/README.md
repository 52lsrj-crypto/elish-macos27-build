# elish QCA6390

The Android recovery log for this tablet shows `17cb:1101` at `0000:01:00.0`,
BAR0 at `0x60300000`, PCIe Gen2 ×1, and QCA6390 hw2.0 requesting
`qca6390/amss20.bin`. The elish DTS uses WLAN_EN on TLMM 20, BT_EN on TLMM 21,
SW_CTRL on TLMM 124, and PCIe0 PERST# on TLMM 79. Bluetooth uses QUP0 SE6
(`0x998000`), GPIOs 16–19, and the wrapper's apps-SMMU stream `0x5a3`,
shared with the touch SPI engine. WLAN and Bluetooth both vote PM8150 S6
at 950 mV; use elish's 1.9 V RFA1 setting and account for BT's PM8150 L16 ASD supply.

The stock `OS1.0.2.0.TKYCNXM` archive contains both sets of radio firmware.
These paths were read directly from the archived images on the host:

| Archive image | Firmware entries |
| --- | --- |
| `NON-HLOS.bin` | `/image/qca6390/amss20.bin`, `m3.bin`, `regdb.bin`, `bd_k81a.elf`, `bd_k81.elf`, `bdwlan.elf` and `bdwlan.eNN` |
| `BTFM.bin` | `/image/htbtfw20.tlv`, `/image/htnv20.bin` (ROM 2.0; also contains the ROM 1.0 pair) |

The Android probe log stops before QMI reports a Wi‑Fi board ID. Retain the
stock board-data candidates until the runtime board ID and Xiaomi's selection
rule are confirmed. Do not substitute Samsung calibration data.

On the tablet, `elish-radio=1 elish-wifi=2 elish-bt=3` produced:

    ELISH WIFI: stage=17 rails=f pins=30003 rc=010b17cb ep=110117cb
    ELISH BT: stage=13 rc=0 fwrev=00000203 dma=30303 rom=0 lmp=d2b09

That is the full PCIe0 bring-up with all four rail votes accepted and the
endpoint answering as `17cb:1101`, and the Bluetooth side powering QUP0 SE6,
routing stream `0x5a3` to its own bypass bank and completing HCI_Reset plus
Read_Local_Version against the ROM. `rom=0` only means the btqca firmware boot
was skipped (`elish-bt` bit 1). With `elish-bt=1` the controller reports
`rom=2000d2b lmp=27ec0b` after the same stage: the stock `htbtfw20.tlv` and
`htnv20.bin` were accepted and HCI answered from the patched firmware
(LMP version 11), so both the ROM and the firmware path work on elish.

Reuse [UniXNU-gts7xlwifi at `88b34f9`](https://github.com/rui12366B/UniXNU-gts7xlwifi/tree/88b34f97100a01aab4ea6b86dc9c748b2114c382):
it runs the same QCA6390, SM8250 and iPadOS 17.7.11 (`21H461`). It has the
ath11k/MHI/QMI path and an IOHID-independent GENI UART/HCI path. Its GPIOs and
power settings are for Samsung; in particular, WLAN_EN 90, BT_EN 76, and
the Samsung fingerprint pin exclusions cannot be copied to elish. Its
Bluetooth Settings path also modifies userland.

`T970WifiProbe.cpp`, `T970Bluetooth.cpp`, `ElishRadioRpmh.cpp`,
`MhiBoot.inc` and `T970Rpmh.inc` are that reference's code with elish's board
values. The rail votes use this tablet's DTS `qcom,resource-name` values —
Wi-Fi `smpa4` 1.8 V, `smpa6` 0.95 V, `smpa5` 1.9 V, `smpc8` 1.35 V; Bluetooth
also `ldoa16` 3.024 V — because the reference's Samsung names would not resolve
in the elish command DB. The boot opts in with `elish-radio=1` plus
`elish-wifi=<stage>` and/or `elish-bt=<bits>`; `elish-wifi=2` powers the link and
reads the endpoint ID without starting MHI, `elish-bt=3` reads the ROM version
without loading firmware. `elish-radio` only maps the RPMh windows, and the
probe/engine then run on their own threads after the late display probe.
The display archive recipe compiles these sources and needs
`ELISH_QCA_BLUETOOTH_DIR` pointing at the pinned QcaBluetooth checkout; it
generates the QCA6390 copy of that component's `qbt_linux.c`. Setting
`ELISH_RADIO_FIRMWARE_DIR` to the directory extracted from the stock package
(`.cache/firmware/elish-qca6390`) embeds those blobs in the kernel and serves
them to `sheng_fw_open`/`sheng_fw_read`; without it the table is empty and a
firmware request returns "no such file".
