"""SYNTHETIC-ONLY candidate canonical ROS odometry/TF adapter; no drive interface.

The booleans are contract-test assertions, NOT qualification evidence. Production
startup is deliberately refused until trusted manifest/producer binding and
launch-level singleton TF ownership exist. Current Toto is not qualified.
Run synthetic tests only in isolated ROS/container namespaces, without devices.
Transport authentication, durable fault/reset, calibrated base_link/sensor
extrinsics and a real map->odom localizer also remain prerequisites. Publisher
counting is diagnostic only: it cannot prove exclusive TF-edge ownership.
No ZERO motor command is sent when publication faults; a separate sole drive
owner/watchdog must consume fresh validity and implement the physical stop.
"""
import argparse
import json
import math
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from tf2_ros import TransformBroadcaster

from navigation_odom_contract import QualifiedOdometryGate, finite

SOURCE_TOPIC = '/toto/navigation/qualified_odometry'
STATUS_TOPIC = '/toto/navigation/odometry_status'
ODOM_TOPIC = '/odom'


class Bridge(Node):
    def __init__(self, qualification, monotonic_clock=time.monotonic, *, synthetic_test_only=False):
        if synthetic_test_only is not True:
            raise RuntimeError('Production odometry adapter is not qualified/authorized')
        super().__init__('toto_qualified_odometry')
        self.monotonic_clock = monotonic_clock
        self.gate = QualifiedOdometryGate(
            qualification, monotonic_clock=monotonic_clock,
            ros_clock=lambda: self.get_clock().now().nanoseconds * 1e-9)
        self.odom = self.create_publisher(Odometry, ODOM_TOPIC, 1)
        self.tf = TransformBroadcaster(self)
        status_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.status_pub = self.create_publisher(String, STATUS_TOPIC, status_qos)
        self.source = self.create_subscription(String, SOURCE_TOPIC, self.on_record, 1)
        self.timer = self.create_timer(.02, self.tick)

    def tick(self):
        if self.count_publishers(ODOM_TOPIC) > 1:
            self.gate.fail('Competing canonical odometry publisher')
        self.publish_status()

    def publish_status(self):
        status = self.gate.tick()
        status['contract_navigation_valid'] = status['navigation_valid']
        status['navigation_valid'] = False  # Synthetic output never qualifies Toto.
        status['synthetic_data'] = True
        status['motion_authorized'] = False
        self.status_pub.publish(String(data=json.dumps(status, allow_nan=False)))

    def on_record(self, message):
        if self.count_publishers(ODOM_TOPIC) > 1:
            self.gate.fail('Competing canonical odometry publisher')
        try:
            if len(message.data) > 8192 or len(message.data.encode('utf-8')) > 8192:
                raise ValueError('Oversize odometry record')
            def unique_fields(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError('Duplicate JSON key')
                    result[key] = value
                return result
            record = json.loads(message.data, object_pairs_hook=unique_fields)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            self.gate.fail('Malformed qualified odometry JSON')
            self.publish_status()
            return
        sample = self.gate.accept(record)
        if sample is None:
            self.publish_status()
            return
        m = Odometry()
        m.header.stamp.sec = int(sample.stamp_s)
        m.header.stamp.nanosec = int((sample.stamp_s-int(sample.stamp_s))*1e9)
        m.header.frame_id, m.child_frame_id = 'odom', 'base_footprint'
        m.pose.pose.position.x, m.pose.pose.position.y = sample.pose[:2]
        m.pose.pose.orientation.z = math.sin(sample.pose[2]/2)
        m.pose.pose.orientation.w = math.cos(sample.pose[2]/2)
        m.pose.covariance = list(sample.pose_covariance)
        m.twist.twist.linear.x, m.twist.twist.linear.y, m.twist.twist.angular.z = sample.twist
        m.twist.covariance = list(sample.twist_covariance)
        transform = TransformStamped()
        transform.header = m.header
        transform.child_frame_id = m.child_frame_id
        transform.transform.translation.x, transform.transform.translation.y = sample.pose[:2]
        transform.transform.rotation = m.pose.pose.orientation
        # Serialization is complete before the final margin check. DDS publish
        # cannot be atomic with the clock; late packets retain their OLD stamp
        # and must be independently rejected by consumers. No drive authority.
        try:
            before = self.monotonic_clock()
            if not finite(before):
                raise ValueError('Invalid publication clock')
            if self.gate.publication_ready():
                self.odom.publish(m)
                if self.gate.publication_ready():
                    self.tf.sendTransform(transform)
                after = self.monotonic_clock()
                if not finite(after) or after < before or after-before > .005:
                    self.gate.fail('Publication latency exceeded candidate 5ms budget')
        except Exception:
            self.gate.fail('Publication or owner clock failed')
        self.publish_status()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    parser.error('Production startup disabled: no trusted qualified producer or exclusive TF owner. '
                 'Only the isolated synthetic ROS test harness may construct this adapter.')


if __name__ == '__main__':
    main()
