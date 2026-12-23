// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single-slot completion policy. Port supplies ordered MMIO, invalidate-only
// descriptor reads, a monotonic deadline and bounded pacing. No resubmission.
enum class UfsTransferEnd { Completed, Fatal, Timeout };
struct UfsTransferPoll {
  uint32_t polls = 0, doorbellSeen = 0, interruptSeen = 0, ocs = 15;
  bool interruptOnly = false;
  bool memoryOnly = false;
};
static constexpr uint32_t kUfsFatalStatus = 0x71880U;

template <class Port>
static UfsTransferEnd pollUfsTransfer(Port &port, UfsTransferPoll &state)
{
  for (;;) {
    ++state.polls;
    // The probe uses UTRCS instead of reading the doorbell after submission.
    uint32_t doorbell = state.interruptOnly || state.memoryOnly ? 0 : port.doorbell();
    state.doorbellSeen |= doorbell;
    uint32_t interrupt = state.memoryOnly ? 0 : port.interrupt();
    state.interruptSeen |= interrupt;
    if (state.interruptSeen & kUfsFatalStatus) return UfsTransferEnd::Fatal;
    if (state.interruptOnly ? (interrupt & 1) : !(doorbell & 1)) {
      state.ocs = port.completedOcs();
      // Even a cleared doorbell is insufficient until the controller updates OCS.
      if (state.ocs != 15) return UfsTransferEnd::Completed;
    }
    if (port.expired()) return UfsTransferEnd::Timeout;
    port.delay();
  }
}
