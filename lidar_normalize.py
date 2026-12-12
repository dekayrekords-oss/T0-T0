"""Resample LD19 revolutions to fixed angular geometry for Karto/SLAM.

Input driver uses inclusive 0..2*pi endpoints with a variable number of rays.
Nearest angular sample is retained (including invalid values); no interpolation
across obstacle edges and no invented max-range/free-space returns.
"""
import copy
import math

INTERVALS=450

def normalize(scan):
    n=len(scan.ranges)
    values=(scan.angle_min,scan.angle_max,scan.angle_increment,scan.time_increment,
            scan.scan_time,scan.range_min,scan.range_max)
    if not all(math.isfinite(v) for v in values):raise ValueError('Nonfinite lidar geometry')
    if not 361<=n<=721 or scan.angle_increment<=0:raise ValueError('Invalid lidar ray count/step')
    if abs(scan.angle_min)>1e-5 or abs(scan.angle_max-2*math.pi)>1e-5:
        raise ValueError('Expected inclusive LD19 0..2pi scan')
    if abs((n-1)*scan.angle_increment-(scan.angle_max-scan.angle_min))>1e-4:
        raise ValueError('Lidar count disagrees with angular metadata')
    if scan.time_increment<0 or not 0<scan.scan_time<1 or not 0<=scan.range_min<scan.range_max:
        raise ValueError('Invalid lidar timing/range limits')
    duration=scan.time_increment*(n-1)
    if duration>scan.scan_time*1.1:raise ValueError('Lidar ray timing exceeds revolution')
    if scan.intensities and len(scan.intensities)!=n:raise ValueError('Mismatched lidar intensities')
    indexes=[int(math.floor(i*(n-1)/INTERVALS+.5)) for i in range(INTERVALS+1)]
    out=copy.deepcopy(scan)
    out.angle_min=0.;out.angle_max=2*math.pi;out.angle_increment=2*math.pi/INTERVALS
    out.time_increment=duration/INTERVALS
    out.ranges=[scan.ranges[i] for i in indexes]
    out.intensities=[scan.intensities[i] for i in indexes] if scan.intensities else []
    return out
