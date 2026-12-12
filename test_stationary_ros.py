"""Device-free SAFE stationary telemetry -> ROS integration, domain 77."""
import json
import socket
import time
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String
from odom_preview_ros import Bridge

rclpy.init()
bridge=Bridge({'metres_per_tick':.001,'candidate_effective_wheel_separation_m':.3},17821)
probe=Node('stationary_test_probe');statuses=[]
probe.create_subscription(String,'/toto/test/odometry_status',lambda m:statuses.append(json.loads(m.data)),10)
executor=SingleThreadedExecutor();executor.add_node(bridge);executor.add_node(probe)
sender=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
def spin(duration):
    end=time.monotonic()+duration
    while time.monotonic()<end:executor.spin_once(timeout_sec=.01)
try:
    spin(.5)
    for seq in range(8):
        event=dict(kind='idle',session='s'*32,seq=seq,time_s=time.time(),mode=2,
                   safety_clear=True,counts=(100,200),requested=(0,0),stationary_only=True,
                   remaining_s=3500,battery={'voltage_mv':14500},serial_health={'reads':seq+1,'errors':0})
        sender.sendto(json.dumps(event).encode(),('127.0.0.1',17821));spin(.15)
    c=statuses[-1]['continuous']
    assert c['valid_for_test'] and c['stationary_only'] and c['remaining_s']==3500
    assert c['battery']['voltage_mv']==14500 and not c['navigation_valid']
    sender.sendto(json.dumps(dict(kind='idle_fault',session='s'*32,seq=8,time_s=time.time(),reason='battery low')).encode(),('127.0.0.1',17821))
    spin(.3);c=statuses[-1]['continuous']
    assert not c['valid_for_test'] and c['reset_required'] and 'battery low' in c['reason']
    assert not any(n=='/cmd_vel' for n,_ in probe.get_topic_names_and_types())
    print('PASS: real SAFE mode represented, stationary flag/battery published, fault latches invalid, no cmd_vel')
finally:
    sender.close();bridge.sock.close();executor.shutdown();bridge.destroy_node();probe.destroy_node();rclpy.shutdown()
