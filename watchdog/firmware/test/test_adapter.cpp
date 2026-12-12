// Run the actual adapter with deterministic fake GPIO/USB/UART, not hardware.
#include "../src/main.cpp"
#include <cassert>
#include <iostream>

namespace {
void reset_adapter() {
    Serial = FakeSerial();
    servo_bus = HardwareSerial(1);
    Wire = TwoWire();
    imu_bus.failures = imu_bus.max_io_us = 0; imu_bus.last_failed_error = 0;
    fake_ms = 0;
    fake_wdt_result = 0;
    fake_usb_plugged = true;
    usb_presence = tw::UsbPresence();
    rx_size = 0; discarding = false; fatal = false;
    cancel_diagnostics();
    setup();
    assert(fake_pins[RELAY_PIN] == LOW);
}
void qualify(bool arm) {
    for (uint32_t now = 0; now <= 2200; now += 20) {
        core->tick(now, true, false);
        auto output = core->take_output();
        if (output.challenge) {
            std::string payload = output.line.substr(0, output.line.find_last_of(' '));
            payload.replace(0, 4, "TWA1");
            const auto response = tw::frame(payload);
            core->receive(response.data(), response.size(), now);
        }
        core->tick(now, true, false);
        core->take_output();
    }
    assert(core->can_arm());
    fake_ms = 2200;
    if (arm) {
        core->tick(2300, true, true);
        core->tick(2340, true, true);
        assert(core->relay_on());
        fake_ms = 2340;
    }
}
void bounded_frame_parser() {
    auto framed = tw::frame("TSP1 READ 2 55 1");
    // This exact-size array has no terminating NUL; ASAN checks the boundary.
    std::vector<char> bytes(framed.begin(), framed.end());
    std::string payload;
    assert(tsp_frame_payload(bytes.data(), bytes.size(), payload));
    assert(payload == "TSP1 READ 2 55 1");
    for (std::size_t n = 0; n < bytes.size(); ++n) assert(!tsp_frame_payload(bytes.data(), n, payload));
    bytes[6] ^= 1;
    assert(!tsp_frame_payload(bytes.data(), bytes.size(), payload));
}
void readonly_request_and_bounded_io() {
    reset_adapter();
    Serial.inject(tw::frame("TSP1 PING 2"));
    loop();
    assert(servo_bus.output == std::vector<uint8_t>({255,255,2,2,1,250}));
    assert(!core->relay_on() && !core->can_arm());
    servo_bus.input.assign(1000, 255);
    Serial.input.assign(1000, 'X');
    const auto usb_reads = Serial.reads, uart_reads = servo_bus.reads;
    loop();
    assert(Serial.reads - usb_reads == 32);
    assert(servo_bus.reads - uart_reads == 32);
    assert(fake_pins[RELAY_PIN] == LOW);
}
void refuses_armed_and_eligible_states() {
    for (bool arm : {false, true}) {
        reset_adapter(); qualify(arm);
        Serial.inject(tw::frame("TSP1 PING 2"));
        loop();
        assert(servo_bus.output.empty());
        assert(!servo_probe.busy());
    }
}
void lease_expires_during_uart_flood() {
    reset_adapter(); qualify(true);
    servo_bus.input.assign(1000, 255);
    fake_ms = 3200;  // Last valid heartbeat was 2200 ms.
    loop();
    assert(!core->relay_on());
    assert(fake_pins[RELAY_PIN] == LOW);
    assert(servo_bus.reads == 32);
}
void cancels_on_disconnect_overflow_and_fatal() {
    for (unsigned fault = 0; fault < 3; ++fault) {
        reset_adapter();
        assert(servo_probe.start("TSP1 PING 2", 0));
        if (fault == 0) fake_usb_plugged = false;
        if (fault == 1) { rx_size = tw::MAX_LINE; Serial.inject("X"); }
        if (fault == 2) fake_wdt_result = 1;
        loop();
        assert(!servo_probe.busy());
        assert(pending_servo_reply.empty());
        assert(fake_pins[RELAY_PIN] == LOW);
        if (fault != 2) assert(servo_bus.output.empty());
    }
}
void cdc_hint_cannot_extend_lease_and_unplug_is_bounded() {
    reset_adapter(); qualify(true); loop();
    Serial.connected = false;  // CDC/TX state can flicker while physically plugged.
    fake_ms = 3199; loop(); assert(core->relay_on());
    fake_ms = 3200; loop(); assert(!core->relay_on());
    reset_adapter(); qualify(true); loop();
    fake_usb_plugged = false;
    fake_ms = 2350; loop(); assert(core->relay_on());
    fake_ms = 2374; loop(); assert(core->relay_on());
    fake_ms = 2375; loop(); assert(!core->relay_on());
    reset_adapter(); qualify(true); loop();
    fake_usb_plugged = false;
    fake_ms = 2350; loop(); assert(core->relay_on());
    fake_usb_plugged = true;
    fake_ms = 2374; loop(); assert(core->relay_on());
    fake_usb_plugged = false;
    fake_ms = 2380; loop(); assert(core->relay_on());
    fake_ms = 2404; loop(); assert(core->relay_on());
    fake_ms = 2405; loop(); assert(!core->relay_on());
    tw::UsbPresence presence;
    assert(!presence.update(0xFFFFFFF0u, false));
    assert(presence.update(0xFFFFFFF0u, true));
    assert(presence.update(0xFFFFFFF1u, false));
    assert(presence.update(0x00000008u, false));
    assert(!presence.update(0x0000000Au, false));
}
void input_probe_is_readonly_and_never_qualifies() {
    reset_adapter();
    for (bool pressed : {false, true, false}) {
        fake_pins[ARM_PIN] = pressed ? LOW : HIGH;
        Serial.output.clear();
        Serial.inject(tw::frame("TSP1 INPUTS"));
        for (unsigned i = 0; i < 3; ++i) loop();
        const std::string output(Serial.output.begin(), Serial.output.end());
        assert(output.find(tw::frame(pressed ? "TSP1 INPUTS 1" : "TSP1 INPUTS 0")) != std::string::npos);
        assert(servo_bus.output.empty());
        assert(!core->can_arm() && !core->relay_on());
        assert(fake_pins[RELAY_PIN] == LOW);
    }
}
void imu_bus_fault_cannot_extend_relay_lease() {
    reset_adapter(); qualify(true);
    assert(Wire.sda == 1 && Wire.scl == 2 && Wire.timeout_ms == 10);
    Wire.io_delay_ms = 20;  // Conservative two-timeout phase simulation.
    fake_ms = 3198;
    const auto before = Wire.operations;
    loop();
    assert(Wire.operations - before <= 1);
    assert(fake_ms >= 3218 && !core->relay_on() && fake_pins[RELAY_PIN] == LOW);
    assert(imu_bus.last_failed_error == ESP_FAIL && imu_bus.failures == 1 && imu_bus.max_io_us == 20000);
    assert(servo_bus.output.empty());
}
void imu_frames_are_bounded_and_never_qualify() {
    reset_adapter();
    Wire.ack = true; Wire.regs[0x0F] = 0x6C; Wire.regs[0x1E] = 3;
    for (unsigned i = 0; i < 30; ++i) {
        const auto before = Wire.operations;
        loop(); assert(Wire.operations - before <= 1);
    }
    assert(arm_imu.status().has_sample);
    const auto payload = imu_payload(millis());
    assert(payload.find("TSI1 READY 6A 6C ") == 0);
    assert(tw::frame(payload).size() <= tw::MAX_LINE + 1);
    assert(!core->relay_on() && !core->can_arm() && servo_bus.output.empty());
    fake_ms += 301;
    assert(imu_payload(millis()).find("TSI1 STALE ") == 0);
}
}  // namespace
int main() {
    bounded_frame_parser();
    readonly_request_and_bounded_io();
    refuses_armed_and_eligible_states();
    lease_expires_during_uart_flood();
    cancels_on_disconnect_overflow_and_fatal();
    cdc_hint_cannot_extend_lease_and_unplug_is_bounded();
    input_probe_is_readonly_and_never_qualifies();
    imu_bus_fault_cannot_extend_relay_lease();
    imu_frames_are_bounded_and_never_qualify();
    std::cout << "9 adapter tests passed\n";
}
