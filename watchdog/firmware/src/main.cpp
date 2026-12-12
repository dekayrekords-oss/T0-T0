#include <Arduino.h>
#include <Wire.h>
#include <esp32-hal-i2c.h>
#include <esp_idf_version.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <string>
#include <cstdio>
#include "arm_imu.h"
#include "watchdog_core.h"
#include "servo_probe.h"
#include "usb_presence.h"

#if !ARDUINO_USB_MODE || !ARDUINO_USB_CDC_ON_BOOT
#error "This adapter requires native ESP32-S3 HWCDC Serial (USB mode 1, CDC on boot)."
#endif

namespace {
constexpr uint8_t RELAY_PIN = 4;  // XIAO D3 -> active-high driver PWM input.
constexpr uint8_t ARM_PIN = 6;    // XIAO D5 -> momentary button to signal GND.
constexpr unsigned RX_BUDGET = 32;
tw::Core* core = nullptr;
char rx[tw::MAX_LINE + 1];
size_t rx_size = 0;
bool discarding = false;
bool fatal = false;
tw::ServoProbe servo_probe;
HardwareSerial servo_bus(1);
std::string pending_servo_reply;
tw::UsbPresence usb_presence;
uint32_t imu_emitted_at = 0;
bool imu_emitted = false;

class ImuWireBus final : public tw::ArmImuBus {
public:
    bool enabled = false;
    int last_failed_error = 0;
    uint32_t failures = 0, max_io_us = 0;
    bool complete(int error, uint32_t started) {
        const uint32_t elapsed = micros() - started;
        if (elapsed > max_io_us) max_io_us = elapsed;
        if (error != ESP_OK) { last_failed_error = error; ++failures; }
        return error == ESP_OK;
    }
    bool write(uint8_t address, uint8_t reg, uint8_t value) override {
        if (!enabled) return false;
        const uint8_t data[] = {reg, value};
        const uint32_t started = micros();
        return complete(i2cWrite(0, address, data, sizeof(data), 10), started);
    }
    bool read(uint8_t address, uint8_t reg, uint8_t* data, uint8_t length) override {
        if (!enabled || length == 0 || length > 12) return false;
        // Same HAL used by Wire, exposing its actual error rather than hiding it.
        size_t received = 0;
        const uint32_t started = micros();
        int error = i2cWriteReadNonStop(0, address, &reg, 1, data, length, 10, &received);
        if (error == ESP_OK && received != length) error = ESP_FAIL;
        return complete(error, started);
    }
};
ImuWireBus imu_bus;
tw::ArmImu arm_imu(imu_bus);

std::string imu_payload(uint32_t now) {
    const auto& s = arm_imu.status();
    const uint32_t age = s.has_sample ? now - s.sample.millis : UINT32_MAX;
    const char* state = "FAULT";
    switch (s.state) {
    case tw::ArmImuState::Idle: state = "IDLE"; break;
    case tw::ArmImuState::Starting: state = "START"; break;
    case tw::ArmImuState::Ready: state = "READY"; break;
    case tw::ArmImuState::Stale: state = "STALE"; break;
    case tw::ArmImuState::Paused: state = "PAUSED"; break;
    case tw::ArmImuState::Fault: break;
    }
    if (s.state == tw::ArmImuState::Ready && (!s.has_sample || age > 300 || s.error != tw::ArmImuError::None)) state = "STALE";
    const char* error = "IO";
    switch (s.error) {
    case tw::ArmImuError::None: error = "NONE"; break;
    case tw::ArmImuError::Nack: error = "NACK"; break;
    case tw::ArmImuError::WrongIdentity: error = "WHO"; break;
    case tw::ArmImuError::ShortRead: error = "READ"; break;
    case tw::ArmImuError::Io: break;
    case tw::ArmImuError::StalledDataReady: error = "STALE"; break;
    case tw::ArmImuError::ConfigMismatch: error = "CONFIG"; break;
    }
    char raw[25] = {};
    for (unsigned i = 0; i < 6; ++i) {
        const uint16_t value = static_cast<uint16_t>(i < 3 ? s.sample.gyro[i] : s.sample.accel[i - 3]);
        std::snprintf(raw + 4 * i, 5, "%02X%02X", static_cast<unsigned>(value & 255), static_cast<unsigned>(value >> 8));
    }
    char payload[tw::MAX_LINE + 1];
    const int size = std::snprintf(payload, sizeof(payload), "TSI1 %s %02X %02X %lu %lu %lu %lu %s %s", state,
        static_cast<unsigned>(s.address), static_cast<unsigned>(s.identity),
        static_cast<unsigned long>(s.sample.sequence), static_cast<unsigned long>(s.sample.millis),
        static_cast<unsigned long>(age), static_cast<unsigned long>(s.errors), error, raw);
    if (size < 0 || size > static_cast<int>(tw::MAX_LINE - 9)) return {};
    return std::string(payload, static_cast<size_t>(size));
}

uint64_t random64() {
    return (static_cast<uint64_t>(esp_random()) << 32) | esp_random();
}
void relay_write(bool enabled) {
    digitalWrite(RELAY_PIN, enabled && !fatal ? HIGH : LOW);
}
bool usb_connected() {
    // operator bool() also reflects TX progress, rather than cable presence.
    // Host death/port closure is independently enforced by the nonce lease.
    return usb_presence.update(millis(), HWCDC::isPlugged());
}

bool initialize_watchdog() {
#if ESP_IDF_VERSION_MAJOR >= 5
    esp_task_wdt_config_t config = {};
    config.timeout_ms = 1000;
    config.idle_core_mask = 0;
    config.trigger_panic = true;
    esp_err_t error = esp_task_wdt_init(&config);
    if (error == ESP_ERR_INVALID_STATE) error = esp_task_wdt_reconfigure(&config);
#else
    // On IDF 4 this also reconfigures an already-initialized task watchdog.
    esp_err_t error = esp_task_wdt_init(1, true);
#endif
    if (error != ESP_OK) return false;
    error = esp_task_wdt_add(nullptr);
    return error == ESP_OK || esp_task_wdt_status(nullptr) == ESP_OK;
}

bool tsp_frame_payload(const char* line, size_t size, std::string& payload) {
    if (size == 0 || size > tw::MAX_LINE + 1 || line[size - 1] != '\n') return false;
    size_t end = size - 1;
    if (end && line[end - 1] == '\r') --end;
    if (end < 10 || line[end - 9] != ' ') return false;
    const size_t payload_size = end - 9;
    uint32_t supplied = 0;
    for (size_t i = payload_size + 1; i < end; ++i) {
        const char ch = line[i];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'A' && ch <= 'F'))) return false;
        supplied = (supplied << 4) | static_cast<uint32_t>(ch <= '9' ? ch - '0' : ch - 'A' + 10);
    }
    if (tw::crc32(line, payload_size) != supplied) return false;
    payload.assign(line, payload_size);  // Input is length-bounded, never NUL-terminated.
    if (payload.compare(0, 5, "TSP1 ") != 0) return false;
    return true;
}

bool diagnostics_allowed() {
    return !fatal && usb_connected() && !core->relay_on() && !core->can_arm();
}

void cancel_diagnostics() {
    servo_probe.cancel();
    pending_servo_reply.clear();
}

void process_line() {
    std::string payload;
    if (!fatal && tsp_frame_payload(rx, rx_size, payload)) {
        if (!diagnostics_allowed()) return;
        if (servo_probe.busy() || !pending_servo_reply.empty()) return;
        if (payload == "TSP1 INPUTS") {
            pending_servo_reply = digitalRead(ARM_PIN) == LOW ? "TSP1 INPUTS 1" : "TSP1 INPUTS 0";
            return;
        }
        if (payload == "TSP1 BUS") {
            char stats[80];
            std::snprintf(stats, sizeof(stats), "TSP1 BUS %d %lu %lu", imu_bus.last_failed_error,
                static_cast<unsigned long>(imu_bus.max_io_us), static_cast<unsigned long>(imu_bus.failures));
            pending_servo_reply = stats;
            return;
        }
        if (servo_bus.available() > 0) pending_servo_reply = "TSP1 ERROR BUS_BUSY";
        else if (!servo_probe.start(payload, millis())) pending_servo_reply = "TSP1 ERROR BAD_COMMAND";
        return;
    }
    core->receive(rx, rx_size, millis());
}

void drain_input() {
    if (!usb_connected()) {
        rx_size = 0;
        discarding = false;
        cancel_diagnostics();
        return;
    }
    unsigned budget = RX_BUDGET;
    while (budget-- && Serial.available() > 0) {
        const int value = Serial.read();
        if (value < 0) break;
        const char ch = static_cast<char>(value);
        if (discarding) {
            if (ch == '\n') discarding = false;
            continue;
        }
        if (ch == '\n') {
            rx[rx_size++] = ch;
            process_line();
            rx_size = 0;
        } else if (rx_size < tw::MAX_LINE) {
            rx[rx_size++] = ch;
        } else {
            rx_size = 0;
            discarding = true;  // Never treat the tail of an overlong line as a new frame.
            core->overflow(millis());
            cancel_diagnostics();
        }
    }
}

void service_servo() {
    if (!diagnostics_allowed()) cancel_diagnostics();
    uint8_t packet[8];
    size_t size = 0;
    if (servo_probe.busy() && servo_bus.availableForWrite() >= 8 &&
        servo_probe.take_request(packet, sizeof(packet), size)) {
        if (servo_bus.write(packet, size) != size) {
            servo_probe.cancel();
            pending_servo_reply = "TSP1 ERROR TX_FAILED";
        }
    }
    unsigned budget = RX_BUDGET;
    while (budget-- && servo_bus.available() > 0) {
        const int byte = servo_bus.read();
        if (byte < 0) break;
        servo_probe.receive(static_cast<uint8_t>(byte));
    }
    if (diagnostics_allowed() && pending_servo_reply.empty()) {
        servo_probe.poll(millis(), pending_servo_reply);
    }
}

void emit() {
    const auto output = core->take_output();
    if (!usb_connected()) { cancel_diagnostics(); return; }
    std::string line = output.line;
    if (line.empty() && !pending_servo_reply.empty()) {
        line = tw::frame(pending_servo_reply);
        pending_servo_reply.clear();
    }
    bool imu_line = false;
    if (line.empty() && (!imu_emitted || static_cast<uint32_t>(millis() - imu_emitted_at) >= 100)) {
        const auto payload = imu_payload(millis());
        if (!payload.empty()) { line = tw::frame(payload); imu_line = true; }
    }
    if (line.empty()) return;
    const size_t size = line.length();
    // Output is best-effort. No old challenge is queued for a future connection.
    if (Serial.availableForWrite() >= static_cast<int>(size)) {
        Serial.write(reinterpret_cast<const uint8_t*>(line.data()), size);
        if (imu_line) { imu_emitted_at = millis(); imu_emitted = true; }
    }
}
}  // namespace

void setup() {
    // External 10k pulldown holds OFF during ROM boot/reset before this code runs.
    digitalWrite(RELAY_PIN, LOW);
    pinMode(RELAY_PIN, OUTPUT);
    pinMode(ARM_PIN, INPUT_PULLUP);
    static tw::Core state(random64(), random64);
    core = &state;
    core->boot(millis(), digitalRead(ARM_PIN) == LOW);
    fatal = !initialize_watchdog();
    if (fatal) core->watchdog_failure(millis());
    Serial.setTxTimeoutMs(0);
    Serial.setTimeout(0);
    Serial.begin(115200);  // Native USB CDC; never wait for host enumeration.
    servo_bus.setTxBufferSize(256);
    servo_bus.setRxBufferSize(256);
    servo_bus.begin(1000000, SERIAL_8N1, 44, 43);
    servo_bus.setTimeout(0);
    Wire.setTimeOut(10);
    imu_bus.enabled = Wire.begin(1, 2, 50000);  // D0 SDA, D1 SCL, separate from relay/ARM/UART.
    arm_imu.start(millis());
    imu_emitted = false;
}

void loop() {
    if (fatal) {
        relay_write(false);
        cancel_diagnostics();
        core->tick(millis(), usb_connected(), digitalRead(ARM_PIN) == LOW);
        emit();
        delay(1);
        return;
    }
    // Deassert an expired lease before doing any serial work.
    core->tick(millis(), usb_connected(), digitalRead(ARM_PIN) == LOW);
    relay_write(core->relay_on());
    drain_input();
    core->tick(millis(), usb_connected(), digitalRead(ARM_PIN) == LOW);
    relay_write(core->relay_on());
    service_servo();
    core->tick(millis(), usb_connected(), digitalRead(ARM_PIN) == LOW);
    relay_write(core->relay_on());
    arm_imu.poll(millis());  // At most one I2C operation, timeout 10 ms.
    core->tick(millis(), usb_connected(), digitalRead(ARM_PIN) == LOW);
    relay_write(core->relay_on());
    emit();
    // The task actually performing the checks must feed its own watchdog.
    if (esp_task_wdt_reset() != ESP_OK) {
        fatal = true;
        relay_write(false);
        core->watchdog_failure(millis());
        cancel_diagnostics();
    }
    delay(1);  // Also let idle tasks run; no autonomous output/PWM peripheral is used.
}
