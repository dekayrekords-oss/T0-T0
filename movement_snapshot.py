"""Query-only active-profile checks. No mode or nonzero motor commands."""
import struct
import time
from oi_snapshot import decode, require_safe
from stationary_safe import (REQUEST, SIZE, write, LowBattery,
                             LOW_CHARGE_FRACTION, LOW_VOLTAGE_MV)


def query_motion(port, expected_requested):
    if (type(expected_requested) is not tuple or len(expected_requested) != 2 or
            any(type(v) is not int or abs(v) > 50 for v in expected_requested)):
        raise ValueError('Invalid bounded wheel profile')
    started = time.monotonic()
    write(port, REQUEST)
    raw = port.read(SIZE)
    if len(raw) != SIZE:
        raise RuntimeError('Incomplete active snapshot: {} of {}'.format(len(raw), SIZE))
    try:
        state = require_safe(decode(raw[:14]), 2)
        if state['requested'] != expected_requested:
            raise RuntimeError('Active wheel request does not match approved profile')
        voltage, current, temp, charge, capacity, source = struct.unpack('>HhbHHB', raw[14:])
        state.update(voltage_mv=voltage, current_ma=current, temperature_c=temp,
                     charge_mah=charge, capacity_mah=capacity, charging_source=source)
        if source or voltage > 18000 or not 0 <= temp <= 45:
            raise RuntimeError('Active battery or charging state invalid')
        if capacity <= 0 or charge > capacity * 1.2:
            raise RuntimeError('Invalid battery charge estimate')
        if time.monotonic() - started > .1:
            raise RuntimeError('Active safety snapshot exceeded 100 ms')
        if voltage <= LOW_VOLTAGE_MV or charge <= capacity * LOW_CHARGE_FRACTION:
            raise LowBattery('Low battery during movement; stop required', state)
        return state
    except LowBattery:
        raise
    except RuntimeError as error:
        raise RuntimeError('{}; raw={}'.format(error, raw.hex()))
