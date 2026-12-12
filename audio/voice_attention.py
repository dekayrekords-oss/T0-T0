"""Addressed-speech turns, outside the conversation model's authority."""
import json
import math
import os
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import threading
import time

from voice_direction import checked_direction

ROOT = Path.home() / 'robot-data/voice-attention'
STAGE = Path('/home/robot/robot-data/auto-drive-stage')


def stop_all_turns(root=ROOT):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = dict(boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                observed_monotonic=time.monotonic())
    with tempfile.NamedTemporaryFile(mode='w', dir=root, delete=False) as f:
        json.dump(data, f)
        path = Path(f.name)
    os.replace(path, root / 'stop-request.json')


def emergency_zero(port='/dev/roomba'):
    """Stop-only fallback after a hung child has been killed and reaped."""
    import serial
    with serial.Serial(port, 115200, timeout=.2, write_timeout=.2, exclusive=True) as raw:
        if raw.write(b'\x91\0\0\0\0') != 5:
            raise RuntimeError('partial emergency zero write')
        time.sleep(.2)
        if raw.write(b'\x80') != 1:
            raise RuntimeError('partial Passive write')
        time.sleep(.05)
    return dict(zero_sent=True, passive_sent=True, physical_stop_confirmed=False)


def engage_wheel_lock(stage):
    path = Path(stage) / 'artifacts/tethered-no-motion.json'
    current = json.loads(path.read_text())
    if current.get('tethered') is True:
        return
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        json.dump(dict(tethered=True, reason='voice_attention_driver_fault', updated_at=time.time()), f)
        f.flush()
        os.fsync(f.fileno())
        temp = Path(f.name)
    os.replace(temp, path)


def plan_turn(receipt, *, addressed, command=None, now=None):
    now = time.monotonic() if now is None else now
    d = checked_direction(receipt, now)
    if addressed is not True or command is not None:
        return dict(allowed=False, reason='not_addressed_chat')
    if not d['ok'] or d['confidence'] < .65:
        return dict(allowed=False, reason='uncertain_direction')
    if now - d['observed_monotonic'] > 6:
        return dict(allowed=False, reason='stale_direction')
    if d['bearing'] == 'center':
        return dict(allowed=False, reason='already_centered')
    angle = receipt.get('azimuth_deg')
    if (type(angle) not in (int, float) or not math.isfinite(angle)
            or not 15 <= abs(angle) <= 90
            or (angle < 0) != (d['bearing'] == 'left')):
        return dict(allowed=False, reason='missing_consistent_angle')
    # Kinect: positive right. The drive controller: positive left.
    turn = round(-max(-45., min(45., angle)), 1)
    return dict(allowed=True, reason='addressed_voice', turn_deg=turn,
                observed_monotonic=d['observed_monotonic'], bearing=d['bearing'])


class VoiceAttention:
    def __init__(self, *, enabled=True, root=ROOT, stage=STAGE,
                 busy=lambda: False, popen=subprocess.Popen, clock=time.monotonic):
        self.enabled, self.root, self.stage = enabled, Path(root), Path(stage)
        self.other_busy, self.popen, self.clock = busy, popen, clock
        self.lock = threading.RLock()
        self.thread = None
        self.proc = None
        self.cancel_event = threading.Event()
        self.last_attempt = float('-inf')
        self.last_receipt = None
        self.cancel_path = None

    def configured(self):
        if not self.enabled:
            return False
        if (self.root / 'fault.json').exists():
            return False
        try:
            raw = (self.root / 'settings.json').read_bytes()
            if len(raw) > 1024:
                return False
            d = json.loads(raw)
            return (type(d) is dict and d.get('version') == 1
                    and d.get('enabled') is True and d.get('head_installed') is False)
        except (OSError, ValueError, TypeError):
            return False

    def allow_idle_roaming(self):
        # Replaces the temporary calibration hold with addressed turning only.
        return not (self.root / 'pause-idle-roaming').exists() and not self.configured()

    @property
    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def _status(self, **data):
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(mode='w', dir=self.root, delete=False) as f:
                p = Path(f.name)
                try:
                    json.dump(dict(sampled_at=time.time(), **data), f, allow_nan=False)
                except BaseException:
                    p.unlink(missing_ok=True)
                    raise
            os.replace(p, self.root / 'status.json')

    def submit(self, receipt, *, addressed, command=None):
        if not self.configured():
            return dict(allowed=False, reason='disabled')
        plan = plan_turn(receipt, addressed=addressed, command=command, now=self.clock())
        if not plan['allowed']:
            return plan
        with self.lock:
            if self.busy or self.other_busy():
                return dict(allowed=False, reason='motion_busy')
            if (self.clock() - self.last_attempt < 10
                    or plan['observed_monotonic'] == self.last_receipt):
                return dict(allowed=False, reason='cooldown_or_replayed_capture')
            self.last_attempt = self.clock()
            self.last_receipt = plan['observed_monotonic']
            self.cancel_event.clear()
            self.thread = threading.Thread(target=self._run, args=(plan,),
                                           name='voice-attention-turn', daemon=True)
            self.thread.start()
        return dict(plan, queued=True)

    def _run(self, plan):
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(prefix='turn-', dir=self.root) as run_dir:
                with self.lock:
                    self.cancel_path = Path(run_dir) / 'cancel'
                if self.cancel_event.is_set():
                    return
                self._status(phase='starting', turn_deg=plan['turn_deg'], head_available=False)
                command = [sys.executable, str(Path(__file__).with_name('voice_turn_driver.py')),
                    '--port', '/dev/roomba', '--turn-deg', str(plan['turn_deg']),
                    '--observed-monotonic', str(plan['observed_monotonic']),
                    '--pose-contract', str(self.stage / 'camera_pose_candidate.json'),
                    '--base-contract', str(self.stage / 'roomba500_base_contract.json'),
                    '--out', str(self.stage / 'artifacts'), '--cancel-file', str(self.cancel_path)]
                with self.lock:
                    if self.cancel_event.is_set():
                        return
                    self.proc = self.popen(command, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        start_new_session=True)
                deadline = self.clock() + 22
                stop_deadline = None
                while True:
                    now = self.clock()
                    if (self.cancel_event.is_set() or now >= deadline) and stop_deadline is None:
                        self.cancel()
                        stop_deadline = now + 1.2
                    if stop_deadline is not None and now >= stop_deadline:
                        fault_path = self.root / 'fault.json'
                        fault_path.write_text(json.dumps(dict(category='driver_timeout', phase='stop_pending')))
                        os.chmod(fault_path, 0o600)
                        try:
                            engage_wheel_lock(self.stage)
                            global_lock = True
                        except Exception:
                            global_lock = False
                        try:
                            os.killpg(self.proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        out, err = self.proc.communicate()
                        try:
                            stopped = emergency_zero()
                        except Exception as exc:
                            stopped = dict(zero_sent=False, category=type(exc).__name__,
                                           physical_stop_confirmed=False)
                        (self.root / 'fault.json').write_text(json.dumps(dict(
                            category='driver_timeout', stop=stopped, global_wheel_lock=global_lock,
                            sampled_at=time.time())))
                        os.chmod(self.root / 'fault.json', 0o600)
                        (self.root / 'pause-idle-roaming').touch(exist_ok=True)
                        self._status(phase='fault', category='driver_timeout', stop=stopped)
                        return
                    try:
                        out, err = self.proc.communicate(timeout=.1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                result = None
                for line in out.splitlines():
                    try:
                        d = json.loads(line)
                        if isinstance(d, dict) and 'status' in d:
                            result = d
                    except ValueError:
                        pass
                if result is None:
                    result = dict(status='error', category='driver_failed', returncode=self.proc.returncode)
                self._status(phase='finished', turn_deg=plan['turn_deg'], result=result, head_available=False)
        except Exception as exc:
            self._status(phase='error', category=type(exc).__name__, head_available=False)
        finally:
            with self.lock:
                self.proc = None
                self.cancel_path = None

    def cancel(self):
        self.cancel_event.set()
        stop_all_turns(self.root)
        with self.lock:
            if self.cancel_path is not None:
                self.cancel_path.touch(exist_ok=True)
            if self.proc is not None:
                try:
                    self.proc.terminate()
                except ProcessLookupError:
                    pass

    def close(self):
        self.cancel()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(3)
