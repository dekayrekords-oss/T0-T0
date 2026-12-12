"""Read-only preflight for mapping-specific bounded motion tests."""
import base64
import json
import math
from pathlib import Path
import ssl
import time
import urllib.request

def validate(state, now, origin=None, preparing=False):
    def finite(value):return type(value) in (int,float) and math.isfinite(value)
    def fresh(value):return finite(value) and 0<=value<=.5
    if not finite(now):raise RuntimeError('Invalid preflight clock')
    m=state.get('mapping') or {};o=state.get('odometry_preview') or {}
    d=m.get('result') or {};c=(o.get('result') or {}).get('continuous') or {}
    if c.get('stationary_only'):raise RuntimeError('Stationary SAFE session owns serial; movement tests are blocked')
    if not fresh(m.get('age_s')) or not fresh(o.get('age_s')):raise RuntimeError('Mapping status is stale')
    if c.get('valid_for_test') is not True or c.get('reset_required'):raise RuntimeError('Continuous odometry is invalid')
    allowed=('mapping','paused') if preparing else ('mapping',)
    if d.get('phase') not in allowed or d.get('reset_required'):raise RuntimeError('Mapping session is not healthy')
    if (not isinstance(c.get('origin'),str) or not c['origin'] or c['origin']!=d.get('origin') or
        not isinstance(d.get('session'),str) or not d['session']):
        raise RuntimeError('Mapping/odometry origin mismatch')
    identity=(d.get('session'),c['origin'])
    if origin is not None and identity!=origin:raise RuntimeError('Mapping session changed')
    observed=c.get('observation_time_s')
    if not finite(observed) or not 0<=now-observed<=.5:
        raise RuntimeError('No fresh stationary baseline')
    if preparing:
        if c.get('phase')!='reserved':raise RuntimeError('Mapping has not confirmed test reservation')
    elif c.get('phase')!='idle':
        raise RuntimeError('No fresh stationary baseline')
    if not fresh((state.get('scan') or {}).get('age_s')):raise RuntimeError('Lidar is stale')
    return identity

def check(origin=None,preparing=False):
    root=Path('/home/robot/robot-data/dashboard-secrets')
    context=ssl.create_default_context(cafile=str(root/'cert.pem'))
    auth='Basic '+base64.b64encode(('robot:'+(root/'password').read_text().strip()).encode()).decode()
    request=urllib.request.Request('https://127.0.0.1:8443/api/state',headers={'Authorization':auth})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=context))
    with opener.open(request,timeout=1) as response:state=json.load(response)
    return validate(state,time.time(),origin,preparing)
