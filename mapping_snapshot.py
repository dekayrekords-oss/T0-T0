"""Read-only map/TF snapshot for supervised alignment checks."""
import json
import math
import time
import rclpy
from rclpy.qos import QoSProfile, DurabilityPolicy
from nav_msgs.msg import OccupancyGrid
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener

def snapshot():
    rclpy.init();node=rclpy.create_node('mapping_alignment_snapshot')
    buffer=Buffer();listener=TransformListener(buffer,node)
    state={}
    node.create_subscription(String,'/toto/mapping/status',lambda m:state.update(status=json.loads(m.data)),10)
    node.create_subscription(OccupancyGrid,'/toto/mapping/map',lambda m:state.update(grid=m),
        QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
    end=time.monotonic()+8
    try:
        while time.monotonic()<end:
            rclpy.spin_once(node,timeout_sec=.1)
            if 'status' in state and state['status']['phase']!='mapping':raise RuntimeError(state['status'])
            if 'grid' not in state or 'status' not in state:continue
            try:
                tf=buffer.lookup_transform('toto_map','base_footprint',rclpy.time.Time())
                odom=buffer.lookup_transform('toto_mapping_odom','base_footprint',rclpy.time.Time())
            except Exception:continue
            def pose(t):
                q=t.transform.rotation;p=t.transform.translation
                stamp=t.header.stamp.sec+t.header.stamp.nanosec/1e9
                return dict(x_m=p.x,y_m=p.y,yaw_deg=math.degrees(math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))),age_s=time.time()-stamp)
            mapped=pose(tf);wheel=pose(odom)
            if not(-.5<mapped['age_s']<1 and -.5<wheel['age_s']<1):continue
            grid=state['grid'];res=grid.info.resolution;p=grid.info.origin.position
            points=[[p.x+(i%grid.info.width+.5)*res,p.y+(i//grid.info.width+.5)*res]
                for i,value in enumerate(grid.data) if value>50]
            return dict(time_s=time.time(),status=state['status'],map_pose=mapped,wheel_pose=wheel,
                map=dict(width=grid.info.width,height=grid.info.height,resolution=res,
                    known_cells=sum(v>=0 for v in grid.data),occupied_points=points))
        raise RuntimeError('No fresh map/pose within eight seconds')
    finally:node.destroy_node();rclpy.shutdown()

if __name__=='__main__':print(json.dumps(snapshot()))
