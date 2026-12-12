// Host-only bridge for Python/C++ interoperability tests. No GPIO or USB access.
#include "watchdog_core.h"
#include <iostream>
#include <memory>
#include <sstream>
#include <string>

static uint64_t nonce_counter = 0x1000;
static uint64_t nonce() { return ++nonce_counter; }
static std::string quote(const std::string& text) {
    std::string out = "\"";
    for (char c : text) {
        if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\\' || c == '\"') { out += '\\'; out += c; }
        else out += c;
    }
    return out + "\"";
}
int main() {
    auto core = std::unique_ptr<tw::Core>(new tw::Core(0x1122334455667788ULL, nonce));
    core->boot(0, false);
    std::string command;
    while (std::getline(std::cin, command)) {
        std::istringstream input(command);
        char op;
        uint32_t now;
        if (!(input >> op >> now)) return 2;
        if (op == 'T') {
            int connected, pressed;
            if (!(input >> connected >> pressed)) return 2;
            core->tick(now, connected != 0, pressed != 0);
        } else if (op == 'R') {
            std::string packet;
            std::getline(input >> std::ws, packet);
            packet += '\n';
            core->receive(packet.data(), packet.size(), now);
        } else if (op == 'F') {
            core->overflow(now);
        } else if (op == 'W') {
            core->watchdog_failure(now);
        } else if (op == 'B') {
            int held;
            uint64_t session;
            if (!(input >> held >> std::hex >> session)) return 2;
            core.reset(new tw::Core(session, nonce));
            core->boot(now, held != 0);
        } else return 2;
        auto output = core->take_output();
        std::cout << "{\"relay\":" << (core->relay_on() ? "true" : "false")
                  << ",\"can_arm\":" << (core->can_arm() ? "true" : "false")
                  << ",\"line\":" << quote(output.line) << "}" << std::endl;
    }
}
