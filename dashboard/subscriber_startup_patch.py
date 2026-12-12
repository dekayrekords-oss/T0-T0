"""Pure, fail-closed transformer for the captured dashboard startup source."""

import hashlib

_SOURCE_SHA256 = "fb84630b797fee59174e6da8f9cb34fba4119d70b124b6376ca54cc549de5dfb"


_REPLACEMENTS = (
    (b"import subprocess\n", b""),
    (b"    processes = []\n    logs = []\n    commands = []\n    if os.path.exists('/dev/kinect-camera'):\n        commands.append(('kinect', ['ros2', 'run', 'kinect_ros2', 'kinect_ros2_node']))\n    if os.path.exists('/dev/ld19'):\n        commands.append(('lidar', ['ros2', 'run', 'ldlidar_stl_ros2', 'ldlidar_stl_ros2_node', '--ros-args',\n                        '-p', 'product_name:=LDLiDAR_LD19', '-p', 'topic_name:=scan', '-p', 'frame_id:=ld19',\n                        '-p', 'port_name:=/dev/ld19', '-p', 'port_baudrate:=230400', '-p', 'laser_scan_dir:=true',\n                        '-p', 'enable_angle_crop_func:=false', '-p', 'angle_crop_min:=135.0', '-p', 'angle_crop_max:=225.0']))\n",
     b""),
    (b"        for name, command in commands:\n            log = open(LOGS / ('dashboard-'+name+'.log'), 'a')\n            logs.append(log)\n            processes.append(subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True))\n", b""),
    (b"        server.server_close()\n        for process in processes:\n            if process.poll() is None:\n                os.killpg(process.pid, signal.SIGTERM)\n        for process in processes:\n            try:\n                process.wait(timeout=5)\n            except subprocess.TimeoutExpired:\n                os.killpg(process.pid, signal.SIGKILL)\n                process.wait()\n        for log in logs:\n            log.close()\n", b"        server.server_close()\n"),
)


def build_candidate(source_bytes: bytes) -> bytes:
    """Return the subscriber-only startup candidate, or raise on source drift."""
    if not isinstance(source_bytes, bytes):
        raise TypeError("source_bytes must be bytes")
    if hashlib.sha256(source_bytes).hexdigest() != _SOURCE_SHA256:
        raise ValueError("unexpected production source")
    candidate = source_bytes
    for old, new in _REPLACEMENTS:
        count = candidate.count(old)
        if count != 1:
            raise ValueError("startup source anchor missing or duplicated")
        candidate = candidate.replace(old, new, 1)
    compile(candidate, "<subscriber-startup-candidate>", "exec")
    return candidate

