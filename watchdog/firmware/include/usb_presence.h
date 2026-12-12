#pragma once
#include <cstdint>

namespace tw {
// HWCDC estimates cable presence from SOF ticks. Ignore a brief missed sample;
// the independent nonce heartbeat lease always expires after 1,000 ms.
class UsbPresence {
public:
    bool update(uint32_t now, bool present) {
        if (present) { connected_ = true; missing_ = false; return true; }
        if (!connected_) return false;
        if (!missing_) { missing_ = true; missing_at_ = now; }
        if (static_cast<uint32_t>(now - missing_at_) >= 25) connected_ = false;
        return connected_;
    }
private:
    bool connected_ = false, missing_ = false;
    uint32_t missing_at_ = 0;
};
}  // namespace tw
