"""Synthetic UDP/ROS integration test. Run isolated; no hardware access."""
import json
import socket
import time
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from odom_preview_ros import Bridge

rclpy.init()
bridge=Bridge({'metres_per_tick':.0254/56,'candidate_effective_wheel_separation_m':.2988},17820)
probe=Node('odom_test_probe')
odoms=[];statuses=[];continuous=[]
probe.create_subscription(Odometry,'/toto/test/odom',lambda m:odoms.append(m),10)
probe.create_subscription(String,'/toto/test/odometry_status',lambda m:statuses.append(json.loads(m.data)),10)
probe.create_subscription(Odometry,'/toto/test/continuous_odom',lambda m:continuous.append(m),10)
executor=SingleThreadedExecutor();executor.add_node(bridge);executor.add_node(probe)
sender=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
seq=0
session='c'*32
watcher_seq=0
def spin(seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:executor.spin_once(timeout_sec=.02)
def send(kind,**kw):
    global seq
    event=dict(kind=kind,seq=seq,session=session,time_s=time.time(),**kw);seq+=1
    sender.sendto(json.dumps(event).encode(),('127.0.0.1',17820));spin(.12)
def observe(kind,counts):
    global watcher_seq
    event=dict(kind=kind,seq=watcher_seq if kind=='idle' else -1,
               session='w'*32 if kind=='idle' else session,time_s=time.time(),
               counts=counts,requested=(0,0),mode=1,safety_clear=True)
    if kind=='idle':watcher_seq+=1
    sender.sendto(json.dumps(event).encode(),('127.0.0.1',17820));spin(.12)
try:
    spin(.4)
    for _ in range(3):observe('idle',(100,100))
    observe('prepare',(100,100))
    send('start',counts=(100,100),command=(50,50),mode=2,safety_clear=True)
    send('sample',counts=(128,128),requested=(50,50),mode=2,safety_clear=True)
    send('sample',counts=(156,156),requested=(50,50),mode=2,safety_clear=True)
    send('stop')
    for _ in range(3):send('sample',counts=(156,156),requested=(0,0),mode=2,safety_clear=True)
    send('finish',counts=(156,156),requested=(0,0),mode=1,safety_clear=True)
    spin(.25)
    assert odoms and abs(odoms[-1].pose.pose.position.x-.0254)<1e-6
    assert odoms[-1].header.frame_id=='toto_test_odom'
    assert statuses[-1]['phase']=='finished' and statuses[-1]['navigation_valid'] is False
    observe('idle',(156,156))
    seq=0;session='d'*32
    observe('prepare',(156,156))
    send('start',counts=(156,156),command=(50,50),mode=2,safety_clear=True)
    send('sample',counts=(184,184),requested=(50,50),mode=2,safety_clear=True)
    send('sample',counts=(212,212),requested=(50,50),mode=2,safety_clear=True)
    send('stop')
    for _ in range(3):send('sample',counts=(212,212),requested=(0,0),mode=2,safety_clear=True)
    send('finish',counts=(212,212),requested=(0,0),mode=1,safety_clear=True)
    observe('idle',(212,212));spin(.2)
    assert abs(continuous[-1].pose.pose.position.x-.0508)<1e-6
    assert statuses[-1]['continuous']['completed_tests']==2
    assert statuses[-1]['continuous']['valid_for_test']
    observe('idle',(213,212));spin(.2)
    assert not statuses[-1]['continuous']['valid_for_test']
    n=len(odoms)
    send('sample',counts=(200,200),requested=(50,50),mode=2,safety_clear=True)
    spin(.25)
    assert len(odoms)==n and statuses[-1]['phase']=='invalid'
    assert not any(name in ('/tf','/tf_static','/cmd_vel','/odom') for name,_ in probe.get_topic_names_and_types())
    print('PASS: two strokes -> 50.8 mm continuous pose; idle movement invalidates continuity; test faults stop publication; no navigation TF or command topics')
finally:
    sender.close();bridge.sock.close();executor.shutdown()
    bridge.destroy_node();probe.destroy_node();rclpy.shutdown()
