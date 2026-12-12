"""No-I/O-in-this-module adapter for the already-owned navigator callback.

The callback is injected by the listener owner; this bridge only creates a
per-run evidence directory and validates the callback's bounded mission file.
"""
import json
import os
import secrets
import tempfile
import threading
import time
import stat
from pathlib import Path


class SocialNativeBridge:
    def __init__(self, *, run_existing_nav, runs_parent, artifacts_dir=None, clock=time.monotonic):
        if not callable(run_existing_nav):
            raise TypeError('run_existing_nav callback required')
        self.run_existing_nav = run_existing_nav
        self.runs_parent = Path(runs_parent).resolve()
        self.artifacts_dir = Path(artifacts_dir).resolve() if artifacts_dir else None
        self.active = None
        self.clock = clock
        self._lock = threading.Lock()

    @property
    def _stop_marker(self):
        return self.runs_parent / 'stop-unconfirmed.json'

    @property
    def stop_unconfirmed(self):
        return self._stop_marker.exists()

    def _prepare_parent(self):
        if self.runs_parent.exists():
            mode = stat.S_IMODE(self.runs_parent.stat().st_mode)
            if mode != 0o700:
                raise RuntimeError('runs_parent must already be owner-private (0700)')
        else:
            self.runs_parent.mkdir(parents=True, mode=0o700)
            os.chmod(self.runs_parent, 0o700)

    def _mark_unconfirmed(self):
        marker = self._stop_marker
        if marker.exists():
            raise RuntimeError('previous social motion stop is unconfirmed')
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as out:
            json.dump({'state': 'stop_unconfirmed'}, out)

    def _clear_marker(self):
        self._stop_marker.unlink(missing_ok=True)

    def run(self, nav_args, *, appearance, cancel_event=None):
        from face_association import validate_appearance
        appearance = validate_appearance(appearance, now=self.clock())
        with self._lock:
            if self.active is not None:
                raise RuntimeError('social navigation already in flight')
            self._prepare_parent()
            self._mark_unconfirmed()
            run_dir = Path(tempfile.mkdtemp(prefix='run-social-', dir=self.runs_parent))
            os.chmod(run_dir, 0o700)
            cancel_file = run_dir / 'cancel.request'
            appearance_file = run_dir / 'appearance.json'
            fd = os.open(appearance_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as out:
                json.dump(appearance, out)
            args = list(nav_args)
            args.extend(['--social-appearance-file', str(appearance_file)])
            args.extend(['--social-cancel-file', str(cancel_file)])
            self.active = {'run_dir': run_dir, 'cancel_file': cancel_file}
        try:
            if cancel_event is not None and cancel_event.is_set():
                self._clear_marker()
                return {'nav_rc': 4, 'mission': None, 'run_dir': str(run_dir), 'cancel_requested': True,
                        'motion_stopped': True, 'reason': 'cancelled_before_submission'}
            result = self.run_existing_nav(args)
            if not isinstance(result, dict) or type(result.get('nav_rc')) is not int:
                raise ValueError('callback must return nav_rc')
            mission_file = result.get('mission_file')
            mission = self._read_mission(mission_file, run_dir) if mission_file else None
            from social_stop_receipt import read_stop_receipt
            track = args[args.index('--social-track-id') + 1] if '--social-track-id' in args else ''
            stopped = read_stop_receipt(cancel_file, track_id=track, now=self.clock())
            if stopped:
                self._clear_marker()
            return {'nav_rc': result['nav_rc'], 'mission': mission,
                    'run_dir': str(run_dir), 'cancel_requested': cancel_file.exists(),
                    'motion_stopped': stopped}
        finally:
            # Unenrolled appearance is transient tracking data, not durable identity memory.
            appearance_file.unlink(missing_ok=True)
            with self._lock:
                self.active = None

    def _read_mission(self, mission_file, run_dir):
        if not isinstance(mission_file, str) or not os.path.isabs(mission_file):
            raise ValueError('mission_file must be absolute')
        path = Path(mission_file)
        root = self.artifacts_dir or run_dir
        try:
            if path.resolve().parent != root.resolve():
                raise ValueError('mission file outside allowed artifact directory')
        except OSError as exc:
            raise ValueError('mission path unavailable') from exc
        if path.name != 'auto-mission-' + path.name.removeprefix('auto-mission-') or not path.name.startswith('auto-mission-') or path.suffix != '.json':
            raise ValueError('invalid mission filename')
        if not path.is_file() or path.is_symlink():
            raise ValueError('mission file must be a regular non-symlink file')
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError('mission file too large')
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('source') != 'native_navigator':
            raise ValueError('mission source not native_navigator')
        return data

    def cancel(self):
        with self._lock:
            current = self.active
            if current is None:
                return False
            path = current['cancel_file']
            temp = current['run_dir'] / ('.cancel-' + secrets.token_hex(8))
            temp.write_text('cancel\n', encoding='utf-8')
            os.chmod(temp, 0o600)
            os.replace(temp, path)
            return True

