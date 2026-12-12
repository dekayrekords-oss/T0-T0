#!/usr/bin/env python3
"""One guarded in-place voice turn; no patrol, approach, recovery, or head output."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import socket
import struct
import sys
import threading
import tempfile
import time

STAGE = Path(os.environ.get('TOTO_VOICE_TURN_STAGE', '/home/robot/robot-data/auto-drive-stage'))
sys.path.insert(0, str(STAGE))
sys.path.append('/home/robot/robot-setup/dashboard')
import live_sensor_autonomous_step as step
import toto_autonomous_navigator as nav
from stop_channel import StopServer, DEFAULT_ENDPOINT

MAX_DEG, SPEED = 45., 75
ROOT = Path.home() / 'robot-data/voice-attention'


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def _validate_turn(value):
    if not _finite(value) or not 5 <= abs(value) <= MAX_DEG:
        raise step.Refused('turn must have finite signed magnitude 5..45 degrees')
    return float(value)


def _fresh_voice(stamp, clock=time.monotonic):
    if not _finite(stamp) or not 0 <= clock() - stamp <= 8:
        raise step.Refused('voice direction expired before movement')


def jload(path):
    with open(path) as stream:
        return json.load(stream)


def record_heading(path, boot, turn):
    path = Path(path)
    before = path.read_bytes()
    data = json.loads(before)
    if data.get('boot_id') != boot or not _finite(data.get('yaw_rad')) or not _finite(turn):
        raise step.Refused('map heading cannot be updated from this boot')
    yaw = (data['yaw_rad'] + math.radians(turn) + math.pi) % (2 * math.pi) - math.pi
    data['yaw_rad'] = yaw
    poses = data.setdefault('poses', [])
    poses.append(dict(segment=len(poses), x_m=data['x_m'], y_m=data['y_m'],
                      yaw_deg=round(math.degrees(yaw), 2), mode='VOICE_TURN'))
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        json.dump(data, f)
        temp = Path(f.name)
    try:
        if path.read_bytes() != before:
            raise step.Refused('map changed during voice-turn heading update')
        os.chmod(temp, path.stat().st_mode & 0o777)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class _SensorWorker:
    """The ROS node is constructed, used and closed in its own single thread."""
    def __init__(self, factory, pose, boot, read_tofs, *, clock=time.monotonic):
        self.factory, self.pose, self.boot = factory, pose, boot
        self.read_tofs, self.clock = read_tofs, clock
        self.lock = threading.Lock()
        self.ready, self.done = threading.Event(), threading.Event()
        self.latest, self.error = None, None
        self.thread = threading.Thread(target=self._run, name='voice-turn-sensors', daemon=True)
        self.thread.start()

    def _run(self):
        stream = None
        try:
            stream = self.factory()
            first = True
            while not self.done.is_set():
                scan, depths, _ = stream.capture_fresh(timeout_s=2. if first else .45)
                first = False
                lidar = step.check_lidar_clearance(scan, min_clear_m=.40)
                tofs = step.check_tofs(self.read_tofs(), self.clock())
                geometry = nav.analyze_directional_floor_and_depth(depths, self.pose, self.boot)
                snap = dict(lidar=lidar, tofs=tofs, geometry=geometry, monotonic=self.clock())
                with self.lock:
                    self.latest = snap
                self.ready.set()
        except BaseException as exc:
            with self.lock:
                self.error = exc
                self.latest = None
            self.ready.set()
        finally:
            if stream is not None:
                stream.close()

    def read(self):
        with self.lock:
            snap, error = self.latest, self.error
        if error is not None:
            raise step.Refused('sensor validation failed: ' + str(error))
        if snap is None or not 0 <= self.clock() - snap['monotonic'] <= .6:
            raise step.Refused('live sensor evidence is stale')
        return snap

    def close(self):
        self.done.set()
        self.thread.join(3)


class _StrictRun(step.AutonomousStepRun):
    def _sample(self):
        result = super()._sample()
        if not hasattr(self, '_initial_sample'):
            self._initial_sample = result[0]
        self._check_native(result[0].get('native'), 'every sample before wake/motion')
        return result


class _TurnPort:
    """The sole serial owner's output boundary admits only a bounded pure turn."""
    def __init__(self, raw, check, stamp, clock, turn_deg):
        self.raw, self.check, self.stamp, self.clock = raw, check, stamp, clock
        self.turn_deg = _validate_turn(turn_deg)
        self.started = False

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def write(self, packet):
        if not isinstance(packet, (bytes, bytearray)) or not packet:
            raise step.Refused('invalid serial packet')
        if packet[0] not in (128, 131, 145, 149):
            raise step.Refused('voice turn prohibits this serial opcode')
        if packet[0] in (128, 131) and len(packet) != 1:
            raise step.Refused('appended serial commands are prohibited')
        if packet[0] == 149 and packet != step.QUERY:
            raise step.Refused('only the exact native sensor query is permitted')
        if packet[0] == 145:
            if len(packet) != 5:
                raise step.Refused('invalid drive packet')
            right, left = struct.unpack('>hh', packet[1:])
            if right or left:
                if right != -left or max(abs(right), abs(left)) > SPEED:
                    raise step.Refused('voice turn prohibits translation or excess speed')
                if (right > 0) != (self.turn_deg > 0):
                    raise step.Refused('wheel polarity disagrees with requested direction')
                self.check()
                if not self.started:
                    _fresh_voice(self.stamp, self.clock)
                    self.started = True
        return self.raw.write(packet)


def run_voice_turn(args, *, open_port=step.open_exclusive, sensor_factory=None,
                   worker_factory=_SensorWorker, server_factory=StopServer,
                   runner_factory=_StrictRun, read_json=jload, read_tofs=None,
                   read_boot=None, get_host=socket.gethostname, read_fault=step.read_pinned_fault,
                   exists=os.path.exists, clock=time.monotonic, wall=time.time,
                   sleep=time.sleep, interrupted=None, update_heading=record_heading):
    turn = _validate_turn(args.turn_deg)
    _fresh_voice(args.observed_monotonic, clock)
    read_boot = read_boot or (lambda: Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    read_tofs = read_tofs or (lambda: [read_json(Path(step.TOF_DIR) / ('tof-%d.json' % i)) for i in (1, 2)])
    interrupted = interrupted or threading.Event()
    pose, base = read_json(args.pose_contract), read_json(args.base_contract)
    boot = pose['boot']
    def check_inhibits():
        if exists(ROOT / 'fault.json'):
            raise step.Refused('voice-attention movement fault requires operator recovery')
        if interrupted.is_set() or (args.cancel_file and exists(args.cancel_file)):
            raise step.Stopped('voice turn cancelled')
        stop_path = ROOT / 'stop-request.json'
        if exists(stop_path):
            request = read_json(stop_path)
            if (request.get('boot_id') == boot and
                    request.get('observed_monotonic', float('-inf')) >= args.observed_monotonic):
                raise step.Stopped('STOP requested after this voice capture')
        tether = read_json(Path(args.out) / 'tethered-no-motion.json')
        if type(tether) is not dict or tether.get('tethered') is not False:
            raise step.Refused('wheel lock is on or its state is invalid')
        # Bind comparison time to the receipt we actually read. The sensor worker
        # can delay this thread after a wall() argument is evaluated.
        health = read_json(step.POWER_HEALTH)
        health_read_at = wall()
        def snapshot_json(path):
            return health if str(path) == step.POWER_HEALTH else read_json(path)
        step.preflight(expected_boot=boot, read_boot=read_boot, get_host=get_host,
            read_fault=read_fault, exists=exists, read_json=snapshot_json, now=health_read_at)
        return step.check_power_health(health, wall())
    check_inhibits()
    server = worker = raw = runner = guarded = None
    heading_recorded = heading_attempted = False
    try:
        endpoint = Path(args.stop_socket)
        endpoint.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        server = server_factory(endpoint=str(endpoint))
        worker = worker_factory(sensor_factory or nav.LiveRosSensorStream, pose, boot, read_tofs, clock=clock)
        if not worker.ready.wait(3):
            raise step.Refused('sensor startup timed out')
        snap = worker.read()
        def check():
            if server.poll():
                raise step.Stopped('manual STOP requested')
            voltage = check_inhibits()
            worker.read()
            step.check_tofs(read_tofs(), clock())
            return voltage
        check()
        _fresh_voice(args.observed_monotonic, clock)
        if args.check_only:
            return dict(status='ok', category='check-only', turn_deg=turn)
        raw = open_port(args.port)
        guarded = _TurnPort(raw, check, args.observed_monotonic, clock, turn)
        policy = step.make_evidence_policy(boot, snap['geometry']['pose_artifact_sha256'],
            hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest())
        runner = runner_factory(guarded, base_contract=base, policy=policy,
            target_m=0., turn_deg=turn, speed_mm_s=SPEED, keep_safe=False,
            already_safe=False, allow_dark_floor=False, clock=clock, wall=wall, sleep=sleep,
            fault_check=lambda phase: check(), read_m18=lambda now: check())
        result = runner.run()
        heading_attempted = True
        update_heading(Path(args.out) / 'persistent-house-map.json', boot,
                       result['estimated_turn_deg'])
        heading_recorded = True
        return dict(status='ok', category='turn-complete', turn_deg=turn,
                    estimated_turn_deg=result.get('estimated_turn_deg'),
                    pipeline_cycles=result.get('pipeline_cycles'))
    finally:
        cleanup_error = None
        if raw is not None:
            try:
                raw.write(step.drive_direct_bytes(0, 0))
                sleep(.2)
                if guarded is not None and guarded.started and not heading_recorded:
                    try:
                        if heading_attempted:
                            raise step.Refused('completed turn heading update failed')
                        initial = runner._initial_sample
                        raw.write(step.QUERY)
                        end = step.parse_sensor_frame(raw.read(step.FRAME_LEN))
                        dl = abs(step.encoder_delta(initial['enc_left'], end['enc_left']))
                        dr = abs(step.encoder_delta(initial['enc_right'], end['enc_right']))
                        actual = math.degrees((dl + dr) * runner.mm_per_tick / 1000. / runner.sep_m)
                        if not _finite(actual) or actual > 90:
                            raise step.Refused('partial turn odometry invalid')
                        update_heading(Path(args.out) / 'persistent-house-map.json', boot,
                                       math.copysign(actual, turn))
                    except BaseException as exc:
                        ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
                        fault = ROOT / 'fault.json'
                        fault.write_text(json.dumps(dict(category='heading_update_failed',
                                                         sampled_at=wall())))
                        os.chmod(fault, 0o600)
                        cleanup_error = exc
                raw.write(bytes([step.START]))
            except BaseException as exc:
                cleanup_error = exc
            finally:
                try:
                    raw.close()
                except BaseException as exc:
                    cleanup_error = cleanup_error or exc
        if worker is not None:
            try:
                worker.close()
            except BaseException as exc:
                cleanup_error = cleanup_error or exc
        if server is not None:
            try:
                server.close()
            except BaseException as exc:
                cleanup_error = cleanup_error or exc
        if cleanup_error is not None:
            ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
            fault = ROOT / 'fault.json'
            if not fault.exists():
                fault.write_text(json.dumps(dict(category='turn_cleanup_failed', sampled_at=wall())))
                os.chmod(fault, 0o600)
            raise step.Refused('turn cleanup failed: ' + str(cleanup_error))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--turn-deg', type=float, required=True)
    parser.add_argument('--observed-monotonic', type=float, required=True)
    parser.add_argument('--pose-contract', required=True)
    parser.add_argument('--base-contract', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--cancel-file')
    parser.add_argument('--stop-socket', default=DEFAULT_ENDPOINT)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args(argv)
    interrupted = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *unused: interrupted.set())
    try:
        result = run_voice_turn(args, interrupted=interrupted)
    except BaseException as exc:
        result = dict(status='refused', category=type(exc).__name__, error=str(exc)[:400])
    print(json.dumps(result, allow_nan=False), flush=True)
    return 0 if result['status'] == 'ok' else 2


if __name__ == '__main__':
    raise SystemExit(main())
