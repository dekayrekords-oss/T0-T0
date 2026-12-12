"""Authenticated, certificate-pinned local dashboard check; no writes/motion."""
import base64
import json
from pathlib import Path
import ssl
import urllib.request

root=Path('/home/robot/robot-data/dashboard-secrets')
context=ssl.create_default_context(cafile=str(root/'cert.pem'))
auth='Basic '+base64.b64encode(('robot:'+(root/'password').read_text().strip()).encode()).decode()
def get(path):
    request=urllib.request.Request('https://192.168.1.109:8443'+path,headers={'Authorization':auth})
    with urllib.request.urlopen(request,context=context,timeout=5) as response:return json.load(response)
state=get('/api/state');grid=get('/api/map')
print(json.dumps(dict(mapping=state.get('mapping'),continuous=state.get('odometry_preview',{}).get('result',{}).get('continuous'),
    scan_age_s=(state.get('scan') or {}).get('age_s'),map=None if grid is None else dict(
        width=grid['width'],height=grid['height'],resolution=grid['resolution'],age_s=grid['age_s'],
        session=grid['session'],known_cells=sum(v>=0 for v in grid['cells']),occupied_cells=sum(v>50 for v in grid['cells']))),indent=2))
