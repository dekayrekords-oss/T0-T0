"""Pinned authenticated F3 release check; reads only HTTP snapshots."""
import base64
import json
import ssl
import urllib.request
from pathlib import Path

root = Path('/home/robot/robot-data/dashboard-secrets')
tls = ssl.create_default_context(cafile=str(root/'cert.pem'))
auth = 'Basic '+base64.b64encode(('robot:'+(root/'password').read_text().strip()).encode()).decode()
request = urllib.request.Request('https://192.168.1.109:8443/api/state', headers={'Authorization': auth})
with urllib.request.urlopen(request, context=tls, timeout=8) as response:
    state = json.load(response)
imu = state['imu']
assert imu['fresh'] is True, imu['reason']
assert imu['identity']['board'] == 'SPRACINGF3'
assert imu['sample']['navigation_enabled'] is False
assert imu['sample']['calibrated_for_robot'] is False
print(json.dumps(imu, indent=2))
