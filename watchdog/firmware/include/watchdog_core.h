#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace tw {
constexpr uint32_t LEASE_MS = 1000;
constexpr uint32_t CHALLENGE_MS = 200;
constexpr uint32_t QUALIFY_MS = 2000;
constexpr uint32_t DEBOUNCE_MS = 40;
constexpr std::size_t MAX_LINE = 128;  // Excludes LF.
uint32_t crc32(const char* data, std::size_t size);
std::string frame(const std::string& payload);
enum class Mode { OFF, ARMED };
enum class Reason { BOOT, NONE, USB_LOST, TIMEOUT, OVERFLOW_FAULT, WDT_ERROR };
const char* reason(Reason value);
const char* mode(Mode value);
struct Output {
    bool relay_on = false;  // Command only; no contact feedback exists.
    bool challenge = false;
    std::string line;
};
class Core {
public:
    Core(uint64_t session, uint64_t (*nonce)());
    void boot(uint32_t now, bool button_low);
    void tick(uint32_t now, bool usb_connected, bool button_low);
    void receive(const char* data, std::size_t size, uint32_t now);
    void overflow(uint32_t now);
    void watchdog_failure(uint32_t now);
    bool relay_on() const { return relay_on_; }
    bool can_arm() const;
    Mode mode() const { return mode_; }
    Output take_output();
private:
    void fault(Reason why, uint32_t now);
    void update_button(uint32_t now, bool low);
    void update_qualification(uint32_t now);
    void status(uint32_t now);
    void challenge(uint32_t now);
    bool lease_expired(uint32_t now) const;
    uint64_t session_;
    uint64_t (*nonce_fn_)();
    uint32_t sequence_ = 0, pending_sequence_ = 0;
    uint64_t pending_nonce_ = 0;
    uint32_t pending_at_ = 0, challenge_at_ = 0, last_valid_at_ = 0;
    uint32_t valid_since_ = 0, last_status_at_ = 0, button_changed_at_ = 0;
    uint16_t valid_count_ = 0;
    bool usb_ = false, relay_on_ = false, eligible_ = false, have_valid_ = false;
    bool pending_ = false, sent_challenge_ = false;
    bool raw_pressed_ = false, debounced_pressed_ = false;
    bool release_required_ = true, permanent_fault_ = false, status_dirty_ = true;
    Mode mode_ = Mode::OFF;
    Reason reason_ = Reason::BOOT;
    Output out_;
};
}  // namespace tw
