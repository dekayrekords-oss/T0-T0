"""Run in a network-isolated, device-free container on domain 77."""
import json
import math
import time
import rclpy
from rclpy.node import Node
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import qos_profile_sensor_data, QoSProfile, DurabilityPolicy
from sensor_msgs.msg import LaserScan
from nav_msgs.msg import OccupancyGrid
from std_msgs.msg import String
from geometry_msgs.msg import TransformStamped
from tf2_ros import StaticTransformBroadcaster, Buffer, TransformListener
from mapping_session import Session

rclpy.init();session=Session();probe=Node('mapping_probe')
buffer=Buffer();listener=TransformListener(buffer,probe)
executor=SingleThreadedExecutor();executor.add_node(session);executor.add_node(probe)
status=probe.create_publisher(String,'/toto/test/odometry_status',10)
scans=probe.create_publisher(LaserScan,'/scan',qos_profile_sensor_data)
static=StaticTransformBroadcaster(probe);tf=TransformStamped()
tf.header.frame_id='base_footprint';tf.child_frame_id='ld19';tf.transform.rotation.w=1.
static.sendTransform(tf)
maps=[];qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
probe.create_subscription(OccupancyGrid,'/toto/mapping/map',lambda m:maps.append(m),qos)

def pump(duration,publish=True,yaw=0.):
    end=time.monotonic()+duration;next_sample=0;sample=0
    while time.monotonic()<end:
        now=time.time()
        if publish and now>next_sample:
            next_sample=now+.1
            sample+=1;n=452+sample%5
            status.publish(String(data=json.dumps(dict(continuous=dict(origin='e'*32,
                valid_for_test=True,phase='idle',observation_time_s=now,x_m=0.,y_m=0.,yaw_rad=yaw)))))
            scan=LaserScan();scan.header.stamp=probe.get_clock().now().to_msg();scan.header.frame_id='ld19'
            scan.angle_min=0.;scan.angle_max=2*math.pi;scan.angle_increment=2*math.pi/(n-1)
            scan.range_min=.1;scan.range_max=8.;scan.scan_time=.1;scan.time_increment=.1/(n-1)
            scan.ranges=[3./max(abs(math.cos(i*2*math.pi/(n-1)+yaw)),abs(math.sin(i*2*math.pi/(n-1)+yaw))) for i in range(n)]
            scans.publish(scan)
        executor.spin_once(timeout_sec=.01)

try:
    pump(9)
    assert session.count>0,session.count
    assert maps,'No occupancy grid from synthetic scans'
    assert maps[-1].header.frame_id=='toto_map'
    assert len(session.raw_lengths)==5,'Variable-length scan fixture missing'
    count=session.accepted;pump(3.)
    assert session.accepted==count,'Stationary scans keep growing graph'
    tf=buffer.lookup_transform('toto_map','base_footprint',rclpy.time.Time())
    assert abs(time.time()-(tf.header.stamp.sec+tf.header.stamp.nanosec/1e9))<1,'Idle TF stale'
    pump(4.,yaw=-.17)
    assert session.accepted>count,'Pure rotation failed to add a scan'
    pump(3.5,False)
    assert session.guard.phase=='halted',session.guard.phase
    assert session.child.poll() is not None,'SLAM child survived stale odometry'
    count=session.count;pump(.5)
    assert session.count==count,'Session silently resumed'
    assert not any(n=='/cmd_vel' for n,_ in probe.get_topic_names_and_types())
    print('PASS: synthetic map; pure rotation added scans; stationary graph stable; lost odometry killed SLAM; no resume/cmd_vel')
finally:
    session.close();executor.shutdown();session.destroy_node();probe.destroy_node();rclpy.shutdown()
