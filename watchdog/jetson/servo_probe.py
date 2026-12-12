#!/usr/bin/env python3
"""Read servo diagnostics while leaving the shared watchdog unqualified."""
from __future__ import annotations

import argparse
import json
import time

if __package__:
    from .heartbeat import Client, Health, frame, open_serial, parse_status
else:
    from heartbeat import Client, Health, frame, open_serial, parse_status


class ServoProbe:
    def __init__(self, connection) -> None:
        self.client = Client(connection, Health(None))
        self.status = None
        self.status_at = 0.0
        self.session = None

    def _receive(self) -> list[str]:
        # Client.handle() is deliberately not called. It would answer heartbeats.
        data = self.client.read_batch()
        if data is None:
            raise RuntimeError("USB input exceeded the bounded read budget")
        payloads = []
        for payload in self.client.parser.feed(data):
            status = parse_status(payload)
            if status is not None:
                if self.session is not None and status.session != self.session:
                    raise RuntimeError("ESP32 restarted during commissioning")
                self.session = status.session
                self.status = status
                self.status_at = time.monotonic()
                self._require_off()
            elif payload.startswith("TSP1 "):
                payloads.append(payload)
        return payloads

    def _require_off(self) -> None:
        if self.status is None or time.monotonic() - self.status_at > 2.0:
            raise RuntimeError("fresh watchdog status is unavailable")
        if self.status.mode != "OFF" or self.status.can_arm:
            raise RuntimeError("watchdog must report OFF and ineligible to arm")

    def wait_off(self) -> None:
        deadline = time.monotonic() + 3.0
        while self.status is None and time.monotonic() < deadline:
            self._receive()
        self._require_off()

    def request(self, servo_id: int, address: int | None = None, length: int = 0) -> dict:
        if servo_id not in range(1, 7):
            raise ValueError("servo ID must be 1 through 6")
        allowed = {(0x00, 5), (0x05, 1), (0x37, 1), (0x38, 2)}
        if address is None:
            if length:
                raise ValueError("PING has no data length")
            payload = f"TSP1 PING {servo_id}"
        else:
            if (address, length) not in allowed:
                raise ValueError("unsupported diagnostic register range")
            payload = f"TSP1 READ {servo_id} {address} {length}"
        self._require_off()
        outgoing = frame(payload)
        if self.client.ser.write(outgoing) != len(outgoing):
            raise OSError("short USB diagnostic write")
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            for response in self._receive():
                if response.startswith("TSP1 ERROR "):
                    self._require_off()
                    return {"error": response.removeprefix("TSP1 ERROR ")}
                fields = response.split(" ")
                if len(fields) != 5 or fields[:2] != ["TSP1", "RESULT"]:
                    raise RuntimeError("unexpected servo response")
                if fields[2] != str(servo_id) or len(fields[3]) != 2:
                    raise RuntimeError("servo response identity is inconsistent")
                try:
                    status = int(fields[3], 16)
                    data = b"" if fields[4] == "-" else bytes.fromhex(fields[4])
                except ValueError as exc:
                    raise RuntimeError("invalid servo response bytes") from exc
                if (len(data) != length and not (status != 0 and not data)) or not 0 <= status <= 255:
                    raise RuntimeError("servo response length is inconsistent")
                self._require_off()
                return {"status": status, "data": data.hex().upper()}
        raise TimeoutError("ESP32 diagnostic response timed out")

    def inspect(self, servo_ids: list[int]) -> dict:
        self.wait_off()
        observations = []
        for servo_id in dict.fromkeys(servo_ids):
            row = {"id": servo_id, "ping": self.request(servo_id)}
            if row["ping"].get("status") == 0:
                for name, address, length in (
                    ("identity", 0x00, 5),
                    ("servo_id", 0x05, 1),
                    ("write_lock", 0x37, 1),
                    ("position", 0x38, 2),
                ):
                    row[name] = self.request(servo_id, address, length)
            observations.append(row)
        self._require_off()
        return {
            "relay_output_command": self.status.mode,
            "can_arm": self.status.can_arm,
            "physical_contacts_verified": False,
            "servos": observations,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="explicit Espressif USB device path")
    parser.add_argument("--ids", type=int, choices=range(1, 7), nargs="+", default=[2, 3, 4, 6])
    args = parser.parse_args()
    connection = open_serial(args.port)
    try:
        print(json.dumps(ServoProbe(connection).inspect(args.ids), indent=2))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
