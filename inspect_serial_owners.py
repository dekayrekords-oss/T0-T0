"""Read-only /proc inspection by device number (works across Docker bind mounts)."""
import glob
import json
import os
import stat
import time

seen={}
for _ in range(30):
    for process in glob.glob('/proc/[0-9]*'):
        for fd in glob.glob(process+'/fd/*'):
            try:
                info=os.stat(fd)
                if stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev)==188 and os.minor(info.st_rdev) in (0,2):
                    key=(process.rsplit('/',1)[1],os.minor(info.st_rdev))
                    with open(process+'/comm') as f:name=f.read().strip()
                    seen[key]=dict(pid=int(key[0]),device='ttyUSB'+str(key[1]),process=name)
            except (OSError,ValueError):pass
    time.sleep(.1)
print(json.dumps(list(seen.values())))
