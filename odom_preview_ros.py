"""Local telemetry -> test-only ROS topics. No serial devices or drive inputs."""
import argparse
import json
import math
import socket
import time
import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from odom_preview_core import Preview
from odom_continuity import Continuity

class Bridge(Node):
    def __init__(self, calibration, port):
        super().__init__('toto_odometry_preview')
        self.core=Preview(calibration['metres_per_tick'],calibration['candidate_effective_wheel_separation_m'])
        self.continuity=Continuity()
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1',port));self.sock.setblocking(False)
        self.odom=self.create_publisher(Odometry,'/toto/test/odom',10)
        self.continuous_pub=self.create_publisher(Odometry,'/toto/test/continuous_odom',10)
        self.status_pub=self.create_publisher(String,'/toto/test/odometry_status',10)
        self.create_timer(.05,self.tick)
        self.last_status=0.

    def tick(self):
        for _ in range(30):
            try:raw,_=self.sock.recvfrom(4096)
            except BlockingIOError:break
            try:
                event=json.loads(raw);now=time.time()
                if event['kind'] in ('idle','idle_fault','prepare'):
                    self.continuity.observe(event,now)
                else:
                    self.core.accept(event,now)
                    self.continuity.test_event(event,self.core,now)
                    if self.core.valid:self.publish_odom()
                if self.continuity.valid and self.continuity.phase!='reserved':
                    self.publish_continuous()
            except (ValueError,TypeError,AttributeError,KeyError):
                self.core.fail('Malformed telemetry');self.continuity.fail('Malformed telemetry')
        self.core.expire(time.time())
        self.continuity.expire(time.time(),self.core)
        if time.monotonic()-self.last_status >= .2:
            status=self.core.status();status['continuous']=self.continuity.status()
            self.status_pub.publish(String(data=json.dumps(status)))
            self.last_status=time.monotonic()

    def publish_odom(self):
        m=Odometry()
        stamp=self.core.last_time
        m.header.stamp.sec=int(stamp);m.header.stamp.nanosec=int((stamp-int(stamp))*1e9)
        m.header.frame_id='toto_test_odom';m.child_frame_id='toto_test_base'
        m.pose.pose.position.x=self.core.x;m.pose.pose.position.y=self.core.y
        m.pose.pose.orientation.z=math.sin(self.core.yaw/2)
        m.pose.pose.orientation.w=math.cos(self.core.yaw/2)
        # Deliberately conservative placeholders, NOT calibrated uncertainty.
        m.pose.covariance[0]=m.pose.covariance[7]=.0025+self.core.distance*.1
        m.pose.covariance[35]=.0305+abs(self.core.yaw)*.1
        for i in (14,21,28):m.pose.covariance[i]=1e6
        # No instantaneous velocity estimate: zeros carry huge uncertainty.
        for i in (0,7,14,21,28,35):m.twist.covariance[i]=1e6
        self.odom.publish(m)

    def publish_continuous(self):
        c=self.continuity;m=Odometry();stamp=c.last_time
        m.header.stamp.sec=int(stamp);m.header.stamp.nanosec=int((stamp-int(stamp))*1e9)
        m.header.frame_id='toto_test_continuous_odom';m.child_frame_id='toto_test_continuous_base'
        m.pose.pose.position.x,m.pose.pose.position.y=c.pose[:2]
        m.pose.pose.orientation.z=math.sin(c.pose[2]/2);m.pose.pose.orientation.w=math.cos(c.pose[2]/2)
        m.pose.covariance[0]=m.pose.covariance[7]=.0025+c.distance*.1+self.core.distance*.1
        m.pose.covariance[35]=.0305+(c.completed+1)*.1
        for i in (14,21,28):m.pose.covariance[i]=1e6
        for i in (0,7,14,21,28,35):m.twist.covariance[i]=1e6
        self.continuous_pub.publish(m)

def main():
    p=argparse.ArgumentParser();p.add_argument('--calibration',required=True)
    p.add_argument('--allow-provisional',action='store_true');p.add_argument('--port',type=int,default=17819)
    args=p.parse_args()
    if not args.allow_provisional:p.error('Test-only preview requires --allow-provisional')
    with open(args.calibration) as f:config=json.load(f)
    rclpy.init();node=Bridge(config,args.port)
    try:rclpy.spin(node)
    except (KeyboardInterrupt,ExternalShutdownException):pass
    finally:
        node.sock.close();node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
