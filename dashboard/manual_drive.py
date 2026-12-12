"""Fail-closed manual-pad API. No serial, ROS, or actuator access.

This UI can cancel an active commissioning owner but cannot start movement.
Request acknowledgement is not a physical stop confirmation.
"""
from stop_channel import request as stop_request

DIRECTIONS = frozenset(('forward', 'reverse', 'left', 'right'))


def status():
    return dict(physical_output_enabled=False, controller_ready=False,
                hardware_stop_available=False, phase='locked',
                software_stop_supported=True, stop_request_accepted=False,
                physical_stop_confirmed=False,
                reason='Driving locked; STOP can cancel an active supervised commissioning test.',
                blockers=['Motor backend and stop watchdog not commissioned',
                          'Live Roomba safety and battery-voltage checks required',
                          'Supervised release/disconnect/bumper/cliff stop tests required'],
                commands_queued=0)


def request(action, data):
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object')
    if action not in ('press', 'release', 'stop'):
        raise ValueError('Unknown manual-pad action')
    expected = {'direction'} if action == 'press' else set()
    if set(data) != expected:
        raise ValueError('Unexpected manual-pad fields')
    if action == 'press' and (not isinstance(data['direction'], str) or
                              data['direction'] not in DIRECTIONS):
        raise ValueError('Unknown direction')
    result = status()
    if action in ('stop', 'release'):
        try:
            response = stop_request('STOP')
            result['stop_request_accepted'] = response['active'] and response['stop_requested']
            result['reason'] = 'STOP accepted by controller; physical stop is not confirmed by this reply.'
        except (OSError, RuntimeError, ValueError):
            result['reason'] = 'No STOP acknowledgement; controller absent or unreachable. Stop state unknown.'
    return result
