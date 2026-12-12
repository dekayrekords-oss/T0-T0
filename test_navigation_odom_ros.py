"""Isolated real ROS test, synthetic qualification/data ONLY; no hardware access.

Run each --case in a new ROS process/container namespace. The synthetic
map->odom transform below is only a test fixture, not a real localization claim.
"""
import argparse
import json
import subprocess
import sys
import time

import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from rclpy.time import Time
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage
from tf2_ros import Buffer, TransformListener, StaticTransformBroadcaster

from navigation_odom_contract import Qualification
from navigation_odom_ros import Bridge, SOURCE_TOPIC, STATUS_TOPIC


def fixture(stamp, seq=0):
    covariance = [0.] * 36
    for index in (0, 7, 35):
        covariance[index] = .01
    for index in (14, 21, 28):
        covariance[index] = 1e6
    covariance[1] = covariance[6] = .002
    return dict(schema=1, source_id='synthetic', calibration_id='synthetic-test-only',
                epoch='synthetic-epoch', seq=seq, stamp_s=stamp,
                navigation_valid=True, provisional=False, direction_source='independent',
                pose=[1., 2., .1], twist=[.012, 0., .045],
                pose_covariance=covariance, twist_covariance=list(covariance))


def run(case):
    if case == 'production':
        result = subprocess.run([sys.executable, 'navigation_odom_ros.py'], capture_output=True, text=True, timeout=5)
        assert result.returncode == 2 and 'Production startup disabled' in result.stderr
        print(json.dumps(dict(case=case, passed=True, production_startup_refused=True)))
        return
    rclpy.init()
    probe = Node('toto_qualified_odom_probe')
    executor = SingleThreadedExecutor()
    executor.add_node(probe)
    bridge = None
    odoms, transforms, statuses = [], [], []
    try:
        qualified = Qualification('synthetic', 'synthetic-test-only', True, True, True, True, False)
        if case == 'provisional':
            try:
                bridge = Bridge(Qualification('synthetic', 'synthetic-test-only', True, True, True, True), synthetic_test_only=True)
            except ValueError:
                assert not any(name in ('/odom', '/tf', '/cmd_vel') for name, _ in probe.get_topic_names_and_types())
                print(json.dumps(dict(case=case, passed=True, provisional_rejected=True)))
                return
            raise AssertionError('Provisional qualification was accepted')
        try:
            Bridge(qualified)
        except RuntimeError:
            pass
        else:
            raise AssertionError('Production startup was permitted')
        bridge = Bridge(qualified, synthetic_test_only=True)
        executor.add_node(bridge)
        probe.create_subscription(Odometry, '/odom', odoms.append, 10)
        probe.create_subscription(TFMessage, '/tf', lambda m: transforms.extend(m.transforms), 10)
        status_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
        probe.create_subscription(String, STATUS_TOPIC, lambda m: statuses.append(json.loads(m.data)), status_qos)
        publisher = probe.create_publisher(String, SOURCE_TOPIC, 1)
        competing = probe.create_publisher(Odometry, '/odom', 1) if case == 'competing' else None

        def spin(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                executor.spin_once(timeout_sec=.002)

        def now():
            return probe.get_clock().now().nanoseconds * 1e-9

        spin(.5)  # Discovery while WAITING, not a clock/freshness exemption.
        assert not odoms and not transforms
        if case in ('stale_input', 'malformed', 'duplicate', 'competing'):
            text = json.dumps(fixture(now()-1. if case == 'stale_input' else now()))
            if case == 'malformed':
                text = '{not JSON}'
            if case == 'duplicate':
                text = text[:-1] + ', "navigation_valid": true}'
            publisher.publish(String(data=text))
            spin(.15)
            assert statuses and statuses[-1]['state'] == 'FAULT', statuses[-1:] or 'No status'
            assert not odoms and not transforms
            assert statuses[-1]['navigation_valid'] is False
            assert statuses[-1]['physical_stop_confirmed'] is False
            if competing is not None:
                assert statuses[-1]['reason'] == 'Competing canonical odometry publisher'
            if case in ('malformed', 'duplicate'):
                assert statuses[-1]['reason'] == 'Malformed qualified odometry JSON'
        else:
            buffer = Buffer()
            listener = TransformListener(buffer, probe, spin_thread=False)
            localizer_fixture = StaticTransformBroadcaster(probe)
            root = TransformStamped()
            root.header.stamp = probe.get_clock().now().to_msg()
            root.header.frame_id, root.child_frame_id = 'map', 'odom'
            root.transform.translation.x, root.transform.translation.y = 5., -1.
            root.transform.rotation.w = 1.
            localizer_fixture.sendTransform(root)
            for seq in range(20):
                publisher.publish(String(data=json.dumps(fixture(now(), seq))))
                spin(.015)
            assert odoms and transforms and statuses, (len(odoms), len(transforms), len(statuses))
            assert statuses[-1]['state'] == 'ACTIVE', statuses[-1]
            assert statuses[-1]['navigation_valid'] is False and statuses[-1]['synthetic_data'] is True
            assert statuses[-1]['contract_navigation_valid'] is True
            m, tf = odoms[-1], transforms[-1]
            assert m.header.frame_id == tf.header.frame_id == 'odom'
            assert m.child_frame_id == tf.child_frame_id == 'base_footprint'
            assert m.header.stamp == tf.header.stamp
            assert (m.pose.pose.position.x, m.pose.pose.position.y) == (1., 2.)
            assert (m.twist.twist.linear.x, m.twist.twist.angular.z) == (.012, .045)
            assert list(m.pose.covariance) == fixture(now())['pose_covariance']
            assert list(m.twist.covariance) == fixture(now())['twist_covariance']
            chain = buffer.lookup_transform('map', 'base_footprint', Time())
            assert (chain.transform.translation.x, chain.transform.translation.y) == (6., 1.)
            assert statuses[-1]['motion_authorized'] is False
            spin(.2)
            assert statuses[-1]['state'] == 'FAULT' and not statuses[-1]['navigation_valid']
            counts = len(odoms), len(transforms)
            publisher.publish(String(data=json.dumps(fixture(now(), 1000))))
            spin(.1)
            assert counts == (len(odoms), len(transforms)), 'Fault resumed publication'
            assert statuses[-1]['state'] == 'FAULT'
        topics = {name for name, _ in probe.get_topic_names_and_types()}
        assert not any('cmd_vel' in name or 'drive' in name or 'motor' in name for name in topics)
        print(json.dumps(dict(case=case, passed=True, odom_messages=len(odoms),
                              tf_messages=len(transforms), final_state=statuses[-1]['state'],
                              no_motor_topics=True, physical_stop_confirmed=False)))
    finally:
        executor.shutdown()
        if bridge is not None:
            bridge.destroy_node()
        probe.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', choices=('valid', 'stale_input', 'malformed', 'duplicate', 'competing', 'provisional', 'production'), required=True)
    run(parser.parse_args().case)
