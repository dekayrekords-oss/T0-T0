"""Local companion dashboard. No ROS publishers or physical command routes."""
import base64
import hmac
import json
import math
import os
from pathlib import Path
import signal
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import companion
import phone_camera
import hardware_context
import f3_status
import tof_status
import manual_drive
import map_contract
import kinect_tilt_status
import voice_service

ROOT = Path(__file__).resolve().parent
SECRETS = Path(os.environ.get('TOTO_SECRETS_DIR', '/secrets'))
LOGS = Path(os.environ.get('TOTO_LOG_DIR', '/logs'))
LOCK = threading.Lock()
# living-face.html is served byte-exact; these are the sha256 hashes of its one
# inline <script> and <style> (test_living_face.py recomputes them from the file).
LIVING_FACE_CSP = ("default-src 'none'; "
                   "img-src data:; "
                   "script-src 'sha256-U/KpHuwk4L8/uszMfy7+jSUjOavMtQHVR2zdzNIjYpk='; "
                   "style-src 'sha256-KcDh/vo30mrI8jhPf/ubh7U/GDRP39Nw996kg4NnLuI='; "
                   "connect-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
STATE = {'rgb': None, 'depth': None, 'scan': None, 'odometry_preview': None, 'mapping': None}
MAP = None
JPEGS = {}
KINECT_TILT = kinect_tilt_status.TiltStatus(kinect_tilt_status.host_boot_id())
HOUSE_HEALTH = None  # No collection until explicit process startup opt-in.
DEFAULT_DASHBOARD_ORIGINS = 'https://192.0.2.19:8443,https://toto.local:8443'


def dashboard_allowed_origins():
    from phone_link_http import origins
    return origins(tuple(value.strip() for value in os.environ.get(
        'DASHBOARD_ALLOWED_ORIGINS', DEFAULT_DASHBOARD_ORIGINS).split(',') if value.strip()))


def configure_curiosity(server, *, environ=None):
    """One RAM-only coordinator; startup opt-in never grants user consent."""
    env = os.environ if environ is None else environ
    if env.get('TOTO_CURIOSITY') != '1':
        return None
    if getattr(server, 'curiosity_http', None) is not None:
        raise RuntimeError('curiosity coordinator already owned')
    from curiosity_http import CuriosityHTTP
    from curiosity_runtime import CuriosityRuntime
    transport = CuriosityHTTP(owner_authorization=server.authorization,
        allowed_origins=tuple(server.allowed_origins),
        runtime=CuriosityRuntime(busy=companion.GATE.locked))
    server.curiosity_http = transport
    return transport


def set_house_health(context):
    """Internal same-process injection only; no HTTP or ROS configuration route."""
    from house_health_context import HealthContext
    if context is not None and type(context) is not HealthContext:
        raise ValueError('trusted local health context required')
    global HOUSE_HEALTH
    with LOCK:
        HOUSE_HEALTH = context


def configure_house_health(server, *, environ=None, loop_factory=None):
    """Explicit process-owned read-only collector; no HTTP configuration API."""
    env = os.environ if environ is None else environ
    if env.get('TOTO_HOUSE_HEALTH_MONITOR') != '1':
        return None
    if getattr(server, 'house_health_loop', None) is not None:
        raise RuntimeError('house health monitor already owned')
    raw = env.get('TOTO_HOUSE_HEALTH_TARGETS')
    if type(raw) is not str or not 0 < len(raw) <= 32768:
        raise ValueError('explicit health target configuration required')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate health configuration')
            result[key] = value
        return result
    def constant(_):
        raise ValueError('invalid health configuration')
    try:
        config = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('invalid health configuration') from None
    if (type(config) is not dict or set(config) != {'services', 'containers', 'include_ha', 'interval_seconds'}
            or type(config['services']) is not dict or type(config['containers']) is not dict
            or type(config['include_ha']) is not bool
            or type(config['interval_seconds']) is not int or not 30 <= config['interval_seconds'] <= 300):
        raise ValueError('invalid health configuration')
    if config['include_ha'] and env.get('TOTO_HOUSE_HEALTH') != '1':
        raise ValueError('separate Home Assistant opt-in required')
    if loop_factory is None:
        from house_health_loop import HouseHealthLoop
        loop_factory = HouseHealthLoop
    loop = loop_factory(config['services'], config['containers'], include_ha=config['include_ha'],
                        interval_seconds=config['interval_seconds'])
    from house_health_context import HealthContext
    if type(loop.context) is not HealthContext:
        raise ValueError('trusted local health context required')
    global HOUSE_HEALTH
    with LOCK:
        if HOUSE_HEALTH is not None:
            raise RuntimeError('house health context already owned')
        HOUSE_HEALTH = loop.context
        server.house_health_loop = loop
    try:
        loop.start()
    except BaseException:
        stop_house_health(server)
        raise
    return loop


def stop_house_health(server):
    """Detach before bounded worker shutdown; late results cannot be published."""
    loop = getattr(server, 'house_health_loop', None)
    if loop is None:
        return True
    global HOUSE_HEALTH
    with LOCK:
        if HOUSE_HEALTH is loop.context:
            HOUSE_HEALTH = None
    # Revoke first even if an unexpected worker error prevents clean joining.
    # Health collection must never interrupt dashboard/sensor-child cleanup.
    loop.context.invalidate()
    try:
        return loop.close() is True
    except Exception:
        return False


def snapshot():
    now = time.monotonic()
    with LOCK:
        result = {}
        for key, value in STATE.items():
            result[key] = None if value is None else dict(value, age_s=round(now-value['received'], 2))
            if result[key]:
                del result[key]['received']
        result['imu'] = f3_status.load()
        result['tof'] = tof_status.load()
        result['kinect_tilt'] = KINECT_TILT.snapshot(now_wall=time.time(), now_monotonic=now)
        health = HOUSE_HEALTH
    # This exact class only snapshots its RAM monitor; never probe under LOCK.
    if health is not None:
        envelope = health.current()
        with LOCK:
            if HOUSE_HEALTH is health:
                result['house_health'] = envelope
    return result


def receive_kinect_tilt(message):
    with LOCK:
        KINECT_TILT.receive(getattr(message, 'data', None),
                            now_wall=time.time(), now_monotonic=time.monotonic())

def companion_context():
    return hardware_context.build(snapshot())


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def handle_one_request(self):
        # The production TLS server admits workers BEFORE constructing this
        # handler. Bound handshake + request-line + headers as one interval,
        # not a timeout restarted by each byte. Pairing bodies have their own
        # shorter absolute deadline; long authenticated chat is unaffected.
        self._header_timer = None
        self._header_deadline = None
        budget = getattr(self.server, 'header_timeout_s', None)
        if budget is not None:
            self._header_deadline = time.monotonic() + budget
            def expire():
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self._header_timer = threading.Timer(budget, expire)
            self._header_timer.daemon = True
            self._header_timer.start()
        try:
            super().handle_one_request()
        except OSError:
            if (self._header_deadline is None
                    or time.monotonic() < self._header_deadline):
                raise
            # Our intentional timeout may surface as an SSL handshake error
            # after shutdown(). It is not a production service traceback.
            self.close_connection = True
        finally:
            if self._header_timer is not None:
                self._header_timer.cancel()

    def parse_request(self):
        try:
            accepted = super().parse_request()
            if (self._header_deadline is not None
                    and time.monotonic() >= self._header_deadline):
                self.close_connection = True
                return False
            return accepted
        finally:
            if self._header_timer is not None:
                self._header_timer.cancel()

    def log_message(self, *args):
        pass  # No browsing history or credentials in logs.

    def reply(self, status, data, content_type, csp=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', csp or "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        import conversation_settings_http
        if conversation_settings_http.handle(self):
            return
        import identity_profiles_http
        if identity_profiles_http.handle(self):
            return
        import curiosity_http
        if curiosity_http.handle(self):
            return
        import meowmba_link_http
        if meowmba_link_http.handle(self):
            return
        import phone_link_http
        if phone_link_http.handle(self):
            return
        import android_expression_http
        if android_expression_http.handle(self):
            return
        import android_observation_http
        if android_observation_http.handle(self):
            return
        import android_pairing_http
        if android_pairing_http.handle(self):
            return
        supplied = self.headers.get('Authorization', '')
        if not hmac.compare_digest(supplied.encode(), self.server.authorization):
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="Toto robot", charset="UTF-8"')
            self.send_header('Content-Length', '0')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            return
        path = self.path.split('?', 1)[0]
        assets = {'/': ('index.html', 'text/html; charset=utf-8'),
                  '/test-camera': ('test-camera.html', 'text/html; charset=utf-8'),
                  '/test-camera.js': ('test-camera.js', 'text/javascript'),
                  '/test-camera.css': ('test-camera.css', 'text/css'),
                  '/companion.js': ('companion.js', 'text/javascript'),
                  '/identity-profiles.js': ('identity_profiles.js', 'text/javascript'),
                  '/curiosity.js': ('curiosity.js', 'text/javascript'),
                  '/phone-link.js': ('phone-link.js', 'text/javascript'),
                  '/meowmba-link.js': ('meowmba-link.js', 'text/javascript'),
                  '/binary_voice.js': ('binary_voice.js', 'text/javascript'),
                  '/companion.css': ('companion.css', 'text/css'),
                  '/character.css': ('character.css', 'text/css'),
                  '/app.js': ('app.js', 'text/javascript'), '/style.css': ('style.css', 'text/css')}
        assets['/dashboard-shell.css'] = ('dashboard-shell.css', 'text/css')
        assets['/dashboard-shell.js'] = ('dashboard-shell.js', 'text/javascript')
        assets['/conversation-settings.js'] = ('conversation-settings.js', 'text/javascript')
        assets['/mapping.js'] = ('mapping.js', 'text/javascript')
        assets['/manual-drive.js'] = ('manual_drive.js', 'text/javascript')
        assets['/manual-drive.css'] = ('manual_drive.css', 'text/css')
        assets['/toto-3d-command.js'] = ('toto-3d-command.js', 'text/javascript')
        assets['/toto-3d-command.css'] = ('toto-3d-command.css', 'text/css')
        assets['/toto-3d-command-center.apk'] = ('toto-3d-command-center.apk', 'application/vnd.android.package-archive')
        # Living face (selectable alternative to Lumen; display only).
        assets['/living-face'] = ('living-face-host.html', 'text/html; charset=utf-8')
        assets['/living-face-bridge.js'] = ('living-face-bridge.js', 'text/javascript')
        assets['/living-face-host.css'] = ('living-face-host.css', 'text/css')
        if path == '/living-face.html':
            # Served byte-exact. Its one inline script and style are allowed by
            # hash only; it may load and connect to nothing, and may be framed
            # only by this dashboard's own host page.
            return self.reply(200, (ROOT / 'living-face.html').read_bytes(), 'text/html; charset=utf-8',
                              csp=LIVING_FACE_CSP)
        if path == '/api/living-face':
            import living_face_telemetry
            return self.reply(200, json.dumps(living_face_telemetry.build(snapshot()), allow_nan=False).encode(),
                              'application/json')
        if path in assets:
            filename, mime = assets[path]
            return self.reply(200, (ROOT / filename).read_bytes(), mime)
        if path == '/api/state':
            return self.reply(200, json.dumps(snapshot(), allow_nan=False).encode(), 'application/json')
        if path == '/api/brain':
            import toto_command_center_http
            return self.reply(200, json.dumps(toto_command_center_http.brain_snapshot(snapshot()), allow_nan=False).encode(), 'application/json')
        if path == '/api/manual/status':
            return self.reply(200, json.dumps(manual_drive.status()).encode(), 'application/json')
        if path == '/api/map':
            with LOCK:
                now=time.monotonic();status=STATE['mapping']
                active=(status and 0<=now-status['received']<=1 and
                        status['result'].get('phase')=='mapping' and MAP and
                        status['result'].get('session')==MAP['session'])
                value=map_contract.snapshot(MAP,now_s=time.time(),received_clock_s=now) if active else None
            return self.reply(200, json.dumps(value, allow_nan=False).encode(), 'application/json')
        if path in ('/phone.jpg', '/api/phone/status'):
            frame, age = phone_camera.latest()
            if path == '/api/phone/status':
                return self.reply(200, json.dumps({'fresh': frame is not None,
                    'age_s': round(age, 2) if frame else None}).encode(), 'application/json')
            return self.reply(200, frame, 'image/jpeg') if frame else self.reply(503, b'No fresh phone frame', 'text/plain')
        if path == '/api/companion/settings':
            return self.reply(200, json.dumps(companion.settings()).encode(), 'application/json')
        if path == '/api/companion/voice-status':
            return self.reply(200, json.dumps(voice_service.status()).encode(), 'application/json')
        if path == '/api/companion/spoken-ready':
            import spoken_client
            result = spoken_client.readiness()
            return self.reply(200 if result['ready'] else 503, json.dumps(result).encode(), 'application/json')
        if path == '/api/companion/spoken-availability':
            import spoken_client
            result = spoken_client.availability()
            return self.reply(200 if result['ready'] else 503, json.dumps(result).encode(), 'application/json')
        if path == '/api/companion/character':
            result = companion.character_status(companion_context())
            presentation = getattr(self.server, 'presentation_bridge_http', None)
            if presentation is not None:
                owns, reaction = presentation.snapshot()
                if owns:
                    # A separate claimed-audio source, never a persisted
                    # Character event or a second LCD/graphics owner.
                    result = dict(result, reaction=reaction)
            return self.reply(200, json.dumps(result,allow_nan=False).encode(), 'application/json')
        if path.startswith('/api/companion/presentation/'):
            presentation = getattr(self.server, 'presentation_bridge_http', None)
            if presentation is not None:
                return presentation.handle(self)
            return self.reply(404, b'Not found', 'text/plain')
        if path == '/api/companion/memories':
            return self.reply(200, json.dumps(companion.CHARACTER.memories(),allow_nan=False).encode(), 'application/json')
        if path in ('/rgb.jpg', '/depth.jpg', '/api/rgb.jpg', '/api/depth.jpg'):
            key = path.rsplit('/', 1)[1][:-4]
            with LOCK:
                frame = JPEGS.get(key)
                current = STATE[key]
                fresh = current and time.monotonic()-current['received'] < 3
            if frame and fresh:
                return self.reply(200, frame, 'image/jpeg')
            return self.reply(503, b'No fresh frame', 'text/plain')
        return self.reply(404, b'Not found', 'text/plain')

    def do_POST(self):
        import conversation_settings_http
        if conversation_settings_http.handle(self):
            return
        import identity_profiles_http
        if identity_profiles_http.handle(self):
            return
        import curiosity_http
        if curiosity_http.handle(self):
            return
        import meowmba_link_http
        if meowmba_link_http.handle(self):
            return
        import phone_link_http
        if phone_link_http.handle(self):
            return
        import android_expression_http
        if android_expression_http.handle(self):
            return
        import android_observation_http
        if android_observation_http.handle(self):
            return
        import android_pairing_http
        if android_pairing_http.handle(self):
            return
        if not hmac.compare_digest(self.headers.get('Authorization', '').encode(), self.server.authorization):
            return self.reply(401, b'Unauthorized', 'text/plain')
        # Non-simple header + JSON + no CORS prevents cross-site form commands.
        try:
            allowed = getattr(self.server, 'allowed_origins', None) or dashboard_allowed_origins()
        except ValueError:
            return self.reply(403, b'Invalid origin configuration', 'text/plain')
        if (self.headers.get('X-Toto-Request') != '1' or
                self.headers.get('Content-Type', '').split(';')[0] != 'application/json' or
                self.headers.get('Origin') not in (None,) + tuple(allowed)):
            return self.reply(403, b'Invalid origin or request headers', 'text/plain')
        if self.path.startswith('/api/companion/presentation/'):
            presentation = getattr(self.server, 'presentation_bridge_http', None)
            if presentation is not None:
                return presentation.handle(self)
            return self.reply(404, b'Not found', 'text/plain')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            limit = 300000 if self.path == '/api/phone/frame' else 24000
            if not 0 < length <= limit:
                return self.reply(413, b'Request too large', 'text/plain')
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            if self.path in ('/api/manual/press', '/api/manual/release', '/api/manual/stop'):
                result = manual_drive.request(self.path.rsplit('/', 1)[1], data)
                code = (202 if result['stop_request_accepted'] else 503) if self.path != '/api/manual/press' else 423
                return self.reply(code, json.dumps(result).encode(), 'application/json')
            if self.path in ('/api/phone/start', '/api/phone/frame', '/api/phone/stop'):
                result = phone_camera.update(self.path.rsplit('/', 1)[1], data)
            elif self.path == '/api/companion/voice/cancel':
                return self.reply(200, json.dumps(voice_service.cancel(data)).encode(), 'application/json')
            elif self.path == '/api/companion/voice':
                try:
                    rendered = voice_service.render(data)
                except voice_service.RenderBusy:
                    return self.reply(429, b'{"error":"British voice is busy; reply remains in text."}', 'application/json')
                except voice_service.RenderUnavailable:
                    return self.reply(503, b'{"error":"British voice unavailable; reply remains in text."}', 'application/json')
                return self.reply(200, rendered, 'audio/wav')
            elif self.path == '/api/companion/spoken-prepare':
                if type(data) is not dict or data:
                    raise ValueError('Empty preparation request required')
                import spoken_client
                result = spoken_client.prepare()
            elif self.path == '/api/companion/spoken-chat':
                result = companion.spoken_chat(data, companion_context,
                    ledger=getattr(self.server, 'conversation_ledger', None))
            elif self.path in ('/api/companion/chat', '/api/chat'):
                with LOCK:
                    rgb = STATE['rgb']
                    jpeg = JPEGS.get('rgb') if rgb and time.monotonic()-rgb['received']<3 else None
                try:
                    result = companion.chat(data, jpeg, companion_context,
                        ledger=getattr(self.server, 'conversation_ledger', None))
                except Exception:
                    # Companion chat is reply-only. Routing an invalid request or
                    # model error to the command center can turn text into an action.
                    # Preserve the existing fallback only on the legacy chat route.
                    if self.path == '/api/companion/chat':
                        raise
                    import toto_command_center_http
                    result = toto_command_center_http.local_chat_reply(data)
            elif self.path == '/api/companion/chat-stream':
                with LOCK:
                    rgb = STATE['rgb']
                    jpeg = JPEGS.get('rgb') if rgb and time.monotonic()-rgb['received']<3 else None
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ndjson')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'close')
                self.end_headers()
                def delta(value):
                    self.wfile.write(json.dumps({'delta': value}, allow_nan=False).encode()+b'\n')
                    self.wfile.flush()
                try:
                    ledger = getattr(self.server, 'conversation_ledger', None)
                    if os.environ.get('TOTO_SPOKEN_CONFIG') and data.get('vision') is False:
                        result = companion.spoken_chat(data, companion_context, ledger=ledger, on_delta=delta)
                    else:
                        # No streaming backend configured, or a vision turn. Keep
                        # the original provider and deliver one final record.
                        result = companion.chat(data, jpeg, companion_context, ledger=ledger)
                    self.wfile.write(json.dumps({'done': True, 'result': result}, allow_nan=False).encode()+b'\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception:
                    # Headers are already committed. Send a bounded terminal event
                    # instead of attempting a second HTTP response.
                    try:
                        self.wfile.write(b'{"error":"stream failed"}\n')
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                return
            elif self.path == '/api/companion/session':
                result = companion.session_start(data, getattr(self.server, 'conversation_ledger', None))
            elif self.path == '/api/companion/session-end':
                result = companion.session_end(data, getattr(self.server, 'conversation_ledger', None))
            elif self.path == '/api/companion/settings':
                result = companion.save_settings(data)
            elif self.path == '/api/companion/call':
                result = companion.call_room(data)
            elif self.path == '/api/companion/event':
                result = companion.character_event(data, companion_context())
            elif self.path == '/api/companion/memories':
                result = companion.CHARACTER.update_memory(data)
            elif self.path == '/api/brain/action':
                import toto_command_center_http
                result = toto_command_center_http.execute_brain_action(data)
            else:
                return self.reply(404, b'Not found', 'text/plain')
            return self.reply(200, json.dumps(result).encode(), 'application/json')
        except companion.SessionConflict as error:
            return self.reply(409, json.dumps({'error':str(error)}).encode(), 'application/json')
        except companion.SessionUnavailable as error:
            return self.reply(503, json.dumps({'error':str(error)}).encode(), 'application/json')
        except ValueError as error:
            return self.reply(400, json.dumps({'error':str(error)}).encode(), 'application/json')
        except companion.MemoryConflict as error:
            return self.reply(409, json.dumps({'error':str(error)}).encode(), 'application/json')
        except companion.CharacterUnavailable as error:
            return self.reply(503, json.dumps({'error':str(error)}).encode(), 'application/json')
        except RuntimeError as error:
            return self.reply(429, json.dumps({'error':str(error)}).encode(), 'application/json')
        except Exception:
            return self.reply(503, b'{"error":"Meow is unavailable. No actions were taken; try again shortly."}', 'application/json')


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args, max_workers=32, header_timeout_s=5.0, **kwargs):
        if type(max_workers) is not int or not 1 <= max_workers <= 64:
            raise ValueError('invalid worker bound')
        if (type(header_timeout_s) not in (int, float) or not math.isfinite(header_timeout_s)
                or not 0 < header_timeout_s <= 10):
            raise ValueError('invalid header deadline')
        self._workers = threading.BoundedSemaphore(max_workers)
        self.header_timeout_s = header_timeout_s
        self.conversation_ledger = companion.ConversationLedger()
        super().__init__(*args, **kwargs)

    def service_actions(self):
        transport = getattr(self, 'meowmba_link_http', None)
        if transport is not None:
            with transport.lock:
                transport.maintain()

    def process_request(self, request, client_address):
        # SSLSocket was wrapped without handshake in get_request(). Admission
        # precedes every handler thread and therefore precedes handshake/headers.
        if not self._workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._workers.release()

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        kind = None
        if isinstance(error, ssl.SSLError) and getattr(error, 'reason', '') in (
                'SSLV3_ALERT_CERTIFICATE_UNKNOWN', 'TLSV1_ALERT_UNKNOWN_CA',
                'SSLV3_ALERT_BAD_CERTIFICATE'):
            kind = 'browser_rejected_certificate'
        elif isinstance(error, (BrokenPipeError, ConnectionResetError)):
            kind = 'client_disconnected'
        elif isinstance(error, TimeoutError):
            kind = 'client_timeout'
        if kind:
            # Keep a visible diagnostic count, without a traceback for ordinary
            # client aborts. Unexpected TLS/server failures still get tracebacks.
            with LOCK:
                prior = STATE.get('connection_events') or {'counts': {}}
                counts = dict(prior['counts']);counts[kind] = counts.get(kind, 0)+1
                STATE['connection_events'] = {'received': time.monotonic(), 'counts': counts}
            return
        super().handle_error(request, client_address)
    # Handshake in worker thread; a stalled client cannot block accept().
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(10)
        return self.tls.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr


def ros_reader():
    import cv2
    import numpy as np
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image, LaserScan
    from nav_msgs.msg import OccupancyGrid
    from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
    from std_msgs.msg import String
    from cv_bridge import CvBridge
    rclpy.init()
    node = Node('toto_readonly_dashboard')
    bridge = CvBridge()
    previous = {}

    def image(kind, msg):
        now = time.monotonic()
        if now - previous.get(kind, 0) < 0.2:
            return
        previous[kind] = now
        try:
            if kind == 'rgb':
                pixels = bridge.imgmsg_to_cv2(msg, 'bgr8')
            else:
                raw = bridge.imgmsg_to_cv2(msg, 'passthrough')
                # Display only: nearer is bright, invalid/over-5m is black.
                pixels = cv2.applyColorMap((255*(1-np.clip(raw/5000., 0, 1))).astype(np.uint8), cv2.COLORMAP_TURBO)
                pixels[(raw == 0) | (raw >= 5000)] = 0
            ok, encoded = cv2.imencode('.jpg', pixels, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                with LOCK:
                    JPEGS[kind] = encoded.tobytes()
                    STATE[kind] = {'received': now, 'width': msg.width, 'height': msg.height}
        except Exception as error:
            node.get_logger().error('Frame conversion failed: {}'.format(type(error).__name__))

    def scan(msg):
        with LOCK:
            STATE['scan'] = {'received': time.monotonic(), 'angle_min': float(msg.angle_min),
                             'angle_increment': float(msg.angle_increment),
                             'ranges': [float(r) if math.isfinite(r) and msg.range_min <= r <= msg.range_max and r > 0 else None for r in msg.ranges]}

    def odometry(msg):
        try:
            data = json.loads(msg.data)
            if not isinstance(data, dict):
                return
            with LOCK:
                STATE['odometry_preview'] = {'received': time.monotonic(), 'result': data}
        except (ValueError, TypeError):
            pass

    def mapping_status(msg):
        global MAP
        try:
            data = json.loads(msg.data)
            if not isinstance(data, dict):return
            with LOCK:
                prior = STATE['mapping']
                if prior and prior['result'].get('session') != data.get('session'):MAP = None
                STATE['mapping'] = {'received': time.monotonic(), 'result': data}
        except (ValueError, TypeError):pass

    def occupancy(msg):
        global MAP
        with LOCK:
            now=time.monotonic();status=STATE['mapping']
            if not status or not 0<=now-status['received']<=1:return
            MAP=map_contract.from_message(msg,status['result'],now_s=time.time(),received_s=now)

    map_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)
    subs = [node.create_subscription(String, '/toto/mapping/status', mapping_status, 10),
            node.create_subscription(String, '/toto/kinect/tilt_state', receive_kinect_tilt, 1),
            node.create_subscription(OccupancyGrid, '/toto/mapping/map', occupancy, map_qos),
            node.create_subscription(String, '/toto/test/odometry_status', odometry, 10),
            node.create_subscription(Image, '/image_raw', lambda m: image('rgb', m), qos_profile_sensor_data),
            node.create_subscription(Image, '/depth/image_raw', lambda m: image('depth', m), qos_profile_sensor_data),
            node.create_subscription(LaserScan, '/scan', scan, qos_profile_sensor_data)]
    rclpy.spin(node)


def main():
    allowed_origins = dashboard_allowed_origins()
    secret = (SECRETS / 'password').read_text().strip()
    server = Server((os.environ.get('DASHBOARD_BIND', '127.0.0.1'), 8443), Handler)
    server.allowed_origins = allowed_origins
    server.authorization = ('Basic ' + base64.b64encode(('robot:'+secret).encode()).decode()).encode()
    # Explicit server-side opt-in only. No state/route is installed by default;
    # Pairing alone cannot enable sensors; observations require a second flag,
    # an owner-approved invitation and explicit foreground phone consent.
    if os.environ.get('TOTO_MEOWMBA_LINK') == '1':
        from meowmba_link_http import MeowmbaLinkHTTP
        server.meowmba_link_http = MeowmbaLinkHTTP(owner_authorization=server.authorization,
            allowed_origins=tuple(server.allowed_origins))
    observation = None
    if os.environ.get('TOTO_ANDROID_PAIRING') == '1':
        from android_pairing_http import AndroidPairingHTTP
        server.android_pairing_http = AndroidPairingHTTP(owner_authorization=server.authorization)
    if os.environ.get('TOTO_ANDROID_OBSERVATIONS') == '1':
        from android_observation_http import AndroidObservationHTTP
        pairing = getattr(server, 'android_pairing_http', None)
        if pairing is None:
            raise RuntimeError('TOTO_ANDROID_OBSERVATIONS requires TOTO_ANDROID_PAIRING=1')
        observation = AndroidObservationHTTP(owner_authorization=server.authorization,
                                             pairing_api=pairing.api)
        server.android_observation_http = observation
        pairing._observation_bind = observation.bind_pairing
        pairing._observation_clear = observation.clear
    if os.environ.get('TOTO_PRESENTATION_BRIDGE') == '1':
        from presentation_http import configure
        configure(server, enabled=True)
    if os.environ.get('TOTO_ANDROID_EXPRESSION') == '1':
        from android_expression_http import AndroidExpressionHTTP
        pairing = getattr(server, 'android_pairing_http', None)
        presentation = getattr(server, 'presentation_bridge_http', None)
        if pairing is None or presentation is None:
            raise RuntimeError('TOTO_ANDROID_EXPRESSION requires pairing and presentation bridge')
        server.android_expression_http = AndroidExpressionHTTP(
            owner_authorization=server.authorization, pairing_api=pairing.api,
            bridge=presentation.bridge)
    if getattr(server, 'android_pairing_http', None) is not None:
        from phone_link_http import PhoneLinkHTTP
        server.phone_link_http = PhoneLinkHTTP(owner_authorization=server.authorization,
            pairing=server.android_pairing_http, observation=observation,
            expression=getattr(server, 'android_expression_http', None),
            allowed_origins=tuple(server.allowed_origins))
    server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server.tls.load_cert_chain(str(SECRETS / 'cert.pem'), str(SECRETS / 'key.pem'))
    # Sensor processes belong to toto-kinect.service / toto-lidar.service.
    # A dashboard restart must only resubscribe, never contend for their USB or
    # serial devices. Missing topics remain stale/unknown; no fallback owner.
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        configure_curiosity(server)
        configure_house_health(server)
        threading.Thread(target=ros_reader, daemon=True).start()
        print('Read-only HTTPS dashboard listening; camera frames are not recorded.', flush=True)
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop_house_health(server)
        server.server_close()


if __name__ == '__main__':
    main()
