"""Turn "where the movement is" into neck angles for the V10 arm. Planning only.

Nothing here talks to servos: there is no servo bus code in this project yet and the
arm is not fitted. eye_runtime --neck-dry-run prints what the neck would do, so the
behaviour can be checked before any motor is connected. Joint order and limits follow
cad/curved_phone_neck/design_spec.json direct_drive_v10: [base yaw, shoulder, elbow,
wrist tilt, head yaw] in degrees.
"""
import math

LIMITS = {'yaw': (-45, 45), 'shoulder': (0, 140), 'elbow': (-100, 70), 'tilt': (-165, 5), 'head': (-45, 45)}
HOME = (0, 140, -20, -120, 0)          # V10 "high_elbow" pose: phone up and looking out
KINECT_FOV = (57.0, 43.0)              # Kinect v1 colour camera, degrees (horizontal, vertical)


def bearing(point, fov=KINECT_FOV):
    """Camera-image point (-1..1, -1..1) to (left/right, up/down) degrees from straight ahead.

    Positive left/right is toward the camera image's right; positive up/down is up.
    """
    x, y = point
    return (math.degrees(math.atan(x * math.tan(math.radians(fov[0] / 2)))),
            -math.degrees(math.atan(y * math.tan(math.radians(fov[1] / 2)))))


def clamp(value, low, high):
    return max(low, min(high, value))


def target_pose(point, home=HOME, head_sign=-1, tilt_sign=1, yaw_share=0.0):
    """Neck pose that points the phone at the movement.

    head_sign/tilt_sign flip a joint if it turns the wrong way once the arm is fitted.
    yaw_share moves part of the turn onto the base yaw (0 = head yaw only).
    """
    across, up = bearing(point)
    turn = head_sign * across
    yaw = clamp(home[0] + turn * yaw_share, *LIMITS['yaw'])
    head = clamp(home[4] + turn - (yaw - home[0]), *LIMITS['head'])
    tilt = clamp(home[3] + tilt_sign * up, *LIMITS['tilt'])
    return (yaw, home[1], home[2], tilt, head)


class Follower:
    """Rate-limited, dead-banded approach to the target pose, then back home when idle."""

    def __init__(self, home=HOME, max_speed=45.0, deadband=2.0, **pose_options):
        self.home, self.max_speed, self.deadband = home, max_speed, deadband
        self.pose_options = pose_options
        self.pose = tuple(float(v) for v in home)

    def step(self, point, dt):
        goal = target_pose(point, self.home, **self.pose_options) if point is not None else self.home
        limit = self.max_speed * max(0.0, dt)
        pose = []
        for now, want in zip(self.pose, goal):
            error = want - now
            if abs(error) <= self.deadband and point is not None:
                pose.append(now)
            else:
                pose.append(now + clamp(error, -limit, limit))
        self.pose = tuple(pose)
        return self.pose
