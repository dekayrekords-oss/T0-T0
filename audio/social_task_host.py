"""Single-worker bridge from person greetings to the existing navigator.

The injected callbacks belong to the navigator owner. This module never opens
devices, launches a process, sends a command, or speaks by itself.
"""
import threading
import time
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DASH = os.path.join(_ROOT, 'dashboard')
if _DASH not in sys.path:
    sys.path.insert(0, _DASH)

try:
    from dashboard.person_greeting import PersonGreeting
except ImportError:
    from person_greeting import PersonGreeting


class SocialTaskHost:
    def __init__(self, memory, *, run_nav, stop_nav, clock=time.monotonic, face_memory=None,
                 initial_motion_unconfirmed=False):
        if not callable(run_nav) or not callable(stop_nav):
            raise TypeError('run_nav and stop_nav callbacks are required')
        self.greeting = PersonGreeting(memory, face_memory=face_memory)
        self.run_nav, self.stop_nav, self.clock = run_nav, stop_nav, clock
        self._lock = threading.Lock()
        self._worker = None
        self._result = None
        self._generation = 0
        self._track = None
        self._cancel_event = None
        self._motion_unconfirmed = bool(initial_motion_unconfirmed)

    @property
    def motion_pending(self):
        """True until the owned navigator callback has actually returned."""
        with self._lock:
            return self._worker is not None and self._worker.is_alive()

    @property
    def movement_blocked(self):
        with self._lock:
            return self._motion_unconfirmed or (self._worker is not None and self._worker.is_alive())

    def observe(self, face, *, now=None, busy=False, quiet=False, features=None):
        now = self.clock() if now is None else now
        stop_needed = False
        with self._lock:
            result = self.greeting.observe(face, now=now, busy=busy, quiet=quiet, features=features)
            if result.get('action') == 'approach_person' and self._motion_unconfirmed:
                return self.greeting.cancel('previous_stop_unconfirmed')
            if result.get('action') == 'approach_person' and (self._worker is None or not self._worker.is_alive()):
                appearance = result.get('appearance')
                if not isinstance(appearance, dict):
                    return self.greeting.cancel('missing_face_association')
                self._track = result['track_id']
                generation = self._generation
                args = tuple(result['navigator_args'])
                self._cancel_event = threading.Event()
                self._motion_unconfirmed = True
                self._worker = threading.Thread(target=self._run, args=(generation, args, appearance, self._cancel_event), daemon=True)
                self._worker.start()
            stop_needed = result.get('action') == 'cancel_approach' and self._worker is not None and self._worker.is_alive()
            if stop_needed:
                self._cancel_event.set()
        if stop_needed:
            self.stop_nav()
        return result

    def _run(self, generation, args, appearance, cancel_event):
        try:
            result = self.run_nav(args, appearance=appearance, cancel_event=cancel_event)
        except Exception as exc:  # callback failures become an inspectable result
            result = {'rc': 1, 'error': type(exc).__name__}
        with self._lock:
            if isinstance(result, dict) and result.get('motion_stopped') is True:
                self._motion_unconfirmed = False
            if generation == self._generation:
                self._result = result

    def poll(self, *, now=None):
        now = self.clock() if now is None else now
        with self._lock:
            result = self._result
            if result is None:
                if self._worker is not None and not self._worker.is_alive():
                    self._worker = None
                return {'action': 'none', 'reason': 'approach_running'}
            self._result = None
            self._worker = None
            if not isinstance(result, dict) or result.get('nav_rc') != 0 or result.get('motion_stopped') is not True:
                return self.greeting.cancel('navigation_failed')
            mission = result.get('mission')
            if not isinstance(mission, dict):
                return self.greeting.cancel('missing_mission_result')
            target = mission.get('social_target')
            if (mission.get('stop_reason') != 'social_arrived' or
                    mission.get('source') != 'native_navigator' or
                    not isinstance(target, dict) or target.get('track_id') != self._track or
                    not isinstance(target.get('observed_at'), (int, float))):
                return self.greeting.cancel('approach_not_verified')
            verified = dict(mission, stop_reason='social_arrived', track_id=target['track_id'],
                            distance_m=target.get('dist_m'), observed_at=target['observed_at'],
                            motion_stopped=mission.get('motion_stopped') is True)
            return self.greeting.arrived(verified, now=now)

    def reply(self, text, *, now=None, attributed=False):
        now = self.clock() if now is None else now
        with self._lock:
            return self.greeting.reply(text, now=now, attributed=attributed)

    def cancel(self, reason='cancelled'):
        stop_needed = False
        with self._lock:
            self._generation += 1
            stop_needed = self._worker is not None and self._worker.is_alive()
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._result = None
            result = self.greeting.cancel(reason)
        if stop_needed:
            self.stop_nav()
        return result

    def close(self, timeout_s=6.0):
        self.cancel('listener_shutdown')
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join(timeout_s)
        return not self.movement_blocked

