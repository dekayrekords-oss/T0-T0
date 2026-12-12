"""Read 200 actual scans; verify normalization without publishing or motion."""
import json
import math
import time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from lidar_normalize import normalize

rclpy.init();node=rclpy.create_node('live_scan_geometry_check');sizes=set();count=0;errors=[]
def receive(msg):
    global count
    try:
        out=normalize(msg);sizes.add(len(msg.ranges));count+=1
        assert len(out.ranges)==451 and len(out.intensities) in (0,451)
        assert abs((out.angle_max-out.angle_min)/out.angle_increment-450)<1e-8
        assert out.header==msg.header
        assert abs(out.time_increment*450-msg.time_increment*(len(msg.ranges)-1))<1e-9
    except Exception as error:errors.append(str(error))
node.create_subscription(LaserScan,'/scan',receive,qos_profile_sensor_data)
end=time.monotonic()+30
try:
    while count<200 and time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.2)
    print(json.dumps(dict(scans=count,input_lengths=sorted(sizes),output_length=451,errors=errors)))
    assert count==200 and not errors
finally:node.destroy_node();rclpy.shutdown()
