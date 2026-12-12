"""Bounded recurring, read-only household health observation.

This module owns no network/server lifecycle.  It creates trusted collectors
only on the first explicit ``cycle``/``start`` and publishes observations to a
same-process :class:`HealthContext`.  A loop is deliberately latest-only and
fail-closed: no control, notification, battery, or raw provider data enters
the context.
"""
from __future__ import annotations

import threading
import time
import re

from house_health_context import HealthContext
from house_ha import HomeAssistantProbe, configuration
from house_monitor import HouseholdMonitor, MAX_NS
from house_native import NativeHealthCollector


_ADMISSION_NS = 10_000_000_000
_JOIN_SECONDS = 3.0


def _bool(value):
    return type(value) is bool


def _clock_value(clock):
    try:
        value = clock()
    except Exception:
        raise RuntimeError("clock failure") from None
    if type(value) is not int or not 0 <= value <= MAX_NS:
        raise RuntimeError("clock failure")
    return value


def _validate_maps(services, containers, include_ha):
    if type(services) is not dict or type(containers) is not dict or not _bool(include_ha):
        raise ValueError("invalid configuration")
    if set(services) & set(containers) or len(set(services) | set(containers)) > 128:
        raise ValueError("invalid target allowlist")
    labels = list(services) + list(containers)
    if include_ha:
        labels.append("HA")
    if len(set(labels)) != len(labels):
        raise ValueError("duplicate target")
    if not labels:
        raise ValueError("invalid target allowlist")
    for name in labels:
        if type(name) is not str or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name) is None:
            raise ValueError("invalid target allowlist")
    for unit in services.values():
        if type(unit) is not str or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@-]{0,119}\.service', unit) is None:
            raise ValueError("invalid service")
    for cid in containers.values():
        if type(cid) is not str or re.fullmatch(r'[0-9a-fA-F]{64}', cid) is None:
            raise ValueError("invalid container id")


class HouseHealthLoop:
    """A single-owner, interruptible recurring health sampler."""

    def __init__(self, services, containers, *, include_ha=False,
                 interval_seconds=60, clock=time.monotonic_ns,
                 native_factory=NativeHealthCollector,
                 ha_factory=HomeAssistantProbe, ha_config=configuration):
        _validate_maps(services, containers, include_ha)
        if type(interval_seconds) is not int or not 30 <= interval_seconds <= 300:
            raise ValueError("invalid interval")
        if not callable(clock) or not callable(native_factory) or not callable(ha_factory):
            raise ValueError("invalid factory")
        if not callable(ha_config):
            raise ValueError("invalid configuration factory")
        self.services = dict(services)
        self.containers = dict(containers)
        self.include_ha = include_ha
        self.interval_seconds = interval_seconds
        self.clock = clock
        self.native_factory = native_factory
        self.ha_factory = ha_factory
        self.ha_config = ha_config
        targets = dict.fromkeys(self.services, "service")
        targets.update(dict.fromkeys(self.containers, "container"))
        if include_ha:
            targets["HA"] = "home_assistant"
        self.context = HealthContext(HouseholdMonitor(targets))
        self._targets = tuple(targets)
        self._cursor = 0
        self._native = None
        self._ha = None
        self._lock = threading.RLock()
        self._cycle_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._closed = False
        self._terminal = False
        self._last_now = None

    @property
    def terminal(self):
        with self._lock:
            return self._terminal

    def _invalidate(self):
        with self._lock:
            self._terminal = True
            self.context.invalidate()

    def _now(self):
        value = _clock_value(self.clock)
        with self._lock:
            if self._last_now is not None and value < self._last_now:
                self._terminal = True
                self.context.invalidate()
                raise RuntimeError("clock failure")
            self._last_now = value
        return value

    def _collector(self):
        if self._native is None and (self.services or self.containers):
            self._native = self.native_factory(self.services, self.containers, clock=self.clock)
        if self._ha is None and self.include_ha:
            self._ha = self.ha_factory(self.ha_config(), clock=self.clock)

    def _observe(self, value, expected_name):
        if type(value) is not dict or value.get('name') != expected_name:
            raise ValueError("invalid observation")
        with self._lock:
            if self._closed or self._terminal:
                raise RuntimeError("loop closed")
        self.context.observe_current(value, clock=self.clock)

    def cycle(self):
        """Run at most one bounded round-robin admission pass synchronously."""
        if not self._cycle_lock.acquire(blocking=False):
            return None
        try:
            with self._lock:
                if self._closed or self._terminal:
                    raise RuntimeError("loop closed")
            started = self._now()
            self._collector()
            count = len(self._targets)
            # Every target gets at most one turn per cycle. A successful
            # admission is the lifecycle boundary for an in-flight probe.
            # close() can revoke publication while an admitted probe finishes;
            # it reports incomplete until this whole cycle has exited.
            for _ in range(count):
                with self._lock:
                    if self._closed or self._terminal:
                        raise RuntimeError("loop closed")
                    index = self._cursor
                if self._now() - started >= _ADMISSION_NS:
                    break
                # Admission is checked before consuming this turn.  Once
                # admitted, advance even if its provider fails, preserving
                # round-robin fairness for the next cycle.
                with self._lock:
                    if self._closed or self._terminal:
                        raise RuntimeError("loop closed")
                    self._cursor = (index + 1) % count
                name = self._targets[index]
                try:
                    if name == "HA":
                        value = self._ha.probe()
                    else:
                        value = self._native.probe(name)
                    self._observe(value, name)
                except Exception:
                    # Provider errors and malformed/replayed/future samples
                    # revoke the whole epoch; cached healthy data is discarded.
                    self._invalidate()
                    raise RuntimeError("health epoch revoked") from None
            with self._lock:
                if self._closed or self._terminal:
                    raise RuntimeError("loop closed")
            result = self.context.current(clock=self.clock)
            if result['sampled_ns'] is None:
                self._invalidate()
                raise RuntimeError("health epoch revoked")
            return result
        except Exception as exc:
            if str(exc) in {"clock failure", "health epoch revoked", "loop closed"}:
                if str(exc) != "loop closed":
                    self._invalidate()
                raise
            self._invalidate()
            raise RuntimeError("health epoch revoked") from None
        finally:
            self._cycle_lock.release()

    def _run(self):
        while not self._wake.is_set():
            try:
                self.cycle()
            except Exception:
                with self._lock:
                    terminal = self._terminal or self._closed
                if terminal:
                    return
            self._wake.wait(self.interval_seconds)

    def start(self):
        with self._lock:
            if self._closed or self._terminal or self._thread is not None:
                raise RuntimeError("loop cannot be started")
            self._thread = threading.Thread(target=self._run, name="toto-house-health",
                                             daemon=True)
            try:
                self._thread.start()
            except Exception:
                self._closed = True
                self._terminal = True
                self.context.invalidate()
                self._thread = None  # No join() on a thread that never started.
                raise RuntimeError("loop start failed") from None
        return self

    def close(self):
        with self._lock:
            self._closed = True
            self._terminal = True
            self.context.invalidate()
            thread = self._thread
            self._wake.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(_JOIN_SECONDS)
        alive = thread is not None and thread.is_alive()
        in_flight = not self._cycle_lock.acquire(blocking=False)
        if not in_flight:
            self._cycle_lock.release()
        return not alive and not in_flight

