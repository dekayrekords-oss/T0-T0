"""Compatibility entry point for the single-owner movement tester.

The former shared-fd forked stop implementation is retired. No tty is opened
or written by this wrapper or its parent process.
"""
import argparse
import json
from commission_movement import run


def test_forward(preflight_only=False):
    return run(direction='forward', duration_ms=300, battery_only=preflight_only)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supervised-forward-test', action='store_true', required=True)
    parser.add_argument('--preflight-only', action='store_true')
    args = parser.parse_args()
    result = test_forward(args.preflight_only)
    print(json.dumps(result, allow_nan=False))
    if result.get('error'):
        raise SystemExit(1)
