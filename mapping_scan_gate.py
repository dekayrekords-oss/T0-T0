"""Select timestamped motion scans, including pure rotation, without idle growth."""
import math

def correction(map_pose,odom_pose):
    yaw=map_pose[2]-odom_pose[2];c=math.cos(yaw);s=math.sin(yaw)
    return (map_pose[0]-c*odom_pose[0]+s*odom_pose[1],
            map_pose[1]-s*odom_pose[0]-c*odom_pose[1],yaw)

def interpolate(samples, stamp):
    for (ta,a),(tb,b) in zip(samples,samples[1:]):
        if ta<=stamp<=tb and tb>ta:
            f=(stamp-ta)/(tb-ta)
            turn=math.atan2(math.sin(b[2]-a[2]),math.cos(b[2]-a[2]))
            return (a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1]),a[2]+f*turn)
    return None

class ScanGate:
    def __init__(self):self.last_pose=None;self.last_stamp=None
    def acknowledge(self,pose):self.last_pose=pose
    def allow(self,pose,stamp,initializing=False):
        if self.last_stamp is not None and stamp-self.last_stamp<.2:return False
        if self.last_pose is not None and not initializing:
            a=self.last_pose
            turn=abs(math.atan2(math.sin(pose[2]-a[2]),math.cos(pose[2]-a[2])))
            if math.hypot(pose[0]-a[0],pose[1]-a[1])<.00001 and turn<.0001:return False
        # Retry an unacknowledged keyframe; forwarding alone is not acceptance.
        self.last_stamp=stamp;return True
