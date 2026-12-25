// SPDX-License-Identifier: BSD-2-Clause-Patent
// Milestone-1 link stubs for Xiaomi Pad 5 Pro Wi-Fi (elish) macOS 27.3 kernel bring-up.
// Provides zeroed/no-op definitions for optional display/GPU/peripheral telemetry hooks
// referenced by BootRamoops.c, NativeUfs.late.o, NativeRamBlock.late.o, and ArmCpu.o
// until macOS 27.3 (26C5035r) display/peripheral archives are linked.

typedef unsigned int u32;
typedef unsigned long long u64;
typedef unsigned int boolean_t;

void alioth_pcie_init(void) {}
void alioth_backlight_probe(void) {}
void alioth_buttons_probe(void) {}
void sheng_cpufreq_probe(void) {}

// native_legacy_display_probe / native_legacy_display_late_probe are now provided
// by package/LegacyDisplayProbe.cpp (Milestone 2 CPU GOP + UFS + AES + AKS).
const int unixnu_kernel_stack_shift = 16;
void native_exit_trace(int pid, const char *name, int status) { (void)pid; (void)name; (void)status; }

unsigned int native_ufs_dpu_map(unsigned int slot, const unsigned long long *pages, unsigned int count)
{
    (void)slot; (void)pages; (void)count;
    return 0;
}
volatile unsigned int native_ufs_dpu_state = 0;

int native_gpu_trace_enabled(void) { return 0; }
void native_gpu_trace_record(unsigned int event, unsigned int pid, const unsigned long long *values, unsigned int count)
{
    (void)event; (void)pid; (void)values; (void)count;
}
_Bool native_adreno_fences(unsigned int *submitted, unsigned int *retired)
{
    (void)submitted; (void)retired;
    return 0;
}
_Bool native_adreno_fences_detail(unsigned int *submitted, unsigned int *retired, unsigned int *detail)
{
    (void)submitted; (void)retired; (void)detail;
    return 0;
}

int boot_log_export_put(unsigned int generation, unsigned int total, unsigned int offset,
    const void *data, unsigned int size)
{
    (void)generation; (void)total; (void)offset; (void)data; (void)size;
    return 0;
}

/* Optional Adreno/DPU/Flip/MDSS/Standby/VBlank hooks referenced by NativeLegacyDisplay.late.o
 * (CPU GOP mode in Milestone 2; real implementations wired in later peripheral milestones). */
void native_adreno_arm_display_watch(unsigned int a, unsigned int b, unsigned int c, _Bool d)
{ (void)a; (void)b; (void)c; (void)d; }
void native_adreno_disarm_display_watch(void) {}
void native_adreno_register_display_wake(void (*cb)(void *), void *ctx)
{ (void)cb; (void)ctx; }
_Bool native_adreno_surface_fence(unsigned long long a, unsigned long long b, unsigned long long c, void *d)
{ (void)a; (void)b; (void)c; (void)d; return 0; }
_Bool native_adreno_both_rings_fences(unsigned int *a, unsigned int *b, unsigned int *c, unsigned int *d)
{ (void)a; (void)b; (void)c; (void)d; return 0; }
_Bool native_adreno_ring_done_lockfree(unsigned int a, unsigned int b)
{ (void)a; (void)b; return 0; }
void native_adreno_scanout_released(unsigned long long a, unsigned int b)
{ (void)a; (void)b; }
void sheng_gpu_note_display_wait(unsigned long long a)
{ (void)a; }

void native_flip_frame_offered(void) {}
void native_mdss_surface_offered(void *m) { (void)m; }
unsigned int native_legacy_vsync_state(unsigned long long *a, unsigned long long *b, unsigned int *c)
{ (void)a; (void)b; (void)c; return 0; }
void native_legacy_relbufinfo_notify_dispatch(void *a, void *b)
{ (void)a; (void)b; }

int native_dpu_retain_ubwc_companion(void *a, unsigned long long b)
{ (void)a; (void)b; return 0; }
int native_dpu_set_scanout_slot(unsigned int a, unsigned long long b, unsigned int c)
{ (void)a; (void)b; (void)c; return 0; }
_Bool native_dpu_ubwc_companion_matches(void *a, unsigned long long b)
{ (void)a; (void)b; return 0; }
_Bool native_dpu_ubwc_ready(void) { return 0; }

void sheng_display_standby_notify(unsigned int a) { (void)a; }
void sheng_display_standby_wait_awake(void) {}
void sheng_dpu_vblank_arm(unsigned long long a) { (void)a; }
unsigned long long sheng_dpu_vblank_last_abs(void) { return 0; }
void sheng_dpu_vblank_register(void (*cb)(void *), void *ctx) { (void)cb; (void)ctx; }

/* Optional AppleKeyStoreState diagnostic hooks referenced by NativeKeyStoreEvents.late.o */
void native_aks_call_detail(unsigned int sel, int rc, const void *a, unsigned int b, const void *c, unsigned int d)
{ (void)sel; (void)rc; (void)a; (void)b; (void)c; (void)d; }
int native_aks_per_user_not_found(void) { return 0; }
int native_aks_soft_screen_lock(void) { return 0; }

/* ArmCpu optional platform sleep/idle hooks & scheduler flags */
void (*arm64_platform_sleep_hook)(boolean_t boot_cpu) = 0;
boolean_t (*arm64_platform_idle_enter_hook)(void *cpu_id, boolean_t no_local_timer,
    boolean_t (*migrate_local_timers)(void)) = 0;
void (*arm64_platform_idle_resume_hook)(void *cpu_id) = 0;
int sheng_sched_has_active_gpu_render(void) { return 0; }
volatile u32 sheng_system_sleeping = 0;

/* Optional USB debug console & direct UFS store readv hooks (NativeUfs / NativeRamBlock) */
void qcom_usb_debug_write(const char *data, unsigned long size) { (void)data; (void)size; }
void qcom_usb_debug_wait_drained(void) {}
int native_ufs_store_readv(void *reqs, unsigned int count) { (void)reqs; (void)count; return -1; }

/* native_legacy_* telemetry is now provided by LegacyDisplayProbe.o / NativeLegacyDisplay.late.o */
int native_legacy_vsync_kick(void) { return 0; }

/* native_touch_*, native_buttons_*, and native_hid_input_probe are provided by
 * TouchProbe.cpp, Buttons.c, and ElishMacHidInput.cpp when ELISH_TOUCH_FIRMWARE is staged. */

char native_battery_row[120];
volatile unsigned native_battery_changes = 0;
volatile int native_battery_error = 0;
volatile unsigned native_battery_published = 0;

char native_usb_row[160];
volatile u32 native_usb_stage_done = 0;
volatile int native_usb_error = 0;

char native_thermal_row[160];
volatile int native_thermal_error = 0;

char pipa_wcd9380_row[128];
char pipa_sensors_row[128];
char pipa_sleep_row[128];
char native_usbc_row[160];
char native_fastcharge_row[160];
char native_kbd_rows[4][120];
char native_pen_rows[4][120];
char native_venus_rows[4][120];
char native_display_row[160];
char native_dp_row[160];
char pipa_camera_row[160];
char native_hakios_metal_row[160];

char native_gesture_rows[8][120];
volatile unsigned native_gesture_written = 0;
volatile int native_gesture_error = 0;
char native_gesture_timeline[4096];
volatile unsigned native_gesture_timeline_seq = 0;

struct native_ufs_reader_view { char name[20]; u64 requests, blocks; };
struct native_ufs_reader_view native_ufs_readers[12];

/* native_adreno_client_text, native_gpu_rows/changes/step, native_adreno_client_log,
 * native_adreno_metal_diag, native_adreno_open_log/count, native_adreno_metal_askers,
 * native_adreno_fence_wait, and native_adreno_metal_rows are now provided by
 * libAdreno650.a (NativeAdrenoPublish.cpp / NativeAdrenoSubmit.cpp) and GpuProbe.cpp. */

char native_mdss_rows[31][120];
volatile unsigned native_mdss_changes = 0;
volatile unsigned native_mdss_step = 0;

char native_flip_rows[16][120];
volatile unsigned native_flip_changes = 0;

/* Optional NativeUfs / ArmCpu weak-imported flags & bootloader reset hook */
int boot_reset_bootloader(char *text, unsigned size) { (void)text; (void)size; return 0; }
volatile u32 elish_usb_marker_ready = 1;
volatile u32 elish_usb_marker_failed = 0;
volatile u32 native_external_display_active = 0;

/* Optional ath11k upper-stack telemetry/hooks referenced by T970WifiProbe.cpp
 * during Stage 1-5 PCIe0/MHI bring-up (replaced when ath11k stack is linked). */
char native_wifi_note[128][112];
volatile unsigned int native_wifi_note_n = 0;
unsigned long long (*volatile nw_wifi_wr_clock)(void) = 0;
void nw_wifi_wr_note(unsigned int off, unsigned int v) { (void)off; (void)v; }
volatile unsigned int t970_wifi_stack[16];
void t970_wifi_stack_run(unsigned long long barPa) { (void)barPa; }

/* Optional weak_import hooks referenced by UniXNU/GopFramebuffer (bumped in UniXNU@05f072f).
 * Required as concrete symbols for arm64e.kernel static link ($auth_ptr$ia). */
_Bool native_dpu_query_ubwc_surface(unsigned long long anchor_pa, unsigned int *out_total_bytes,
    unsigned int *out_pixel_offset, unsigned int *out_pixel_pitch, unsigned int *out_flag_pitch) {
    (void)anchor_pa; (void)out_total_bytes; (void)out_pixel_offset;
    (void)out_pixel_pitch; (void)out_flag_pitch;
    return 0;
}
unsigned long long native_legacy_surface_plane_offset(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
unsigned long long native_legacy_surface_plane_stride(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
unsigned long long native_legacy_surface_plane_width(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
unsigned long long native_legacy_surface_plane_height(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
unsigned long long native_legacy_surface_plane_element(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
unsigned long long native_legacy_surface_plane_size(void *surface, unsigned int plane) { (void)surface; (void)plane; return 0; }
void *native_legacy_surface_copy_value(void *surface, const char *key, unsigned int *seed) { (void)surface; (void)key; (void)seed; return 0; }
int qcom_dsi_backlight_set_level(int level_q16) { (void)level_q16; return (int)0xe00002c7u; /* kIOReturnUnsupported */ }
int sheng_backlight_set_level(int level_q16) { (void)level_q16; return (int)0xe00002c7u; }
int qcom_dsi_backlight_set_nits(int nits_q16) { (void)nits_q16; return (int)0xe00002c7u; }
