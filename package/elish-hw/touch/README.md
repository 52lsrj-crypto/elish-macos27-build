# elish touch and buttons

The experiment reuses the pipa QUP SE4 driver and the original iPadOS 17
IOHIDFamily report path. The NT36523 patch selects the elish register map,
bootloader CRC and cascade download sequence, and 12-bit point coordinates.
Only physical input produces reports. The three buttons reuse pipa's PM8150
observer reads: PON for power and volume down, GPIO6 for volume up.

Set `ELISH_TOUCH_REFS` to a local directory containing the three Git repositories
below. The build reads exactly these revisions, even if their checkout has changes.

| Repository | Revision |
| --- | --- |
| [UniXNU-pipa](https://github.com/xVanTuring/UniXNU-pipa) | `cdb3d62771e31d48d832853ee0c90964346d78da` |
| [PipaNovatekTouch](https://github.com/xVanTuring/PipaNovatekTouch) | `0025115b7125b53e582f7c6934bb27610d001647` |
| [ShengHidInput](https://github.com/UniXNU/ShengHidInput) | `5f3a37cec0c3fc4234b10726b25489a55f0d77ef` |

Set `ELISH_TOUCH_STOCK_BOOT` to the unmodified Xiaomi `OS1.0.2.0.TKYCNXM`
`boot.img` and build with the Hello configuration (`ELISH_LEGACY_DISPLAY=1`).
The builder verifies that image and extracts the embedded
`novatek_nt36523_k81a_fw01.bin`. The tablet's Android recovery log reports
panel maker `0x42`, trim `20:00:01:23:65:03`, firmware version `0x1a`,
project ID `0x5961`, and a 1600×2560 coordinate range. Other panel variants
need their corresponding stock firmware before enabling the probe.

To run `nt36523-test.c` on the host, compile it with the staged `NvtProtocol.c`
and header, then pass the extracted `fw01` file
as the only argument. On device, look for `ELISH TOUCH` (trim, download, HID
match, physical contacts and report count) and `ELISH KEYS` (PM8150 readback and
debounced presses) in the USB CDC log. A real bottom-edge swipe must change the
Setup screen to qualify touch. Exercise the two volume keys and the power key
individually to qualify the button path.

The first input image (`7819c241…`) reached Hello and then the Chinese
Appearance page on the same boot. The SpringBoard reason `0x5bc1ea44`
comes from `-[SBRestartManager _doRestartForTransition:]`. The later repeating
SIGSEGV is separate: a null GL dispatch in `CI::GLContext::init()` in the
original CoreImage. The USB session and original `launchd` stayed up during
those relaunches. The eventual return to fastboot had no logged reset reason.

The diagnostic image confirmed NT36523 firmware `0x1a`, project `0x5961`,
1600×2560, and successful matching by `IOHIDEventDriver`. PM8150 PON/GPIO6
reads also succeeded, and a short press and release of power, volume-up and
volume-down each produced the expected `ELISH KEYS` mask (`2`, `4`, `8`) on the
next poll with no read error.

The next input round reached the Setup welcome screen with `Setup` running and
`SpringBoard` alive; the earlier reboot (`0x5bc1ea44`) repeated once more, and
both `Setup` and `SpringBoard` were relaunched by `launchd`.
