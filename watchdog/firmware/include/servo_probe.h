#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace tw {
// Portable, read-only HX/STS packet engine. The adapter owns bounded UART IO.
class ServoProbe {
public:
    bool start(const std::string& payload, uint32_t now);
    bool take_request(uint8_t* packet, std::size_t capacity, std::size_t& size);
    void receive(uint8_t byte);
    bool poll(uint32_t now, std::string& response);
    void cancel();
    bool busy() const { return busy_; }
private:
    bool busy_ = false, tx_pending_ = false, overflow_ = false;
    uint8_t id_ = 0, expected_ = 0;
    uint8_t rx_[32] = {}, tx_[8] = {};
    std::size_t rx_size_ = 0, tx_size_ = 0;
    uint32_t started_ = 0;
};
}  // namespace tw
