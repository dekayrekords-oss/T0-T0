"""Read-only seven-minute authenticated sensor/map soak. Never commands motion."""
import base64
import argparse
import json
from pathlib import Path
import ssl
import time
import urllib.request

root=Path('/home/robot/robot-data/dashboard-secrets')
context=ssl.create_default_context(cafile=str(root/'cert.pem'))
auth='Basic '+base64.b64encode(('robot:'+(root/'password').read_text().strip()).encode()).decode()
def get(path):
    req=urllib.request.Request('https://192.168.1.109:8443'+path,headers={'Authorization':auth})
    with urllib.request.urlopen(req,context=context,timeout=3) as response:return json.load(response)

parser=argparse.ArgumentParser()
parser.add_argument('--duration',type=int,default=420)
parser.add_argument('--require-stationary',action='store_true')
args=parser.parse_args()
if not 30<=args.duration<=900:raise ValueError('Invalid soak duration')
started=time.monotonic();samples=0;errors=[];origin=None;session=None;last_progress=-60;last={}
while time.monotonic()-started<args.duration:
    elapsed=time.monotonic()-started
    try:
        s=get('/api/state');m=s['mapping'];c=s['odometry_preview']['result']['continuous'];d=m['result']
        if origin is None:origin=c['origin'];session=d['session']
        assert c['origin']==origin and d['session']==session,'Session/origin changed'
        assert c['valid_for_test'] and c['phase']=='idle',c['reason']
        if args.require_stationary:
            assert c['stationary_only'] and c['remaining_s']>0,'Stationary policy missing'
            assert c['serial_health']['errors']==0,'Stationary serial errors'
        assert d['phase']=='mapping' and not d['navigation_enabled'],d['reason']
        assert d['normalized_scan_size']==451 and d['scans_incorporated']>=1,'SLAM not accepting normalized scans'
        assert m['age_s']<1 and s['odometry_preview']['age_s']<1,'Status stale'
        for sensor in ('scan','rgb','depth'):
            assert s[sensor] and s[sensor]['age_s']<3,sensor+' stale/missing'
        grid=get('/api/map')
        assert grid and grid['session']==session and grid['age_s']<8,'Map missing/stale/wrong session'
        last=dict(elapsed_s=round(elapsed,1),samples=samples+1,serial=c['serial_health'],
            normalized_scans=d['normalized_scans'],raw_sizes=d['raw_scan_sizes'],
            camera_ages={k:s[k]['age_s'] for k in ('rgb','depth')})
        samples+=1
    except Exception as error:
        errors.append(dict(elapsed_s=round(elapsed,1),reason=str(error)))
        if len(errors)==1:print(json.dumps(dict(event='first_failure',error=errors[-1])),flush=True)
    if elapsed-last_progress>=60:
        print(json.dumps(dict(event='progress',data=last,error_count=len(errors))),flush=True);last_progress=elapsed
    time.sleep(2)
print(json.dumps(dict(event='complete',duration_s=round(time.monotonic()-started,1),samples=samples,
    errors=errors[:10],error_count=len(errors),last=last,origin=origin,session=session)),flush=True)
if errors:raise SystemExit(1)
