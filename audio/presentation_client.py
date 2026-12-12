"""Opt-in metadata relay; no device APIs or background work on construction.

A server ticket is obtained BEFORE sampling the listener, bounding transit
without importing another host's clock. This is not acoustic synchronization.
"""
from __future__ import annotations

import base64
import copy
import http.client
import json
import math
import re
import socket
import ssl
import threading
import time
import secrets

_BEGIN = '/api/companion/presentation/begin'
_COMMIT = '/api/companion/presentation/commit'
_MAX = (1 << 63) - 1
_BUDGET = .8
_LIMIT = 1024
_CERT = '/home/robot/robot-data/dashboard-secrets/cert.pem'
_PASSWORD = '/home/robot/robot-data/dashboard-secrets/password'
_TOKEN = re.compile(r'[0-9a-f]{32}:[1-9][0-9]{0,18}\Z')
_KEYS = {'schema','catalog_revision','event_token','reaction_id','age_ms',
         'remaining_ms','expression_only','motion_enabled'}


def _hex(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{32}',value) is not None


def _json(value):
    return json.dumps(value,separators=(',',':'),allow_nan=False).encode('utf-8')


def _object(pairs):
    result = {}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate field')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('non-finite JSON')


def _loads(value):
    return json.loads(value.decode('utf-8'),object_pairs_hook=_object,parse_constant=_constant)


class _NativeTransport:
    """Fixed loopback TLS. Synchronous OS/FS operations are not hard real time."""
    def __init__(self):
        self._lock = threading.Lock()
        self._connection = None
        self._socket = None
        self._canceled = False

    def cancel(self):
        with self._lock:
            self._canceled = True
            connection, sock = self._connection, self._socket
        if connection is not None:
            sock = sock if sock is not None else connection.sock
            if sock is not None:
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            else:
                connection.close()

    def post(self,route,data,deadline):
        if route not in (_BEGIN,_COMMIT):raise ValueError('fixed route required')
        with self._lock:
            if self._canceled:raise ValueError('transport closed')
        body = _json(data)
        if not 0 < len(body) <= _LIMIT:raise ValueError('request bounds')

        def remaining():
            left = deadline-time.monotonic()
            if not math.isfinite(left) or not 0 < left <= _BUDGET:
                raise TimeoutError('presentation deadline')
            return left

        remaining()
        with open(_CERT,'rb') as stream:cert = stream.read(65537)
        with open(_PASSWORD,'rb') as stream:password = stream.read(513).strip()
        if not 0 < len(cert) <= 65536 or not 0 < len(password) <= 512:
            raise ValueError('credential bounds')
        remaining()
        context = ssl.create_default_context(cadata=cert.decode('ascii'))
        context.check_hostname = False  # Exact pinned device cert, literal loopback only.
        context.verify_mode = ssl.CERT_REQUIRED
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        connection = http.client.HTTPSConnection('127.0.0.1',8443,context=context,timeout=remaining())
        expired = threading.Event()
        wire_socket = [None]

        def expire():
            expired.set()
            # HTTP/1.0 detaches connection.sock while its response still owns
            # the socket file. Retain that exact socket until body cleanup.
            sock = wire_socket[0] if wire_socket[0] is not None else connection.sock
            if sock is not None:
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            else:
                connection.close()

        timer = threading.Timer(remaining(),expire)
        timer.daemon = True
        with self._lock:
            if self._canceled or self._connection is not None:
                connection.close()
                raise RuntimeError('transport closed or busy')
            self._connection = connection
        response = None
        try:
            timer.start()
            authorization = base64.b64encode(b'robot:'+password).decode('ascii')
            connection.request('POST',route,body=body,headers={
                'Content-Type':'application/json','Content-Length':str(len(body)),
                'X-Toto-Request':'1','Authorization':'Basic '+authorization})
            with self._lock:
                wire_socket[0] = self._socket = connection.sock
                if self._canceled:raise ValueError('transport closed')
            remaining()
            if expired.is_set():raise TimeoutError('presentation deadline')
            response = connection.getresponse()
            remaining()
            lengths = response.headers.get_all('Content-Length',[])
            if (response.status != 200 or response.headers.get_all('Transfer-Encoding',[]) or
                    response.headers.get_all('Content-Type',[]) != ['application/json'] or
                    len(lengths) != 1 or re.fullmatch(r'[0-9]{1,4}',lengths[0]) is None or
                    not 0 < int(lengths[0]) <= _LIMIT):raise ValueError('response framing')
            size = int(lengths[0])
            chunks,received = [],0
            while received < size:
                if expired.is_set():raise TimeoutError('presentation deadline')
                left = remaining()
                if wire_socket[0] is not None:wire_socket[0].settimeout(left)
                chunk = response.read1(size-received)
                if not chunk:raise ValueError('incomplete response')
                chunks.append(chunk);received += len(chunk)
            remaining()
            if expired.is_set():raise TimeoutError('presentation deadline')
            return _loads(b''.join(chunks))
        finally:
            timer.cancel()
            # The reader owns HTTPResponse cleanup. A timer/cancel thread only
            # shuts down its wire socket; closing fp concurrently races read1.
            if response is not None:response.close()
            connection.close()
            with self._lock:
                if self._connection is connection:
                    self._connection = self._socket = None


class PresentationClient:
    def __init__(self,transport=None,clock=time.monotonic,source_id=None):
        if not callable(clock):raise ValueError('clock required')
        if source_id is not None and not _hex(source_id):raise ValueError('source_id required')
        self._transport = transport if transport is not None else _NativeTransport()
        if not callable(getattr(self._transport,'post',None)):raise ValueError('transport required')
        self._source = source_id if source_id is not None else secrets.token_hex(16)
        self._clock = clock
        self._sequence = 0
        self._last_clock = None
        self._fault = False
        self._lock = threading.Lock()
        self._closed = False
        self._halt = threading.Event()

    def _now(self):
        if self._fault:raise ValueError('clock fault latched')
        try:
            now = self._clock()
            if (type(now) not in (int,float) or not math.isfinite(now) or now < 0 or
                    (self._last_clock is not None and now < self._last_clock)):
                raise ValueError('clock fault')
            self._last_clock = now
            return now
        except Exception:
            self._fault = True
            raise ValueError('clock fault')

    @staticmethod
    def _reaction(value):
        if value is None:return None
        if (type(value) is not dict or set(value) != _KEYS or type(value['schema']) is not int or
                value['schema'] != 1 or value['catalog_revision'] != 'toto-reactions-v1' or
                value['expression_only'] is not True or value['motion_enabled'] is not False):
            raise ValueError('reaction schema')
        token = value['event_token']
        if type(token) is not str or _TOKEN.fullmatch(token) is None or int(token.split(':')[1]) > _MAX:
            raise ValueError('event token')
        from reactions.catalog import get_reaction
        if type(value['reaction_id']) is not str:raise ValueError('canonical id')
        duration = get_reaction(value['reaction_id'])['duration_ms']
        age,left = value['age_ms'],value['remaining_ms']
        if type(age) is not int or type(left) is not int or age < 0 or left <= 0 or age+left != duration:
            raise ValueError('reaction timing')
        return copy.deepcopy(value)

    @staticmethod
    def _stopped(stop):
        if stop is None:return False
        return bool(stop.is_set()) if callable(getattr(stop,'is_set',None)) else bool(stop())

    def step(self,snapshot_callable,stopped=None):
        if not self._lock.acquire(blocking=False):return False
        try:
            if self._closed or self._fault or not callable(snapshot_callable) or self._stopped(stopped):return False
            self._sequence += 1
            if self._sequence > _MAX:
                self._fault = True
                return False
            start = self._now();deadline = start+_BUDGET
            begin = self._transport.post(_BEGIN,dict(schema=1,source_id=self._source,sequence=self._sequence),deadline)
            if (type(begin) is not dict or set(begin) != {'schema','ticket','ttl_ms','expression_only','motion_enabled'} or
                    type(begin['schema']) is not int or begin['schema'] != 1 or
                    type(begin['ttl_ms']) is not int or begin['ttl_ms'] != 1000 or not _hex(begin['ticket']) or
                    begin['expression_only'] is not True or begin['motion_enabled'] is not False):return False
            if self._closed or self._now() >= deadline:return False
            value = None if self._stopped(stopped) else self._reaction(snapshot_callable())
            if self._closed or self._now() >= deadline:return False
            if self._stopped(stopped):value = None
            ack = self._transport.post(_COMMIT,dict(schema=1,ticket=begin['ticket'],reaction=value),deadline)
            if self._closed or self._now() >= deadline:return False
            return (type(ack) is dict and set(ack) == {'schema','accepted','expression_only','motion_enabled'} and
                    type(ack['schema']) is int and ack['schema'] == 1 and ack['accepted'] is True and
                    ack['expression_only'] is True and ack['motion_enabled'] is False)
        except Exception:return False
        finally:self._lock.release()

    def close(self):
        self._closed = True;self._halt.set()
        cancel = getattr(self._transport,'cancel',None)
        if callable(cancel):cancel()

    def run(self,source,stop,interval=.2):
        if type(interval) not in (int,float) or not math.isfinite(interval) or not .05 <= interval <= .3:
            raise ValueError('bounded interval required')
        if not callable(source):raise ValueError('snapshot required')
        try:
            while not self._closed and not self._fault and not self._stopped(stop):
                self.step(source,stop)
                if not self._stopped(stop):self._halt.wait(interval)
        finally:
            # One fresh ticket + null, not a retry of an event/request.
            if not self._closed and not self._fault:self.step(lambda:None)
