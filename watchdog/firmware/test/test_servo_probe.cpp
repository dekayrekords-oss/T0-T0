#include "servo_probe.h"
#include <cassert>
#include <iostream>
#include <vector>

namespace {
using Bytes = std::vector<uint8_t>;
Bytes request(tw::ServoProbe& probe, const std::string& command, uint32_t now = 0) {
    assert(probe.start(command, now));
    uint8_t packet[8];
    std::size_t size = 0;
    assert(probe.take_request(packet, sizeof(packet), size));
    assert(!probe.take_request(packet, sizeof(packet), size));
    return Bytes(packet, packet + size);
}
Bytes reply(uint8_t id, uint8_t status = 0, Bytes data = {}) {
    Bytes result{255, 255, id, static_cast<uint8_t>(data.size() + 2), status};
    result.insert(result.end(), data.begin(), data.end());
    uint8_t sum = 0;
    for (std::size_t i = 2; i < result.size(); ++i) sum = static_cast<uint8_t>(sum + result[i]);
    result.push_back(static_cast<uint8_t>(~sum));
    return result;
}
std::string finish(tw::ServoProbe& probe, const Bytes& bytes, uint32_t now = 1) {
    for (uint8_t byte : bytes) probe.receive(byte);
    std::string response;
    assert(probe.poll(now, response));
    assert(!probe.busy());
    assert(!probe.poll(now, response));
    return response;
}
void packet_bytes_and_decimal_registers() {
    tw::ServoProbe p;
    assert(request(p, "TSP1 PING 2") == Bytes({255,255,2,2,1,250}));
    assert(finish(p, reply(2)) == "TSP1 RESULT 2 00 -");
    assert(request(p, "TSP1 READ 4 56 2") == Bytes({255,255,4,4,2,56,2,187}));
    assert(finish(p, reply(4, 0, {0xAB,0xCD})) == "TSP1 RESULT 4 00 ABCD");
    assert(request(p, "TSP1 READ 3 55 1") == Bytes({255,255,3,4,2,55,1,190}));
    assert(finish(p, reply(3, 0, {1})) == "TSP1 RESULT 3 00 01");
}
void rejects_write_commands_and_malformed_fields() {
    tw::ServoProbe p;
    for (const auto* command : {"TSP1 PING 254", "TSP1 PING 0", "TSP1 PING 2 extra",
          "TSP1 READ 2 42 2", "TSP1 WRITE 2 5 1", "TSP1 READ 2 5 2",
          "TSP1 READ 2 0 6", "TSP1 READ 2 56 16", "TSP1 READ 2 38 02",
          "TSP1 READ 2 56 0", "TSP1 PING +2", "TSP1  PING 2", "TSP1 PING 2 ",
          "TSP1 READ 2 55 1 extra", "TSP1 READ 2 0x37 1", "TSP1 READ 2 256 1"}) {
        assert(!p.start(command, 0));
        assert(!p.busy());
    }
}
void timeout_cancel_and_rollover() {
    tw::ServoProbe p;
    request(p, "TSP1 PING 2", 0xFFFFFFF0u);
    assert(!p.start("TSP1 PING 3", 0));
    std::string response;
    assert(!p.poll(0x3Fu, response));
    assert(p.poll(0x40u, response));
    assert(response == "TSP1 ERROR TIMEOUT");
    request(p, "TSP1 PING 3");
    p.cancel();
    for (auto byte : reply(3)) p.receive(byte);
    assert(!p.poll(1, response));
    assert(!p.busy());
}
void validates_reply_checksum_id_and_length() {
    tw::ServoProbe p;
    auto corrupt = reply(2); corrupt.back() ^= 1;
    request(p, "TSP1 PING 2");
    assert(finish(p, corrupt) == "TSP1 ERROR BAD_RESPONSE");
    request(p, "TSP1 PING 2");
    assert(finish(p, reply(3)) == "TSP1 ERROR BAD_RESPONSE");
    request(p, "TSP1 READ 2 5 1");
    assert(finish(p, reply(2)) == "TSP1 ERROR BAD_RESPONSE");
    request(p, "TSP1 READ 2 5 1");
    assert(finish(p, reply(2, 0, {2,3})) == "TSP1 ERROR BAD_RESPONSE");
    request(p, "TSP1 READ 2 5 1");
    assert(finish(p, reply(2, 0x20)) == "TSP1 RESULT 2 20 -");
}
void bounded_receive_and_partial_packet() {
    tw::ServoProbe p;
    request(p, "TSP1 PING 2");
    for (unsigned i = 0; i < 1000; ++i) p.receive(255);
    std::string response;
    assert(p.poll(1, response));
    assert(response == "TSP1 ERROR BAD_RESPONSE");
    request(p, "TSP1 PING 2");
    auto bytes = reply(2);
    for (std::size_t i = 0; i < 5; ++i) p.receive(bytes[i]);
    assert(!p.poll(1, response));
    p.receive(bytes.back());
    assert(p.poll(2, response));
    assert(response == "TSP1 RESULT 2 00 -");
}
}  // namespace
int main() {
    packet_bytes_and_decimal_registers();
    rejects_write_commands_and_malformed_fields();
    timeout_cancel_and_rollover();
    validates_reply_checksum_id_and_length();
    bounded_receive_and_partial_packet();
    std::cout << "5 servo probe tests passed\n";
}
