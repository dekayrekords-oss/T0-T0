"""Run a bounded disconnected SYNTHETIC replay on the local monotonic clock.

No device, network, serial or live-control access. Uses synthetic raw-source
and qualification fixtures from the tests. Not a physical readiness check.
"""


def main():
    import json, math, platform, statistics, sys, time
    from navigation_command_replay import ArbitratedShadowReplay
    from test_navigation_command_replay import synthetic_safety
    from test_shadow_navigation import sample, BOOT, IDS
    class Clock:
        def __call__(self): return time.monotonic()
        @property
        def value(self): return time.monotonic()
    clock=Clock()
    r=ArbitratedShadowReplay(clock=clock,expected_boot=BOOT,expected_session='S',tof_identities=IDS,wheel_separation_m=.3,depth_backend='numpy')
    r.begin_model_session(synthetic_safety(clock))
    start=time.monotonic(); plant_at=start; pose=(.35,.35,0.); v=w=0.
    def advance(now):
        nonlocal pose,plant_at
        dt=now-plant_at; x,y,yaw=pose
        pose=(x+v*dt*math.cos(yaw),y+v*dt*math.sin(yaw),math.atan2(math.sin(yaw+w*dt),math.cos(yaw+w*dt)))
        plant_at=now
    raw=sample(goal=(.38,.35,.03),captured_at=start,pose_observed_at=start)
    processing=[]; accepted=0; nonzero=0; modes=set(); speeds=[]; fault=None
    for i in range(180):
        if i: time.sleep(max(0.,start+i*.05-time.monotonic()))
        now=time.monotonic(); advance(now)
        raw.update(sequence=i+1,captured_at=now,pose_observed_at=now,start=pose)
        before=time.monotonic(); out=r.ingest(raw,synthetic_safety(clock)); after=time.monotonic(); processing.append((after-before)*1000)
        advance(after)
        intent=out['arbitration']['model_intent']; v,w=intent['linear_velocity'],intent['angular_velocity']
        nonzero+=any(q!=0 for q in out['actuator_command'].values())
        nonzero+=any(q!=0 for q in out['arbitration']['actuator_command'].values())
        fault=out['control']['fault']
        if fault or out['control']['goal_reached']: break
        if out['control']['candidate']:
            candidate=out['control']['candidate']; modes.add(candidate['mode']); speeds.append(v)
            accepted+=intent['accepted']
    summary=dict(evidence='SYNTHETIC raw sensor/map and qualification fixtures; real monotonic clock on the execution host; disconnected simulated plant integrates accepted model intentions over actual elapsed time',platform_system=platform.system(),platform_machine=platform.machine(),python_version=sys.version.split()[0],frames=i+1,accepted_candidate_frames=accepted,goal_reached=out['control']['goal_reached'],fault=fault,median_processing_ms=statistics.median(processing),max_processing_ms=max(processing),elapsed_s=time.monotonic()-start,observed_model_distance_m=out['control']['model_observed_distance_m'],nonzero_actuator_outputs=nonzero,peak_model_linear_m_s=max(speeds,default=0),normal_deceleration_seen=any(a>b>0 for a,b in zip(speeds,speeds[1:])),modes=sorted(modes),final_gate_state=out['arbitration']['model_intent']['state'],physical_distance_m=None,hardware_connected=False)
    print(json.dumps(summary,sort_keys=True))
    if fault or not summary['goal_reached'] or nonzero: raise SystemExit(1)


if __name__ == "__main__":
    main()
