#pragma once
#include <cstddef>
#include <cstdint>
#include <deque>
#include <string>
#include <vector>
constexpr int LOW = 0, HIGH = 1, OUTPUT = 1, INPUT_PULLUP = 2, SERIAL_8N1 = 0;
inline uint32_t fake_ms = 0;
inline bool fake_usb_plugged = true;
inline int fake_pins[64] = {};
inline uint32_t millis() { return fake_ms; }
inline uint32_t micros() { return fake_ms * 1000u; }
inline void delay(unsigned ms) { fake_ms += ms; }
inline void digitalWrite(int pin, int value) { fake_pins[pin] = value; }
inline int digitalRead(int pin) { return fake_pins[pin]; }
inline void pinMode(int pin, int mode) { if (mode == INPUT_PULLUP) fake_pins[pin] = HIGH; }
class FakeSerial {
public:
    bool connected = true;
    int capacity = 256;
    unsigned reads = 0;
    std::deque<uint8_t> input;
    std::vector<uint8_t> output;
    explicit operator bool() const { return connected; }
    void begin(unsigned) {}
    void setTxTimeoutMs(unsigned) {}
    void setTimeout(unsigned) {}
    int available() const { return static_cast<int>(input.size()); }
    int availableForWrite() const { return capacity; }
    int read() {
        if (input.empty()) return -1;
        const auto value = input.front(); input.pop_front(); ++reads; return value;
    }
    std::size_t write(const uint8_t* data, std::size_t size) {
        output.insert(output.end(), data, data + size); return size;
    }
    void inject(const std::string& data) { for (auto byte : data) input.push_back(byte); }
};
inline FakeSerial Serial;
class HWCDC {
public:
    static bool isPlugged() { return fake_usb_plugged; }
};
class HardwareSerial : public FakeSerial {
public:
    explicit HardwareSerial(int) {}
    void begin(unsigned, int, int, int) {}
    void setTxBufferSize(unsigned) {}
    void setRxBufferSize(unsigned) {}
};
