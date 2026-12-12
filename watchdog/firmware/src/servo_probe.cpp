#include "servo_probe.h"
#include <array>

namespace tw {
namespace {
constexpr uint32_t RESPONSE_MS = 80;
uint8_t checksum(const uint8_t* bytes, std::size_t size) {
    uint8_t sum = 0;
    for (std::size_t i = 0; i < size; ++i) sum = static_cast<uint8_t>(sum + bytes[i]);
    return static_cast<uint8_t>(~sum);
}
bool decimal_byte(const std::string& text, uint8_t& value) {
    if (text.empty() || text.size() > 3) return false;
    unsigned parsed = 0;
    for (char ch : text) {
        if (ch < '0' || ch > '9') return false;
        parsed = parsed * 10 + static_cast<unsigned>(ch - '0');
    }
    if (parsed > 255) return false;
    value = static_cast<uint8_t>(parsed);
    return true;
}
bool allowed_read(uint8_t address, uint8_t length) {
    return (address == 0 && length >= 1 && length <= 5) ||
           (address == 5 && length == 1) ||
           (address == 55 && length == 1) ||
           (address == 56 && length >= 1 && length <= 15);
}
std::string hex(const uint8_t* bytes, std::size_t size) {
    static constexpr char digits[] = "0123456789ABCDEF";
    std::string result;
    result.reserve(size * 2);
    for (std::size_t i = 0; i < size; ++i) {
        result += digits[bytes[i] >> 4];
        result += digits[bytes[i] & 15];
    }
    return result;
}
}  // namespace

bool ServoProbe::start(const std::string& payload, uint32_t now) {
    if (busy_ || payload.size() > 128) return false;
    std::array<std::string, 5> fields;
    std::size_t count = 0, begin = 0;
    while (begin <= payload.size()) {
        if (count == fields.size()) return false;
        const auto end = payload.find(' ', begin);
        fields[count++] = payload.substr(begin, end == std::string::npos ? end : end - begin);
        if (fields[count - 1].empty()) return false;
        if (end == std::string::npos) break;
        begin = end + 1;
    }
    if (count < 3 || fields[0] != "TSP1") return false;
    uint8_t id = 0, address = 0, length = 0;
    if (!decimal_byte(fields[2], id) || id < 1 || id > 6) return false;
    const bool ping = fields[1] == "PING";
    if (ping) {
        if (count != 3) return false;
    } else if (count != 5 || fields[1] != "READ" ||
               !decimal_byte(fields[3], address) || !decimal_byte(fields[4], length) ||
               !allowed_read(address, length)) return false;
    tx_[0] = tx_[1] = 0xFF;
    tx_[2] = id;
    tx_[3] = ping ? 2 : 4;
    tx_[4] = ping ? 1 : 2;
    tx_[5] = address;
    tx_[6] = length;
    tx_size_ = ping ? 6 : 8;
    tx_[tx_size_ - 1] = checksum(tx_ + 2, tx_size_ - 3);
    busy_ = tx_pending_ = true;
    overflow_ = false;
    id_ = id;
    expected_ = length;
    rx_size_ = 0;
    started_ = now;
    return true;
}

bool ServoProbe::take_request(uint8_t* packet, std::size_t capacity, std::size_t& size) {
    if (!tx_pending_ || !packet || capacity < tx_size_) return false;
    size = tx_size_;
    for (std::size_t i = 0; i < size; ++i) packet[i] = tx_[i];
    tx_pending_ = false;
    return true;
}

void ServoProbe::receive(uint8_t byte) {
    if (!busy_ || tx_pending_) return;
    if (rx_size_ < sizeof(rx_)) rx_[rx_size_++] = byte;
    else overflow_ = true;
}

bool ServoProbe::poll(uint32_t now, std::string& response) {
    if (!busy_) return false;
    if (static_cast<uint32_t>(now - started_) >= RESPONSE_MS) {
        cancel();
        response = "TSP1 ERROR TIMEOUT";
        return true;
    }
    if (overflow_ || (rx_size_ >= 4 &&
        (rx_[0] != 0xFF || rx_[1] != 0xFF || rx_[2] != id_ ||
         rx_[3] < 2 || rx_[3] > 17))) {
        cancel();
        response = "TSP1 ERROR BAD_RESPONSE";
        return true;
    }
    if (rx_size_ < 6) return false;
    const std::size_t total = static_cast<std::size_t>(rx_[3]) + 4;
    if (rx_size_ < total) return false;
    const std::size_t data_size = total - 6;
    const uint8_t status = rx_[4];
    if (rx_size_ != total || rx_[total - 1] != checksum(rx_ + 2, total - 3) ||
        (data_size != expected_ && !(status != 0 && data_size == 0))) {
        cancel();
        response = "TSP1 ERROR BAD_RESPONSE";
        return true;
    }
    response = "TSP1 RESULT " + std::to_string(id_) + " " + hex(&status, 1) +
               " " + (data_size ? hex(rx_ + 5, data_size) : "-");
    cancel();
    return true;
}

void ServoProbe::cancel() {
    busy_ = tx_pending_ = overflow_ = false;
    rx_size_ = tx_size_ = 0;
}
}  // namespace tw
