"""Stationary scan capture and offline 2-D alignment; no actuator commands."""
import json
import math
import sys
import time
import numpy as np

def capture():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import LaserScan
    rclpy.init()
    n=rclpy.create_node('calibration_scan_snapshot')
    scans=[]
    def receive(s):
        points=[]
        for i,r in enumerate(s.ranges):
            if math.isfinite(r) and max(.35,s.range_min)<r<min(5.,s.range_max):
                a=s.angle_min+i*s.angle_increment-math.pi/2
                points.append([.0508+r*math.cos(a),r*math.sin(a)])
        if len(points)>=100:
            scans.append({'stamp':s.header.stamp.sec+s.header.stamp.nanosec/1e9,
                          'frame':s.header.frame_id,'points':points[::2]})
    n.create_subscription(LaserScan,'/scan',receive,qos_profile_sensor_data)
    end=time.monotonic()+8
    while len(scans)<5 and time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.5)
    n.destroy_node();rclpy.shutdown()
    if len(scans)<5:raise RuntimeError('Not enough usable fresh scans')
    if any(s['frame']!='ld19' for s in scans):raise RuntimeError('Unexpected lidar frame')
    if abs(time.time()-scans[-1]['stamp'])>2:raise RuntimeError('Stale lidar timestamp')
    return {'scans':[scans[0],scans[2],scans[4]]}

def rotation(a):
    return np.array([[math.cos(a),-math.sin(a)],[math.sin(a),math.cos(a)]])

def fit(source,target):
    # Map later robot-frame points onto earlier ones. Static-world alignment
    # estimates robot motion; dynamic objects/slip/degeneracy may invalidate it.
    candidates=[]
    for seed in (-20,-10,0,10,20):
        R=rotation(math.radians(seed));t=np.zeros(2)
        for _ in range(35):
            moved=source@R.T+t
            d2=((moved[:,None,:]-target[None,:,:])**2).sum(axis=2)
            nearest=d2.argmin(axis=1); errors=np.sqrt(d2.min(axis=1))
            threshold=min(.20,float(np.quantile(errors,.75)))
            mask=errors<=threshold
            if mask.sum()<40:break
            a=moved[mask];b=target[nearest[mask]]
            ac=a.mean(axis=0);bc=b.mean(axis=0)
            U,_,Vt=np.linalg.svd((a-ac).T@(b-bc))
            delta=Vt.T@U.T
            if np.linalg.det(delta)<0:
                Vt[-1]*=-1;delta=Vt.T@U.T
            offset=bc-delta@ac
            R=delta@R;t=delta@t+offset
            if abs(math.atan2(delta[1,0],delta[0,0]))<1e-6 and np.linalg.norm(offset)<1e-5:break
        moved=source@R.T+t
        errors=np.sqrt(((moved[:,None,:]-target[None,:,:])**2).sum(axis=2).min(axis=1))
        trimmed=np.sort(errors)[:max(1,int(.75*len(errors)))]
        candidates.append({'yaw_deg':math.degrees(math.atan2(R[1,0],R[0,0])),
                           'x_m':float(t[0]),'y_m':float(t[1]),
                           'trimmed_rms_m':float(np.sqrt(np.mean(trimmed**2))),
                           'fraction_under_5cm':float(np.mean(errors<.05))})
    return min(candidates,key=lambda c:c['trimmed_rms_m'])

def compare(before,after):
    results=[fit(np.array(b['points']),np.array(a['points']))
             for a,b in zip(before['scans'],after['scans'])]
    yaw=[r['yaw_deg'] for r in results]
    accepted=(max(yaw)-min(yaw)<1.0 and all(r['trimmed_rms_m']<.025 and
                r['fraction_under_5cm']>.7 and abs(r['yaw_deg'])<20 and
                math.hypot(r['x_m'],r['y_m'])<.08 for r in results))
    return {'accepted_as_provisional':accepted,'median_yaw_deg':float(np.median(yaw)),
            'yaw_spread_deg':max(yaw)-min(yaw),'fits':results,
            'warning':'Scan alignment estimate, not ground-truth angle calibration.'}

def selftest():
    rng=np.random.default_rng(123)
    original=rng.uniform(-2,2,(200,2))
    R=rotation(math.radians(12));t=np.array([.01,-.005])
    later=(original-t)@R
    result=fit(later,original)
    assert abs(result['yaw_deg']-12)<.01,result
    assert abs(result['x_m']-.01)<.001,result
    same=fit(original,original)
    assert abs(same['yaw_deg'])<.01,same
    print('Synthetic rotation/translation and stationary alignment pass')

if __name__=='__main__':
    if sys.argv[1:]==['selftest']:selftest()
    elif sys.argv[1:]==['capture']:print(json.dumps(capture()))
    elif len(sys.argv)==4 and sys.argv[1]=='compare':
        with open(sys.argv[2]) as f:before=json.load(f)
        with open(sys.argv[3]) as f:after=json.load(f)
        print(json.dumps(compare(before,after),indent=2))
    else:raise SystemExit('selftest | capture | compare BEFORE AFTER')
