# Toto watchdog firmware

Portable safety core for XIAO ESP32-S3, plus a read-only servo packet engine. GPIO4/D3 is an active-high relay output, and GPIO6/D5 is an active-low momentary arm input with `INPUT_PULLUP`. Boot and every fault force relay LOW; a held button cannot arm until a release and fresh press after the 2 s USB health qualification. Confirmed USB absence faults after a 25 ms false-sample debounce; host death or port closure independently expires the 1 s nonce lease.

`src/arm_imu.cpp` adds a nonblocking LSM6DSOX reader on GPIO1 SDA/GPIO2 SCL. The adapter owns I2C port 0 exclusively, runs it at 50 kHz, and uses one HAL operation per poll with a 10 ms bus-command timeout. Relay checks bracket polling; the task watchdog remains active. Cached `TSI1` samples are emitted at up to 10 Hz below safety output priority. Sensor faults mark samples stale and retry configuration after 500 ms. `TSP1 BUS` reports cached error/timing counters only while OFF/ineligible. No camera is initialized in this production image.

Host test (no toolchain download):

```sh
cd /opt/development/Documents/ChatGPT/toto/watchdog/firmware
c++ -std=c++17 -Wall -Wextra -Werror -Iinclude src/watchdog_core.cpp test/test_core.cpp -o /tmp/toto-watchdog-test && /tmp/toto-watchdog-test
```

Device build, once PlatformIO is installed:

```sh
pio run -d /opt/development/Documents/ChatGPT/toto/watchdog/firmware -e seeed_xiao_esp32s3
```

`src/main.cpp` initializes relay output LOW before Serial, never uses `while (!Serial)`, sets a zero USB transmit timeout, services output only when `availableForWrite()` permits, and subscribes the loop task to a one-second, panic-enabled ESP task watchdog. Arduino 2.x uses `esp_task_wdt_init(timeout, true)`; the config-struct API is guarded for IDF 5. The validated device target is the pinned Arduino 2.0.17 / IDF 4.4.7 build; the compatibility branch is not a claim of separate Arduino 3.x validation. See the parent README for local validation, wiring, explicit-port flashing, stationary acceptance, and deployment boundaries.

`src/servo_probe.cpp` has no hardware dependency. It constructs only addressed PING/READ packets and validates response ID, length, and checksum. The adapter uses UART1 at 1 Mbps on GPIO43 TX / GPIO44 RX, with at most 32 received UART bytes per loop and an 80 ms transaction deadline. Diagnostic work is cancelled when USB disconnects, input overflows, the watchdog faults, or the relay is armed/eligible. Diagnostic traffic never renews the heartbeat lease. No servo write or movement command is implemented.

The parent test runner also compiles portable packet tests and the actual adapter against fake USB/UART/GPIO. Sanitizers check length-bounded CRC parsing, and the adapter tests cover IO budgets, arming gates, cancellation, and heartbeat expiry during a UART flood. These are simulations; electrical qualification remains separate.
