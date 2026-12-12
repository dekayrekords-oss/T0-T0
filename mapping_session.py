"""Guarded scan/TF feed and SLAM process supervisor. No motor/device access."""
import collections
import argparse
import json
import math
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from geometry_msgs.msg import TransformStamped, PoseWithCovarianceStamped
from sensor_msgs.msg import LaserScan
from std_msgs.msg import String
from tf2_ros import TransformBroadcaster
from mapping_guard import Guard
from mapping_scan_gate import ScanGate, interpolate, correction
from lidar_normalize import normalize
from rclpy.executors import ExternalShutdownException

def seconds(stamp):return stamp.sec+stamp.nanosec/1e9

class Session(Node):
    def __init__(self, params_file=None):
        self.params_file = str(Path(params_file or Path(__file__).with_name('slam.yaml')).resolve(strict=True))
        if not Path(self.params_file).is_file():
            raise ValueError('SLAM parameters must be an existing file')
        super().__init__('toto_mapping_session')
        self.guard=Guard();self.session=uuid.uuid4().hex;self.child=None;self.stop_at=None
        self.queue=collections.deque(maxlen=20);self.count=0;self.last_scan=None
        self.first_tf=None;self.last_tf=None
        self.poses=collections.deque(maxlen=100);self.gate=ScanGate()
        self.accepted=0;self.last_accepted=None
        self.last_synchronized_scan=None;self.last_synchronized_pose=None
        self.map_correction=None
        self.raw_lengths=set();self.normalized_count=0;self.pending_since=None
        self.tf=TransformBroadcaster(self)
        self.scans=self.create_publisher(LaserScan,'/toto/mapping/scan',qos_profile_sensor_data)
        self.status=self.create_publisher(String,'/toto/mapping/status',10)
        self.create_subscription(String,'/toto/test/odometry_status',self.observe,10)
        self.create_subscription(LaserScan,'/scan',self.scan,qos_profile_sensor_data)
        self.create_subscription(PoseWithCovarianceStamped,'/toto/mapping/pose',self.accepted_pose,10)
        self.create_timer(.1,self.tick)

    def observe(self,msg):
        try:accepted=self.guard.accept(json.loads(msg.data)['continuous'],time.time())
        except (ValueError,KeyError,TypeError):self.guard.fail('Malformed odometry status');accepted=False
        if not accepted:
            self.queue.clear();self.poses.clear();self.first_tf=None
            self.pending_since=None
            return
        g=self.guard
        if self.child is None:
            self.child=subprocess.Popen(['ros2','run','slam_toolbox','async_slam_toolbox_node',
                '--ros-args','--params-file',self.params_file,
                '-r','map:=/toto/mapping/map','-r','map_metadata:=/toto/mapping/map_metadata',
                '-r','pose:=/toto/mapping/pose'],
                start_new_session=True)
        if self.last_tf is not None and g.observed<=self.last_tf:return
        t=TransformStamped();t.header.frame_id='toto_mapping_odom';t.child_frame_id='base_footprint'
        t.header.stamp.sec=int(g.observed);t.header.stamp.nanosec=int((g.observed-int(g.observed))*1e9)
        t.transform.translation.x,t.transform.translation.y=g.pose[:2]
        t.transform.rotation.z=math.sin(g.pose[2]/2);t.transform.rotation.w=math.cos(g.pose[2]/2)
        self.tf.sendTransform(t);self.last_tf=g.observed
        self.poses.append((g.observed,g.pose))
        self.publish_map_tf()
        if self.first_tf is None:self.first_tf=g.observed

    def publish_map_tf(self):
        # Sole map->odom authority; hold the last scan-matched correction only
        # while new verified wheel observations remain valid. No future stamps.
        if self.map_correction is None or self.guard.phase!='mapping':return
        x,y,yaw=self.map_correction;stamp=self.guard.observed
        t=TransformStamped();t.header.frame_id='toto_map';t.child_frame_id='toto_mapping_odom'
        t.header.stamp.sec=int(stamp);t.header.stamp.nanosec=int((stamp-int(stamp))*1e9)
        t.transform.translation.x=x;t.transform.translation.y=y
        t.transform.rotation.z=math.sin(yaw/2);t.transform.rotation.w=math.cos(yaw/2)
        self.tf.sendTransform(t)

    def accepted_pose(self,msg):
        stamp=seconds(msg.header.stamp)
        if msg.header.frame_id=='toto_map' and stamp!=self.last_accepted:
            self.accepted+=1;self.last_accepted=stamp
            self.pending_since=None
            pose=interpolate(list(self.poses),stamp)
            if pose is not None:
                self.last_synchronized_scan=stamp;self.last_synchronized_pose=pose
                self.gate.acknowledge(pose)
                p=msg.pose.pose.position;q=msg.pose.pose.orientation
                yaw=math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))
                self.map_correction=correction((p.x,p.y,yaw),pose)
                self.publish_map_tf()

    def scan(self,msg):
        if self.guard.phase!='mapping':return
        now=time.time();stamp=seconds(msg.header.stamp)
        if msg.header.frame_id!='ld19' or abs(now-stamp)>1:
            self.guard.fail('Invalid lidar frame or stale scan');return
        try:normalized=normalize(msg)
        except ValueError as error:self.guard.fail(str(error));return
        self.raw_lengths.add(len(msg.ranges));self.normalized_count+=1
        self.last_scan=now;self.queue.append(normalized)

    def tick(self):
        now=time.time();self.guard.expire(now)
        if self.child and self.child.poll() is not None:self.guard.fail('SLAM process exited')
        if self.guard.phase=='mapping' and now-self.guard.started>10 and (self.last_scan is None or now-self.last_scan>3):
            self.guard.fail('Lidar stream missing')
        if self.guard.phase=='mapping' and self.pending_since is not None and now-self.pending_since>10:
            self.guard.fail('SLAM did not incorporate pending scans within 10 seconds')
        if self.guard.phase=='halted':
            self.queue.clear()
            if self.child and self.child.poll() is None:
                if self.stop_at is None:
                    os.killpg(self.child.pid,signal.SIGTERM);self.stop_at=now
                elif now-self.stop_at>2:os.killpg(self.child.pid,signal.SIGKILL)
        elif self.guard.phase=='mapping' and self.first_tf is not None:
            while self.queue:
                msg=self.queue[0];stamp=seconds(msg.header.stamp)
                end=stamp+max(0.,msg.time_increment*(len(msg.ranges)-1))
                if stamp<self.first_tf or now-stamp>1:self.queue.popleft();continue
                if end>self.last_tf:break
                self.queue.popleft()
                pose=interpolate(list(self.poses),stamp)
                if pose is not None and self.gate.allow(pose,stamp,initializing=self.accepted==0):
                    self.scans.publish(msg);self.count+=1
                    if self.pending_since is None:self.pending_since=now
        self.status.publish(String(data=json.dumps(dict(session=self.session,origin=self.guard.origin,
            session_started_at_s=self.guard.started,
            phase=self.guard.phase,reason=self.guard.reason,scans_forwarded=self.count,
            scans_incorporated=self.accepted,
            last_synchronized_scan_time_s=self.last_synchronized_scan,
            last_synchronized_odom_pose=self.last_synchronized_pose,
            raw_scan_sizes=sorted(self.raw_lengths),normalized_scan_size=451,normalized_scans=self.normalized_count,
            navigation_enabled=False,reset_required=self.guard.phase=='halted'))))

    def close(self):
        if self.child and self.child.poll() is None:
            os.killpg(self.child.pid,signal.SIGTERM)
            try:self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:os.killpg(self.child.pid,signal.SIGKILL);self.child.wait()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--params-file', default=str(Path(__file__).with_name('slam.yaml')))
    args,ros_args=parser.parse_known_args()
    # Validate native/container paths before initializing a ROS process.
    params=Path(args.params_file).resolve(strict=True)
    if not params.is_file():parser.error('SLAM parameter path is not a file')
    rclpy.init(args=ros_args);node=Session(params)
    try:rclpy.spin(node)
    except (KeyboardInterrupt,ExternalShutdownException):pass
    finally:
        node.close();node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
