#include "watchdog_core.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace tw {
namespace {
bool elapsed(uint32_t now, uint32_t then, uint32_t duration) {
    return static_cast<uint32_t>(now - then) >= duration;
}
bool uppercase_hex(char c) {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
}
}
uint32_t crc32(const char* data, std::size_t size) {
    uint32_t value = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < size; ++i) {
        value ^= static_cast<uint8_t>(data[i]);
        for (unsigned bit = 0; bit < 8; ++bit)
            value = (value >> 1) ^ ((value & 1u) ? 0xEDB88320u : 0u);
    }
    return value ^ 0xFFFFFFFFu;
}
std::string frame(const std::string& payload) {
    char checksum[10];
    std::snprintf(checksum, sizeof(checksum), " %08X", crc32(payload.data(), payload.size()));
    return payload + checksum + '\n';
}
const char* reason(Reason value) {
    switch (value) {
        case Reason::BOOT: return "BOOT";
        case Reason::NONE: return "NONE";
        case Reason::USB_LOST: return "USB_LOST";
        case Reason::TIMEOUT: return "TIMEOUT";
        case Reason::OVERFLOW_FAULT: return "OVERFLOW";
        case Reason::WDT_ERROR: return "WDT_ERROR";
    }
    return "WDT_ERROR";
}
const char* mode(Mode value) { return value == Mode::ARMED ? "ARMED" : "OFF"; }
Core::Core(uint64_t session, uint64_t (*nonce)()) : session_(session), nonce_fn_(nonce) {}
void Core::boot(uint32_t now, bool button_low) {
    sequence_ = pending_sequence_ = 0;
    pending_nonce_ = 0;
    pending_at_ = challenge_at_ = last_valid_at_ = valid_since_ = last_status_at_ = now;
    button_changed_at_ = now;
    valid_count_ = 0;
    usb_ = relay_on_ = eligible_ = have_valid_ = pending_ = sent_challenge_ = false;
    raw_pressed_ = debounced_pressed_ = button_low;
    release_required_ = status_dirty_ = true;
    permanent_fault_ = nonce_fn_ == nullptr;
    mode_ = Mode::OFF;
    reason_ = permanent_fault_ ? Reason::WDT_ERROR : Reason::BOOT;
    out_ = Output{};
}
bool Core::can_arm() const {
    return usb_ && eligible_ && !relay_on_ && !permanent_fault_ &&
           !release_required_ && !debounced_pressed_;
}
bool Core::lease_expired(uint32_t now) const {
    return have_valid_ && elapsed(now, last_valid_at_, LEASE_MS);
}
void Core::fault(Reason why, uint32_t now) {
    (void)now;
    relay_on_ = false;
    mode_ = Mode::OFF;
    eligible_ = have_valid_ = pending_ = false;
    valid_count_ = 0;
    release_required_ = true;
    reason_ = why;
    status_dirty_ = true;
    out_.line.clear();
}
void Core::update_qualification(uint32_t now) {
    const bool qualified = have_valid_ && !lease_expired(now) && valid_count_ >= 5 &&
                           elapsed(now, valid_since_, QUALIFY_MS);
    if (qualified != eligible_) status_dirty_ = true;
    eligible_ = qualified;
}
void Core::update_button(uint32_t now, bool low) {
    if (low != raw_pressed_) {
        raw_pressed_ = low;
        button_changed_at_ = now;
    }
    if (!elapsed(now, button_changed_at_, DEBOUNCE_MS)) return;
    if (!low) {
        if (debounced_pressed_ || release_required_) status_dirty_ = true;
        debounced_pressed_ = false;
        release_required_ = false;
    } else if (!debounced_pressed_) {
        const bool accept_press = can_arm();
        debounced_pressed_ = true;
        if (accept_press) {
            relay_on_ = true;
            mode_ = Mode::ARMED;
            reason_ = Reason::NONE;
            status_dirty_ = true;
        }
    }
}
void Core::challenge(uint32_t now) {
    pending_sequence_ = sequence_++;
    pending_nonce_ = nonce_fn_();
    pending_at_ = challenge_at_ = now;
    pending_ = sent_challenge_ = true;
    char payload[96];
    std::snprintf(payload, sizeof(payload), "TWQ1 %016llX %08X %016llX",
                  static_cast<unsigned long long>(session_), pending_sequence_,
                  static_cast<unsigned long long>(pending_nonce_));
    out_.line = frame(payload);
}
void Core::status(uint32_t now) {
    char payload[96];
    std::snprintf(payload, sizeof(payload), "TWS1 %016llX %s %s %d",
                  static_cast<unsigned long long>(session_), tw::mode(mode_),
                  reason(reason_), can_arm() ? 1 : 0);
    out_.line = frame(payload);
    last_status_at_ = now;
    status_dirty_ = false;
}
void Core::tick(uint32_t now, bool connected, bool button_low) {
    if (!connected) {
        if (usb_) fault(Reason::USB_LOST, now);
        usb_ = false;
        sent_challenge_ = false;
        out_.line.clear();
        update_button(now, button_low);
        return;
    }
    if (!usb_) {
        usb_ = true;
        sent_challenge_ = false;
        status_dirty_ = true;
    }
    // Expire before processing a button press or accepting a late serial reply.
    if (lease_expired(now)) fault(Reason::TIMEOUT, now);
    update_qualification(now);
    update_button(now, button_low);
    if (permanent_fault_) {
        relay_on_ = false;
        mode_ = Mode::OFF;
        if (out_.line.empty() && (status_dirty_ || elapsed(now, last_status_at_, 1000))) status(now);
        return;
    }
    // Issuing a challenge NEVER renews the lease; only its valid reply can do so.
    if (!sent_challenge_ || elapsed(now, challenge_at_, CHALLENGE_MS)) challenge(now);
    if (out_.line.empty() && (status_dirty_ || elapsed(now, last_status_at_, 1000))) status(now);
}
void Core::receive(const char* data, std::size_t size, uint32_t now) {
    if (!usb_ || permanent_fault_) return;
    if (lease_expired(now)) { fault(Reason::TIMEOUT, now); return; }
    if (!pending_ || elapsed(now, pending_at_, CHALLENGE_MS)) return;
    if (size == 0 || size > MAX_LINE + 1 || data[size - 1] != '\n') return;
    std::size_t end = size - 1;
    if (end && data[end - 1] == '\r') --end;
    if (end < 10 || data[end - 9] != ' ') return;
    const std::size_t payload_size = end - 9;
    char checksum[9];
    std::memcpy(checksum, data + payload_size + 1, 8);
    checksum[8] = 0;
    for (unsigned i = 0; i < 8; ++i) if (!uppercase_hex(checksum[i])) return;
    if (crc32(data, payload_size) != static_cast<uint32_t>(std::strtoul(checksum, nullptr, 16))) return;
    char expected[96];
    std::snprintf(expected, sizeof(expected), "TWA1 %016llX %08X %016llX",
                  static_cast<unsigned long long>(session_), pending_sequence_,
                  static_cast<unsigned long long>(pending_nonce_));
    if (std::string(data, payload_size) != expected) return;
    pending_ = false;  // Single use, including duplicate packets in the same read.
    if (!have_valid_) { valid_since_ = now; valid_count_ = 0; }
    have_valid_ = true;
    last_valid_at_ = now;
    if (valid_count_ < 65535) ++valid_count_;
    update_qualification(now);
}
void Core::overflow(uint32_t now) { fault(Reason::OVERFLOW_FAULT, now); }
void Core::watchdog_failure(uint32_t now) {
    fault(Reason::WDT_ERROR, now);
    permanent_fault_ = true;
}
Output Core::take_output() {
    Output result;
    result.relay_on = relay_on_;
    result.line.swap(out_.line);
    result.challenge = result.line.compare(0, 5, "TWQ1 ") == 0;
    return result;
}
}  // namespace tw
