"""Pinned HTTPS release check; no camera inference, serial I/O or motor commands.

Optional --archive-map PATH preserves the existing experimental grid before a
dashboard restart. It never restores it as a navigation map or overwrites files.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import ssl
import urllib.request

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--archive-map',type=Path)
    args=parser.parse_args()
    root=Path('/home/robot/robot-data/dashboard-secrets')
    tls=ssl.create_default_context(cafile=str(root/'cert.pem'))
    auth='Basic '+base64.b64encode(('robot:'+(root/'password').read_text().strip()).encode()).decode()
    def get(path):
        request=urllib.request.Request('https://192.168.1.109:8443'+path,headers={'Authorization':auth})
        with urllib.request.urlopen(request,context=tls,timeout=8) as response:return json.load(response)
    state=get('/api/state');grid=get('/api/map')
    summary=dict(sensor_ages={k:(state.get(k) or {}).get('age_s') for k in ('rgb','depth','scan')},
        mapping=(state.get('mapping') or {}).get('result'),
        map=None if grid is None else {k:grid.get(k) for k in ('width','height','session','age_s')},
        settings_sha256=hashlib.sha256(json.dumps(get('/api/companion/settings'),sort_keys=True).encode()).hexdigest())
    if args.archive_map:
        with args.archive_map.open('x') as output:
            json.dump(dict(not_for_navigation=True,state=state,experimental_map=grid),output,allow_nan=False)
        summary['archived']=str(args.archive_map)
    else:
        character=get('/api/companion/character');memories=get('/api/companion/memories')
        assert character['motion_enabled'] is False
        assert character['capabilities']['navigation_enabled'] is False
        assert character['storage_error'] is None
        summary['character']={k:character[k] for k in ('name','mood','event_id','motion_enabled','memory_count')}
        summary['body']=character['capabilities']['body']
        summary['memory_revision']=memories['revision']
        summary['approved_memory_count']=len(memories['items'])
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
