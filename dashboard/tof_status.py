"""Fail-closed ToF display snapshot; stale cells are unknown, never clear."""
import json
import math
import os
from pathlib import Path
import time

SERIALS = ('E66554A14B174023', 'E66554A14B623A23')
REAR_SERIAL = 'E66554A14B7D2323'
VALID_LABELS = ('robot_left', 'robot_right', 'robot_rear')


def load(directory=None, now=None, boot_id=None):
    directory = Path(directory or os.environ.get('TOTO_LOG_DIR', '/logs'))
    now = time.monotonic() if now is None else now
    if boot_id is None:
        try:
            boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        except OSError:
            boot_id = ''
    boards = list(enumerate(SERIALS, 1))
    if (directory / 'tof-3.json').exists():
        boards.append((3, REAR_SERIAL))
    result = []
    for board, serial in boards:
        item = dict(board=str(board), usb_serial=serial, fresh=False,
                    connected=False, grid_mm=None, usable_cells=0, unknown_cells=64,
                    navigation_enabled=False, orientation_verified=False,
                    observed_mount_label=None, location_identified=False,
                    mount_evidence=None,
                    reason='No valid ToF telemetry')
        try:
            with (directory/('tof-'+str(board)+'.json')).open() as source:
                text = source.read(8193)
            if len(text) > 8192:
                raise ValueError('Oversized telemetry')
            data = json.loads(text)
            age = now-float(data['sampled_monotonic'])
            if (data['usb_serial'] != serial or data['board'] != str(board) or
                    not boot_id or data['boot_id'] != boot_id or
                    not math.isfinite(age) or age < 0):
                raise ValueError('Identity or clock mismatch')
            grid = data.get('grid_mm')
            if grid is not None and (not isinstance(grid, list) or len(grid) != 8 or
                    any(not isinstance(row, list) or len(row) != 8 or
                        any(v is not None and (type(v) is not int or not 20 <= v <= 3500)
                            for v in row) for row in grid)):
                raise ValueError('Invalid grid')
            fresh = data.get('connected') is True and age < 1 and grid is not None
            usable = sum(v is not None for row in grid for v in row) if fresh else 0
            item.update(fresh=fresh, connected=data.get('connected') is True,
                age_s=round(age, 2), grid_mm=grid if fresh else None,
                usable_cells=usable, unknown_cells=64-usable,
                grids=data.get('grids'), errors=data.get('errors'),
                connections=data.get('connections'), usb_path=data.get('usb_path'),
                observed_mount_label=(data.get('observed_mount_label')
                    if data.get('observed_mount_label') in VALID_LABELS
                    and data.get('location_identified') is True else None),
                location_identified=(data.get('observed_mount_label') in VALID_LABELS
                    and data.get('location_identified') is True),
                mount_evidence=data.get('mount_evidence'),
                reason=data.get('reason') if fresh else 'Stale, disconnected or incomplete ToF data')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        result.append(item)
    labels = [item['observed_mount_label'] for item in result if item['location_identified']]
    if len(labels) != len(set(labels)):
        for item in result:
            item.update(observed_mount_label=None, location_identified=False, mount_evidence=None)
    return result
