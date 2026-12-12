#pragma once
#include "Arduino.h"

class TwoWire {
public:
    bool ack = false, started = false;
    unsigned timeout_ms = 0, io_delay_ms = 0, operations = 0;
    int sda = -1, scl = -1;
    uint8_t regs[256] = {};
    std::vector<uint8_t> tx;
    std::deque<uint8_t> rx;
    bool begin(int a, int b, unsigned) { sda = a; scl = b; started = true; return true; }
    void setTimeOut(unsigned value) { timeout_ms = value; }
    void beginTransmission(uint8_t) { tx.clear(); }
    size_t write(uint8_t value) { tx.push_back(value); return 1; }
    uint8_t endTransmission(bool stop) {
        if (!stop) return 0;
        ++operations; fake_ms += io_delay_ms;
        if (!ack) return 2;
        if (tx.size() == 2) regs[tx[0]] = tx[1];
        return 0;
    }
    uint8_t requestFrom(uint8_t, uint8_t size, bool) {
        ++operations; fake_ms += io_delay_ms; rx.clear();
        if (!ack || tx.size() != 1) return 0;
        for (unsigned i = 0; i < size; ++i) rx.push_back(regs[(tx[0] + i) & 255]);
        return size;
    }
    int read() {
        if (rx.empty()) return -1;
        int value = rx.front(); rx.pop_front(); return value;
    }
};
inline TwoWire Wire;
