#!/usr/bin/env python3
"""Build/run local simulations; never opens a hardware port or uploads firmware."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / 'build'

def checked(name, command, env=None):
    result = subprocess.run(command, cwd=ROOT.parent, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (BUILD / (name + '.log')).write_text(result.stdout)
    if result.returncode:
        print('\n'.join(result.stdout.splitlines()[-35:]), file=sys.stderr)
        raise SystemExit('%s failed: %s' % (name, BUILD / (name + '.log')))
    counts = re.findall(r'(?:Ran \d+ tests? in [^\n]+|\d+ (?:firmware core|servo probe|adapter|arm imu) tests passed)', result.stdout)
    print(name + ': PASS' + (' — ' + '; '.join(counts) if counts else ''))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', action='store_true', help='also compile the XIAO image; never flash')
    parser.add_argument('--asan', action='store_true', help='enable host address/undefined sanitizers')
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    compiler = shutil.which('clang++') or shutil.which('g++') or shutil.which('c++')
    if not compiler:
        raise SystemExit('A C++17 host compiler is required.')
    flags = [compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror']
    if args.asan:
        flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
    core = ROOT / 'firmware/src/watchdog_core.cpp'
    common = flags + ['-I' + str(ROOT / 'firmware/include'), str(core)]
    checked('compile-core-tests', common + [str(ROOT / 'firmware/test/test_core.cpp'),
                                           '-o', str(BUILD / 'test-core')])
    checked('firmware-core', [str(BUILD / 'test-core')])
    probe = ROOT / 'firmware/src/servo_probe.cpp'
    imu = ROOT / 'firmware/src/arm_imu.cpp'
    checked('compile-imu-tests', flags + ['-I' + str(ROOT / 'firmware/include'), str(imu),
            str(ROOT / 'firmware/test/test_arm_imu.cpp'), '-o', str(BUILD / 'test-imu')])
    checked('arm-imu', [str(BUILD / 'test-imu')])
    checked('compile-servo-tests', flags + ['-I' + str(ROOT / 'firmware/include'),
            str(probe), str(ROOT / 'firmware/test/test_servo_probe.cpp'),
            '-o', str(BUILD / 'test-servo')])
    checked('servo-probe', [str(BUILD / 'test-servo')])
    checked('compile-adapter-tests', common + [str(probe), str(imu),
            '-I' + str(ROOT / 'firmware/test/fakes'),
            '-DARDUINO_USB_MODE=1', '-DARDUINO_USB_CDC_ON_BOOT=1',
            str(ROOT / 'firmware/test/test_adapter.cpp'), '-o', str(BUILD / 'test-adapter')])
    checked('firmware-adapter', [str(BUILD / 'test-adapter')])
    checked('compile-core-bridge', common + [str(ROOT / 'firmware/test/core_bridge.cpp'),
                                            '-o', str(BUILD / 'core-bridge')])
    env = os.environ.copy()
    env['TOTO_CORE_BRIDGE'] = str(BUILD / 'core-bridge')
    env['PYTHONPATH'] = str(ROOT.parent) + os.pathsep + env.get('PYTHONPATH', '')
    checked('python-client', [sys.executable, '-m', 'unittest', 'discover',
                             '-s', str(ROOT / 'jetson'), '-p', 'test_*.py', '-v'], env)
    checked('interoperability', [sys.executable, '-m', 'unittest', 'discover',
                                '-s', str(ROOT / 'tests'), '-p', 'test_*.py', '-v'], env)
    if args.device:
        checked('firmware-build', [sys.executable, '-m', 'platformio', 'run',
                                   '--project-dir', str(ROOT / 'firmware')], env)
    print('Logs: ' + str(BUILD))

if __name__ == '__main__':
    main()
