"""Thirty-second stationary, query-only serial latency probe. No actuator writes."""
import json
import time
from idle_encoder_watch import read_idle

result=dict(reads=0,late_replies=0,errors=[],count_changes=[],max_read_s=0.)
previous=None;end=time.monotonic()+30
while time.monotonic()<end:
    start=time.monotonic()
    try:
        s=read_idle();result['reads']+=1
        result['late_replies']+=int(s['late_reply'])
        if previous is not None and s['counts']!=previous:result['count_changes'].append([previous,s['counts']])
        previous=s['counts']
    except Exception as error:result['errors'].append(str(error))
    result['max_read_s']=max(result['max_read_s'],time.monotonic()-start)
    time.sleep(max(.02,.2-(time.monotonic()-start)))
print(json.dumps(result))
