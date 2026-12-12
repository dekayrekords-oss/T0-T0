#include "watchdog_core.h"
#include <cassert>
#include <iostream>
#include <string>

namespace {
uint64_t counter = 0xA000;
uint64_t nonce() { return ++counter; }
std::string answer(const std::string& question) {
    const auto split = question.find_last_of(' ');
    std::string payload = question.substr(0, split);
    payload.replace(0, 4, "TWA1");
    return tw::frame(payload);
}
struct Rig {
    tw::Core core{0x1122334455667788ULL, nonce};
    std::string last_question;
    explicit Rig(bool held = false, uint32_t start = 0) { core.boot(start, held); }
    void step(uint32_t now, bool reply = true, bool held = false, bool usb = true) {
        core.tick(now, usb, held);
        auto output = core.take_output();
        if (output.challenge) {
            last_question = output.line;
            if (reply) {
                auto response = answer(output.line);
                core.receive(response.data(), response.size(), now);
            }
        }
        core.tick(now, usb, held);
        core.take_output();
    }
    void run(uint32_t base, unsigned duration, bool reply = true, bool held = false) {
        for (unsigned delta = 0; delta <= duration; delta += 20) step(base + delta, reply, held);
    }
    void ready() { run(0, 2200); assert(core.can_arm()); assert(!core.relay_on()); }
    void armed() {
        ready(); step(2300, true, true); step(2339, true, true);
        assert(!core.relay_on()); step(2340, true, true); assert(core.relay_on());
        run(2400, 200, true, false);  // Last valid response at 2600.
    }
};

void crc_vector() {
    assert(tw::crc32("123456789", 9) == 0xCBF43926u);
    assert(tw::crc32("abc", 3) == 0x352441C2u);
    assert(tw::frame("abc") == "abc 352441C2\n");
}
void off_without_host() {
    Rig r;
    r.run(0, 5000, false);
    assert(!r.core.relay_on()); assert(!r.core.can_arm());
    r.step(5100, false, true); r.step(5140, false, true);
    assert(!r.core.relay_on());
}
void manual_arm_and_debounce() { Rig r; r.armed(); }
void no_auto_arm_with_healthy_host() { Rig r; r.run(0, 10000); assert(!r.core.relay_on()); }
void single_packet_never_qualifies() {
    Rig r; r.step(0); r.run(20, 4000, false);
    assert(!r.core.can_arm());
    r.step(4100, false, true); r.step(4140, false, true); assert(!r.core.relay_on());
}
void timeout_exactly_one_second() {
    Rig r; r.armed(); r.step(3599, false); assert(r.core.relay_on());
    r.step(3600, false); assert(!r.core.relay_on()); assert(!r.core.can_arm());
}
void challenge_transmission_never_renews_lease() {
    Rig r; r.armed(); r.run(2800, 800, false); assert(!r.core.relay_on());
}
void late_response_cannot_rescue_expired_lease() {
    Rig r; r.armed(); r.step(3599, false); assert(r.core.relay_on());
    auto late = answer(r.last_question);
    r.core.receive(late.data(), late.size(), 3600);
    assert(!r.core.relay_on());
}
void expired_challenge_rejected() {
    Rig r; r.step(0, false); auto stale = answer(r.last_question);
    r.core.receive(stale.data(), stale.size(), 200);
    r.run(200, 2400, false); assert(!r.core.can_arm());
}
void replaced_challenge_rejected() {
    Rig r; r.step(0, false); auto stale = answer(r.last_question);
    r.step(200, false); r.core.receive(stale.data(), stale.size(), 201);
    r.run(220, 2400, false); assert(!r.core.can_arm());
}
void duplicate_response_never_renews_lease() {
    Rig r; r.armed(); auto duplicate = answer(r.last_question);
    for (unsigned now = 2800; now <= 3600; now += 200) {
        r.core.receive(duplicate.data(), duplicate.size(), now); r.step(now, false);
    }
    assert(!r.core.relay_on());
}
void invalid_crc_never_renews_lease() {
    Rig r; r.armed();
    for (unsigned now = 2800; now <= 3600; now += 200) {
        r.step(now, false); auto bad = answer(r.last_question); bad[6] ^= 1;
        r.core.receive(bad.data(), bad.size(), now);
    }
    assert(!r.core.relay_on());
}
void wrong_session_with_valid_crc_rejected() {
    Rig r; r.step(0, false);
    auto payload = r.last_question.substr(0, r.last_question.find_last_of(' '));
    payload.replace(0, 4, "TWA1"); payload[5] = 'F'; auto bad = tw::frame(payload);
    r.core.receive(bad.data(), bad.size(), 1); r.run(20, 2400, false);
    assert(!r.core.can_arm());
}
void held_button_at_boot_never_arms() {
    Rig r(true); r.run(0, 2400, true, true); assert(!r.core.relay_on());
    r.step(2500); r.step(2540); r.step(2600, true, true); r.step(2640, true, true);
    assert(r.core.relay_on());
}
void premature_press_does_not_become_arm_later() {
    Rig r; r.run(0, 80); r.run(100, 2300, true, true);
    assert(!r.core.relay_on());
}
void recovered_heartbeat_requires_new_press() {
    Rig r; r.armed(); r.step(3600, false); r.run(3800, 2400);
    assert(r.core.can_arm()); assert(!r.core.relay_on());
    r.step(6300, true, true); r.step(6340, true, true); assert(r.core.relay_on());
}
void held_arm_cannot_bypass_fault() {
    Rig r; r.armed(); r.step(2700, true, true); r.step(2740, true, true);
    r.step(3600, false, true); r.run(3800, 2400, true, true);
    assert(!r.core.relay_on());
    r.step(6300); r.step(6340); r.step(6400, true, true); r.step(6440, true, true);
    assert(r.core.relay_on());
}
void usb_loss_and_reconnect_stay_off() {
    Rig r; r.armed(); r.step(2700, false, false, false); assert(!r.core.relay_on());
    r.run(2800, 2400); assert(!r.core.relay_on()); assert(r.core.can_arm());
}
void overflow_latches_off() {
    Rig r; r.armed(); r.core.overflow(2700); assert(!r.core.relay_on());
    r.run(2800, 2400); assert(!r.core.relay_on());
}
void watchdog_failure_is_permanent_until_reset() {
    Rig r; r.armed(); r.core.watchdog_failure(2700);
    r.run(2800, 3000); r.step(5900, true, true); r.step(5940, true, true);
    assert(!r.core.relay_on()); assert(!r.core.can_arm());
}
void timer_wrap_arms_and_expires() {
    constexpr uint32_t base = 0xFFFFFF00u;
    Rig r(false, base); r.run(base, 2200); assert(r.core.can_arm());
    r.step(base + 2300, true, true); r.step(base + 2340, true, true);
    assert(r.core.relay_on()); r.run(base + 2400, 200);
    r.step(base + 3599, false); assert(r.core.relay_on());
    r.step(base + 3600, false); assert(!r.core.relay_on());
}
}
int main() {
    const struct { const char* name; void (*run)(); } tests[] = {
        {"CRC vectors", crc_vector}, {"no host", off_without_host},
        {"manual arm and debounce", manual_arm_and_debounce},
        {"healthy host never autoarms", no_auto_arm_with_healthy_host},
        {"one stale packet", single_packet_never_qualifies},
        {"one second timeout", timeout_exactly_one_second},
        {"challenges do not renew", challenge_transmission_never_renews_lease},
        {"late reply cannot rescue", late_response_cannot_rescue_expired_lease},
        {"expired challenge", expired_challenge_rejected},
        {"replaced challenge", replaced_challenge_rejected},
        {"duplicate response", duplicate_response_never_renews_lease},
        {"bad CRC", invalid_crc_never_renews_lease},
        {"wrong session", wrong_session_with_valid_crc_rejected},
        {"held at boot", held_button_at_boot_never_arms},
        {"premature press", premature_press_does_not_become_arm_later},
        {"recovery requires press", recovered_heartbeat_requires_new_press},
        {"held across fault", held_arm_cannot_bypass_fault},
        {"USB loss", usb_loss_and_reconnect_stay_off}, {"overflow", overflow_latches_off},
        {"WDT failure", watchdog_failure_is_permanent_until_reset},
        {"millis rollover", timer_wrap_arms_and_expires},
    };
    for (const auto& test : tests) { test.run(); std::cout << "PASS " << test.name << '\n'; }
    std::cout << sizeof(tests) / sizeof(tests[0]) << " firmware core tests passed\n";
}
