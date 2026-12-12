#!/usr/bin/env python3
"""Real-time 2D LiDAR + Kinect 3D Depth Occupancy Grid House Mapper for Toto."""

import heapq
import json
import math
import os
import time


def _wrap_angle(rad):
    return (rad + math.pi) % (2.0 * math.pi) - math.pi


def analyze_lidar_sectors(scan):
    """Compute directional clearance statistics from 360-deg /scan LaserScan dict."""
    if not isinstance(scan, dict):
        return dict(
            front_min_m=0.0,
            rear_min_m=0.0,
            all_min_m=0.0,
            front_left_p25_m=1.5,
            front_right_p25_m=1.5,
            left_p25_m=1.5,
            right_p25_m=1.5,
            best_open_angle_deg=0.0,
        )
    rays = scan.get('ranges') or []
    a_min = float(scan.get('angle_min', 0.0))
    a_inc = float(scan.get('angle_increment', 0.01387))
    front = []
    rear = []
    all_valid = []
    fl = []
    fr = []
    left_s = []
    right_s = []
    sector_bins = {}

    for i, r in enumerate(rays):
        if not isinstance(r, (int, float)) or isinstance(r, bool) or not math.isfinite(r) or r <= 0.05:
            continue
        r_f = float(r)
        all_valid.append(r_f)
        ang = _wrap_angle(a_min + i * a_inc)
        deg = math.degrees(ang)
        if abs(deg) <= 58.0:
            front.append(r_f)
        if abs(deg) >= 122.0:
            rear.append(r_f)
        if 15.0 <= deg <= 75.0:
            fl.append(min(r_f, 6.0))
        elif -75.0 <= deg <= -15.0:
            fr.append(min(r_f, 6.0))
        if 60.0 <= deg <= 135.0:
            left_s.append(min(r_f, 6.0))
        elif -135.0 <= deg <= -60.0:
            right_s.append(min(r_f, 6.0))
        b = int(round(deg / 30.0)) * 30
        if b == -180:
            b = 180
        sector_bins.setdefault(b, []).append(min(r_f, 6.0))

    def _p25(vals, default=1.5):
        if not vals:
            return default
        s = sorted(vals)
        return round(float(s[max(0, min(len(s) - 1, int(len(s) * 0.25)))]), 3)

    best_deg = 0.0
    best_score = -1.0
    for b_deg, vals in sector_bins.items():
        if abs(b_deg) > 150:
            continue
        p25 = _p25(vals, 0.5)
        score = p25 - 0.004 * abs(b_deg)
        if score > best_score:
            best_score = score
            best_deg = float(b_deg)

    return dict(
        front_min_m=round(min(front, default=min(all_valid, default=0.0)), 4),
        rear_min_m=round(min(rear, default=min(all_valid, default=0.0)), 4),
        all_min_m=round(min(all_valid, default=0.0), 4),
        front_left_p25_m=_p25(fl, 1.5),
        front_right_p25_m=_p25(fr, 1.5),
        left_p25_m=_p25(left_s, 1.5),
        right_p25_m=_p25(right_s, 1.5),
        best_open_angle_deg=best_deg,
    )


class HouseOccupancyMapper:
    """2D log-odds occupancy grid mapper fusing 360-deg LiDAR, Kinect floor/obstacles, and wheel+gyro pose."""

    def __init__(self, *, resolution_m=0.05, size_cells=340, persist_path=None, boot_id=None):
        self.res = float(resolution_m)
        self.size = int(size_cells)
        self.half = self.size // 2
        self.persist_path = persist_path
        self.boot_id = boot_id
        self.grid = [[0.0 for _ in range(self.size)] for _ in range(self.size)]
        self.visited_cells = set()
        self.x_m = 0.0
        self.y_m = 0.0
        self.yaw_rad = 0.0
        self.dock_pose = dict(x_m=0.0, y_m=0.0, yaw_deg=0.0, source='origin')
        self.named_places = {}
        self.poses = [dict(segment=0, x_m=0.0, y_m=0.0, yaw_deg=0.0, mode='START')]
        self.last_scan_world_pts = []
        self.last_planned_path = []
        self.last_frontier_goal = None
        self.last_scan_match = None
        if persist_path and os.path.isfile(persist_path):
            try:
                with open(persist_path) as pf:
                    st = json.load(pf)
                old_size = int(st.get('size', 0))
                if old_size > 0:
                    if old_size == self.size:
                        self.grid = st['grid']
                        self.visited_cells = {tuple(c) for c in st.get('visited_cells', [])}
                    elif old_size < self.size and isinstance(st.get('grid'), list):
                        pad = (self.size - old_size) // 2
                        old_g = st['grid']
                        for yy in range(min(old_size, len(old_g))):
                            row = old_g[yy]
                            for xx in range(min(old_size, len(row))):
                                self.grid[yy + pad][xx + pad] = float(row[xx])
                        self.visited_cells = {(int(c[0]) + pad, int(c[1]) + pad) for c in st.get('visited_cells', [])}
                    self.x_m = float(st.get('x_m', 0.0))
                    self.y_m = float(st.get('y_m', 0.0))
                    self.yaw_rad = float(st.get('yaw_rad', 0.0))
                    if isinstance(st.get('dock_pose'), dict):
                        self.dock_pose = dict(st['dock_pose'])
                    if isinstance(st.get('named_places'), dict):
                        self.named_places = dict(st['named_places'])
                    self.poses = list(st.get('poses', self.poses))
            except Exception:
                pass
        if persist_path:
            mem_file = os.path.join(os.path.dirname(persist_path), 'toto-learned-memory.json')
            if os.path.isfile(mem_file):
                try:
                    with open(mem_file) as mf:
                        mem = json.load(mf)
                    for k, v in (mem.get('places') or {}).items():
                        if isinstance(v, dict) and 'x_m' in v and 'y_m' in v:
                            self.named_places[str(k)] = dict(
                                label=str(v.get('label', k)),
                                x_m=float(v['x_m']),
                                y_m=float(v['y_m']),
                                yaw_deg=float(v.get('yaw_deg', 0.0)),
                            )
                except Exception:
                    pass

    def mark_dock_here(self, *, source='dock', reset_origin=False):
        if reset_origin:
            if len(self.visited_cells) > 50 and isinstance(self.dock_pose, dict):
                self.x_m = float(self.dock_pose.get('x_m', 0.0))
                self.y_m = float(self.dock_pose.get('y_m', 0.0))
                self.yaw_rad = math.radians(float(self.dock_pose.get('yaw_deg', 0.0)))
                self.poses.append(dict(
                    segment=len(self.poses),
                    x_m=round(self.x_m, 4),
                    y_m=round(self.y_m, 4),
                    yaw_deg=round(math.degrees(self.yaw_rad), 2),
                    mode='DOCK_START',
                ))
                return self.dock_pose
            self.grid = [[0.0 for _ in range(self.size)] for _ in range(self.size)]
            self.visited_cells = set()
            self.x_m = 0.0
            self.y_m = 0.0
            self.yaw_rad = 0.0
            self.poses = [dict(segment=0, x_m=0.0, y_m=0.0, yaw_deg=0.0, mode='DOCK_START')]
        self.dock_pose = dict(
            x_m=round(self.x_m, 4),
            y_m=round(self.y_m, 4),
            yaw_deg=round(math.degrees(self.yaw_rad), 2),
            source=str(source),
        )
        return self.dock_pose

    def mark_place_here(self, key, label=None):
        norm_key = str(key).strip().lower()
        rec = dict(
            label=str(label or key).strip(),
            x_m=round(self.x_m, 4),
            y_m=round(self.y_m, 4),
            yaw_deg=round(math.degrees(self.yaw_rad), 2),
        )
        self.named_places[norm_key] = rec
        return rec

    def world_to_cell(self, x_m, y_m):
        cx = int(round(self.half + x_m / self.res))
        cy = int(round(self.half - y_m / self.res))
        return cx, cy

    def cell_to_world(self, cx, cy):
        wx = round((float(cx) - self.half) * self.res, 4)
        wy = round((self.half - float(cy)) * self.res, 4)
        return wx, wy

    def plan_astar_waypoint(self, goal_x_m, goal_y_m, *, lookahead_m=1.10):
        """Plan an obstacle-avoiding A* path on the 2D occupancy grid and return a lookahead waypoint."""
        sx, sy = self.world_to_cell(self.x_m, self.y_m)
        gx, gy = self.world_to_cell(goal_x_m, goal_y_m)
        sx = max(0, min(self.size - 1, sx))
        sy = max(0, min(self.size - 1, sy))
        gx = max(0, min(self.size - 1, gx))
        gy = max(0, min(self.size - 1, gy))
        if (sx, sy) == (gx, gy):
            self.last_planned_path = [(round(self.x_m, 4), round(self.y_m, 4)), (round(float(goal_x_m), 4), round(float(goal_y_m), 4))]
            return dict(
                waypoint_x_m=round(float(goal_x_m), 4),
                waypoint_y_m=round(float(goal_y_m), 4),
                path_world=self.last_planned_path,
                astar_used=False,
            )

        # Build inflated obstacle map (2 cells = 0.10m hard block, 4 cells = 0.20m soft penalty)
        blocked = set()
        penalty = {}
        for y in range(self.size):
            row = self.grid[y]
            for x in range(self.size):
                if row[x] >= 0.55:
                    for dy in range(-4, 5):
                        ny = y + dy
                        if not (0 <= ny < self.size):
                            continue
                        for dx in range(-4, 5):
                            nx = x + dx
                            if not (0 <= nx < self.size):
                                continue
                            d2 = dx * dx + dy * dy
                            if d2 <= 4:
                                blocked.add((nx, ny))
                            elif d2 <= 16:
                                penalty[(nx, ny)] = max(penalty.get((nx, ny), 0.0), 3.5)

        # Ensure start and goal neighborhoods are navigable
        for cx0, cy0 in ((sx, sy), (gx, gy)):
            for dy in range(-3, 4):
                for dx in range(-3, 4):
                    blocked.discard((cx0 + dx, cy0 + dy))

        neighbors = (
            (-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (1, 1, 1.4142),
        )
        open_heap = [(math.hypot(gx - sx, gy - sy), 0.0, sx, sy)]
        came_from = {}
        g_score = {(sx, sy): 0.0}
        found = False
        expansions = 0
        max_expansions = 14000

        while open_heap and expansions < max_expansions:
            _, g_cur, cx, cy = heapq.heappop(open_heap)
            if (cx, cy) == (gx, gy):
                found = True
                break
            if g_cur > g_score.get((cx, cy), 1e18) + 1e-6:
                continue
            expansions += 1
            for dx, dy, step_c in neighbors:
                nx, ny = cx + dx, cy + dy
                if not (0 <= nx < self.size and 0 <= ny < self.size):
                    continue
                if (nx, ny) in blocked:
                    continue
                lo = self.grid[ny][nx]
                cell_mult = 1.0 if lo <= -0.20 else (1.65 if lo < 0.55 else 8.0)
                ng = g_cur + step_c * cell_mult + penalty.get((nx, ny), 0.0)
                if ng + 1e-6 < g_score.get((nx, ny), 1e18):
                    g_score[(nx, ny)] = ng
                    came_from[(nx, ny)] = (cx, cy)
                    f_est = ng + math.hypot(gx - nx, gy - ny)
                    heapq.heappush(open_heap, (f_est, ng, nx, ny))

        if not found:
            self.last_planned_path = [(round(self.x_m, 4), round(self.y_m, 4)), (round(float(goal_x_m), 4), round(float(goal_y_m), 4))]
            return dict(
                waypoint_x_m=round(float(goal_x_m), 4),
                waypoint_y_m=round(float(goal_y_m), 4),
                path_world=self.last_planned_path,
                astar_used=False,
            )

        cells_rev = [(gx, gy)]
        cur = (gx, gy)
        while cur in came_from:
            cur = came_from[cur]
            cells_rev.append(cur)
        cells_path = list(reversed(cells_rev))
        world_path = [self.cell_to_world(cx, cy) for (cx, cy) in cells_path]
        if world_path:
            world_path[0] = (round(self.x_m, 4), round(self.y_m, 4))
            world_path[-1] = (round(float(goal_x_m), 4), round(float(goal_y_m), 4))
        self.last_planned_path = world_path

        # Pick carrot waypoint at lookahead_m along the A* path
        wp_x, wp_y = float(goal_x_m), float(goal_y_m)
        accum_m = 0.0
        px0, py0 = self.x_m, self.y_m
        for wx, wy in world_path[1:]:
            seg = math.hypot(wx - px0, wy - py0)
            accum_m += seg
            px0, py0 = wx, wy
            if accum_m >= lookahead_m:
                wp_x, wp_y = wx, wy
                break
        return dict(
            waypoint_x_m=round(wp_x, 4),
            waypoint_y_m=round(wp_y, 4),
            path_world=world_path,
            astar_used=True,
        )

    def vector_to_goal(self, goal_x_m=None, goal_y_m=None, *, use_astar=True):
        dp = self.dock_pose or dict(x_m=0.0, y_m=0.0)
        gx = float(dp.get('x_m', 0.0) if goal_x_m is None else goal_x_m)
        gy = float(dp.get('y_m', 0.0) if goal_y_m is None else goal_y_m)
        dx = gx - self.x_m
        dy = gy - self.y_m
        dist_m = math.hypot(dx, dy)
        wp_x, wp_y = gx, gy
        astar_used = False
        if use_astar and dist_m >= 0.45:
            try:
                plan = self.plan_astar_waypoint(gx, gy, lookahead_m=1.10)
                wp_x = float(plan['waypoint_x_m'])
                wp_y = float(plan['waypoint_y_m'])
                astar_used = bool(plan.get('astar_used'))
            except Exception:
                wp_x, wp_y = gx, gy
        w_dx = wp_x - self.x_m
        w_dy = wp_y - self.y_m
        if math.hypot(w_dx, w_dy) < 1e-4:
            target_yaw_deg = math.degrees(self.yaw_rad)
            err_deg = 0.0
        else:
            target_yaw_deg = math.degrees(math.atan2(w_dy, w_dx))
            err_deg = math.degrees(_wrap_angle(math.atan2(w_dy, w_dx) - self.yaw_rad))
        return dict(
            goal_x_m=round(gx, 4),
            goal_y_m=round(gy, 4),
            waypoint_x_m=round(wp_x, 4),
            waypoint_y_m=round(wp_y, 4),
            planner='astar' if astar_used else 'direct',
            astar_used=astar_used,
            astar_path_len=len(self.last_planned_path),
            dist_m=round(dist_m, 4),
            distance_m=round(dist_m, 4),
            target_yaw_deg=round(target_yaw_deg, 2),
            heading_err_deg=round(err_deg, 2),
            turn_needed_deg=round(err_deg, 2),
        )

    def _in_bounds(self, cx, cy):
        return 0 <= cx < self.size and 0 <= cy < self.size

    def _bresenham(self, x0, y0, x1, y1):
        cells = []
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        x, y = x0, y0
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        if dx > dy:
            err = dx / 2.0
            while x != x1:
                cells.append((x, y))
                err -= dy
                if err < 0:
                    y += sy
                    err += dx
                x += sx
        else:
            err = dy / 2.0
            while y != y1:
                cells.append((x, y))
                err -= dx
                if err < 0:
                    x += sx
                    err += dy
                y += sy
        return cells

    def update_pose(self, dist_m, turn_deg, *, segment_index, mode):
        turn_rad = math.radians(float(turn_deg))
        mid_yaw = self.yaw_rad + 0.5 * turn_rad
        self.x_m += float(dist_m) * math.cos(mid_yaw)
        self.y_m += float(dist_m) * math.sin(mid_yaw)
        self.yaw_rad = _wrap_angle(self.yaw_rad + turn_rad)
        rcx, rcy = self.world_to_cell(self.x_m, self.y_m)
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                if dx * dx + dy * dy <= 9 and self._in_bounds(rcx + dx, rcy + dy):
                    self.visited_cells.add((rcx + dx, rcy + dy))
                    self.grid[rcy + dy][rcx + dx] = max(-4.0, min(4.0, self.grid[rcy + dy][rcx + dx] - 0.6))
        self.poses.append(dict(
            segment=int(segment_index),
            x_m=round(self.x_m, 4),
            y_m=round(self.y_m, 4),
            yaw_deg=round(math.degrees(self.yaw_rad), 2),
            mode=str(mode),
        ))

    def match_scan_to_map(self, scan, *, max_range_m=5.5, damping=0.65):
        """2-stage correlative 2D scan-to-map localization to correct wheel/gyro drift against established walls."""
        if not isinstance(scan, dict):
            return dict(applied=False, reason='no_scan')
        # Only run scan-matching when the map already has enough established wall cells
        occ_total = sum(1 for row in self.grid for v in row if v >= 0.45)
        if occ_total < 60:
            res = dict(applied=False, reason='map_bootstrap', occupied_cells=occ_total)
            self.last_scan_match = res
            return res

        rays = scan.get('ranges') or []
        a_min = float(scan.get('angle_min', 0.0))
        a_inc = float(scan.get('angle_increment', 0.01387))
        valid_rays = []
        for i in range(0, len(rays), 3):
            r = rays[i]
            if isinstance(r, (int, float)) and not isinstance(r, bool) and math.isfinite(r):
                if 0.18 <= r <= max_range_m:
                    valid_rays.append((float(r), a_min + i * a_inc))
        if len(valid_rays) < 25:
            res = dict(applied=False, reason='insufficient_rays', rays=len(valid_rays))
            self.last_scan_match = res
            return res

        size = self.size
        half = self.half
        inv_res = 1.0 / self.res
        grid = self.grid
        x0, y0, yaw0 = self.x_m, self.y_m, self.yaw_rad

        def _score_pose(dx_m, dy_m, dyaw_deg):
            px = x0 + dx_m
            py = y0 + dy_m
            pyaw = yaw0 + math.radians(dyaw_deg)
            score = 0.0
            wall_hits = 0
            for r, ang_b in valid_rays:
                ang = pyaw + ang_b
                wx = px + r * math.cos(ang)
                wy = py + r * math.sin(ang)
                cx = int(round(half + wx * inv_res))
                cy = int(round(half - wy * inv_res))
                if 1 <= cx < size - 1 and 1 <= cy < size - 1:
                    v0 = grid[cy][cx]
                    vn = max(grid[cy - 1][cx], grid[cy + 1][cx], grid[cy][cx - 1], grid[cy][cx + 1])
                    cell_val = max(v0, 0.55 * vn)
                    if cell_val >= 0.35:
                        score += min(cell_val, 3.0)
                        wall_hits += 1
                    elif v0 <= -0.60:
                        score -= 0.20
            reg = 0.75 * ((dx_m * dx_m + dy_m * dy_m) / 0.01) + 0.35 * ((dyaw_deg / 6.0) ** 2)
            return score - reg, wall_hits

        prior_score, prior_hits = _score_pose(0.0, 0.0, 0.0)
        best_score = prior_score
        best_hits = prior_hits
        best_pose = (0.0, 0.0, 0.0)

        # Stage 1: Coarse grid search (+/- 0.10 m, +/- 6.0 deg)
        for dyaw in (-6.0, -4.0, -2.0, 0.0, 2.0, 4.0, 6.0):
            for dx in (-0.10, -0.05, 0.0, 0.05, 0.10):
                for dy in (-0.10, -0.05, 0.0, 0.05, 0.10):
                    if dx == 0.0 and dy == 0.0 and dyaw == 0.0:
                        continue
                    sc, wh = _score_pose(dx, dy, dyaw)
                    if sc > best_score:
                        best_score = sc
                        best_hits = wh
                        best_pose = (dx, dy, dyaw)

        # Stage 2: Fine sub-cell refinement around Stage 1 winner (+/- 0.025 m, +/- 1.5 deg)
        bx, by, byaw = best_pose
        for dyaw in (byaw - 1.5, byaw - 0.75, byaw, byaw + 0.75, byaw + 1.5):
            for dx in (bx - 0.025, bx, bx + 0.025):
                for dy in (by - 0.025, by, by + 0.025):
                    sc, wh = _score_pose(dx, dy, dyaw)
                    if sc > best_score:
                        best_score = sc
                        best_hits = wh
                        best_pose = (dx, dy, dyaw)

        gain = round(best_score - prior_score, 3)
        dx_f, dy_f, dyaw_f = best_pose
        applied = False
        if best_hits >= 15 and gain >= 2.0 and (abs(dx_f) > 1e-4 or abs(dy_f) > 1e-4 or abs(dyaw_f) > 1e-3):
            self.x_m += damping * dx_f
            self.y_m += damping * dy_f
            self.yaw_rad = _wrap_angle(self.yaw_rad + math.radians(damping * dyaw_f))
            applied = True

        res = dict(
            applied=applied,
            dx_m=round(damping * dx_f if applied else 0.0, 4),
            dy_m=round(damping * dy_f if applied else 0.0, 4),
            dyaw_deg=round(damping * dyaw_f if applied else 0.0, 2),
            raw_best_dx_m=round(dx_f, 4),
            raw_best_dy_m=round(dy_f, 4),
            raw_best_dyaw_deg=round(dyaw_f, 2),
            wall_hits=best_hits,
            prior_wall_hits=prior_hits,
            score_gain=gain,
            sampled_rays=len(valid_rays),
        )
        self.last_scan_match = res
        return res

    def integrate_scan(self, scan, *, max_range_m=5.5, localize=True):
        if not isinstance(scan, dict):
            return
        if localize:
            try:
                self.match_scan_to_map(scan, max_range_m=max_range_m)
            except Exception:
                pass
        rays = scan.get('ranges') or []
        a_min = float(scan.get('angle_min', 0.0))
        a_inc = float(scan.get('angle_increment', 0.01387))
        rx, ry = self.world_to_cell(self.x_m, self.y_m)
        if not self._in_bounds(rx, ry):
            return
        self.visited_cells.add((rx, ry))
        scan_pts = []
        for i, r in enumerate(rays):
            if not isinstance(r, (int, float)) or isinstance(r, bool) or not math.isfinite(r):
                continue
            if r < 0.14 or r > 10.0:
                continue
            ang_w = self.yaw_rad + a_min + i * a_inc
            hit = r <= max_range_m
            r_eff = min(float(r), max_range_m)
            wx = self.x_m + r_eff * math.cos(ang_w)
            wy = self.y_m + r_eff * math.sin(ang_w)
            ex, ey = self.world_to_cell(wx, wy)
            for cx, cy in self._bresenham(rx, ry, ex, ey):
                if self._in_bounds(cx, cy):
                    self.grid[cy][cx] = max(-4.0, self.grid[cy][cx] - 0.32)
            if hit and self._in_bounds(ex, ey):
                self.grid[ey][ex] = min(4.5, self.grid[ey][ex] + 0.85)
                scan_pts.append((ex, ey))
        self.last_scan_world_pts = scan_pts

    def find_best_frontier_goal(self):
        """Find the best unexplored room/corridor frontier cluster and plan an A* waypoint toward it."""
        clusters = {}
        pose_pts = [(float(p.get('x_m', 0.0)), float(p.get('y_m', 0.0))) for p in self.poses[-40:]]
        for y in range(4, self.size - 4):
            row = self.grid[y]
            for x in range(4, self.size - 4):
                if row[x] > -0.35:
                    continue
                unk_n = 0
                obs_near = False
                for dy in (-2, -1, 0, 1, 2):
                    r_n = self.grid[y + dy]
                    for dx in (-2, -1, 0, 1, 2):
                        v_n = r_n[x + dx]
                        if v_n >= 0.50:
                            obs_near = True
                            break
                        if abs(dx) <= 1 and abs(dy) <= 1 and abs(v_n) < 0.12:
                            unk_n += 1
                    if obs_near:
                        break
                if obs_near or unk_n < 2:
                    continue
                wx, wy = self.cell_to_world(x, y)
                dist_robot = math.hypot(wx - self.x_m, wy - self.y_m)
                if dist_robot < 1.15 or dist_robot > 6.50:
                    continue
                if any(math.hypot(wx - px, wy - py) < 0.95 for px, py in pose_pts):
                    continue
                bkey = (x // 8, y // 8)
                clusters.setdefault(bkey, []).append((wx, wy, dist_robot))

        best_score = -1e9
        best_pt = None
        for pts in clusters.values():
            if len(pts) < 4:
                continue
            avg_x = sum(p[0] for p in pts) / len(pts)
            avg_y = sum(p[1] for p in pts) / len(pts)
            dist_r = math.hypot(avg_x - self.x_m, avg_y - self.y_m)
            heading_err = abs(math.degrees(_wrap_angle(math.atan2(avg_y - self.y_m, avg_x - self.x_m) - self.yaw_rad)))
            min_pose_d = min((math.hypot(avg_x - px, avg_y - py) for px, py in pose_pts), default=dist_r)
            score = (
                0.18 * min(len(pts), 22)
                + 0.45 * min(min_pose_d, 4.0)
                - 0.22 * abs(dist_r - 2.60)
                - 0.006 * heading_err
            )
            if score > best_score:
                best_score = score
                best_pt = (round(avg_x, 3), round(avg_y, 3), len(pts))

        if best_pt is None:
            self.last_frontier_goal = None
            return None
        fx, fy, fcount = best_pt
        self.last_frontier_goal = dict(x_m=fx, y_m=fy, cells=fcount, score=round(best_score, 3))
        vec = self.vector_to_goal(fx, fy, use_astar=True)
        vec['frontier_cells'] = fcount
        return vec

    def frontier_turn_bias(self):
        """Return (left_bonus, right_bonus) favoring unvisited open space ahead-left vs ahead-right + global A* frontier."""
        bonuses = [0.0, 0.0]
        for idx, sign in enumerate((1.0, -1.0)):
            unvisited_free = 0
            visited_penalty = 0
            for d_deg in (25.0, 45.0, 65.0):
                ang = self.yaw_rad + math.radians(sign * d_deg)
                for dist in (0.45, 0.80, 1.15, 1.50):
                    cx, cy = self.world_to_cell(
                        self.x_m + dist * math.cos(ang),
                        self.y_m + dist * math.sin(ang),
                    )
                    if not self._in_bounds(cx, cy):
                        continue
                    lo = self.grid[cy][cx]
                    if lo > 0.6:
                        break
                    if (cx, cy) in self.visited_cells:
                        visited_penalty += 1
                    elif lo < -0.2:
                        unvisited_free += 1
            bonuses[idx] = round(0.06 * unvisited_free - 0.10 * visited_penalty, 3)
        try:
            fvec = self.find_best_frontier_goal()
            if fvec is not None:
                ferr = float(fvec.get('turn_needed_deg', 0.0))
                if ferr >= 12.0:
                    bonuses[0] = round(bonuses[0] + 0.30, 3)
                    bonuses[1] = round(bonuses[1] - 0.10, 3)
                elif ferr <= -12.0:
                    bonuses[1] = round(bonuses[1] + 0.30, 3)
                    bonuses[0] = round(bonuses[0] - 0.10, 3)
        except Exception:
            pass
        return bonuses[0], bonuses[1]

    def metrics(self):
        free_cells = 0
        occ_cells = 0
        min_cx, max_cx = self.size, 0
        min_cy, max_cy = self.size, 0
        for y in range(self.size):
            row = self.grid[y]
            for x in range(self.size):
                v = row[x]
                if v < -0.25:
                    free_cells += 1
                    min_cx = min(min_cx, x)
                    max_cx = max(max_cx, x)
                    min_cy = min(min_cy, y)
                    max_cy = max(max_cy, y)
                elif v > 0.55:
                    occ_cells += 1
                    min_cx = min(min_cx, x)
                    max_cx = max(max_cx, x)
                    min_cy = min(min_cy, y)
                    max_cy = max(max_cy, y)
        span_x = round(max(0, max_cx - min_cx + 1) * self.res, 2) if (free_cells + occ_cells) > 0 else 0.0
        span_y = round(max(0, max_cy - min_cy + 1) * self.res, 2) if (free_cells + occ_cells) > 0 else 0.0
        v_dock = self.vector_to_goal(use_astar=False)
        return dict(
            resolution_m=self.res,
            grid_size=self.size,
            free_cells=free_cells,
            occupied_cells=occ_cells,
            free_area_m2=round(free_cells * (self.res ** 2), 2),
            explored_span_x_m=span_x,
            explored_span_y_m=span_y,
            robot_x_m=round(self.x_m, 4),
            robot_y_m=round(self.y_m, 4),
            robot_yaw_deg=round(math.degrees(self.yaw_rad), 2),
            dock_pose=self.dock_pose,
            named_places=self.named_places,
            dist_to_dock_m=v_dock['dist_m'],
            waypoints=len(self.poses),
            last_scan_match=self.last_scan_match,
        )

    def save_artifacts(self, out_dir, mission_id, *, total_distance_m=0.0, m18_v=0.0, roomba_v=0.0):
        os.makedirs(out_dir, exist_ok=True)
        m = self.metrics()
        scale = 3
        W = self.size * scale
        H = self.size * scale
        buf = bytearray(W * H * 3)

        # 1. Background + 1.0m coordinate grid
        grid_step_px = int(round(1.0 / self.res)) * scale
        center_px = self.half * scale
        for py in range(H):
            gy = py // scale
            row_lo = self.grid[gy]
            is_h_line = ((py - center_px) % grid_step_px == 0)
            row_off = py * W * 3
            for px in range(W):
                gx = px // scale
                lo = row_lo[gx]
                if lo <= -0.25:
                    # Explored Free Floor (Rich Teal/Cyan)
                    intensity = min(1.0, abs(lo) / 2.5)
                    r = int(28 + 26 * intensity)
                    g = int(76 + 68 * intensity)
                    b = int(78 + 64 * intensity)
                elif lo >= 0.55:
                    # Wall / Obstacle (Warm Amber / Coral)
                    intensity = min(1.0, lo / 3.0)
                    r = int(215 + 40 * intensity)
                    g = int(105 + 85 * intensity)
                    b = int(50 + 40 * intensity)
                else:
                    # Unexplored blueprint slate
                    if is_h_line or ((px - center_px) % grid_step_px == 0):
                        r, g, b = 30, 38, 52
                    else:
                        r, g, b = 18, 23, 33
                idx = row_off + px * 3
                buf[idx] = r
                buf[idx + 1] = g
                buf[idx + 2] = b

        def _set_px(px, py, r, g, b):
            if 0 <= px < W and 0 <= py < H:
                idx = (py * W + px) * 3
                buf[idx] = r
                buf[idx + 1] = g
                buf[idx + 2] = b

        def _draw_disc(cx_p, cy_p, rad_p, r, g, b):
            r2 = rad_p * rad_p
            for dy in range(-rad_p, rad_p + 1):
                for dx in range(-rad_p, rad_p + 1):
                    if dx * dx + dy * dy <= r2:
                        _set_px(cx_p + dx, cy_p + dy, r, g, b)

        def _draw_line(x0, y0, x1, y1, r, g, b, thickness=1):
            steps = max(abs(x1 - x0), abs(y1 - y0), 1)
            for s in range(steps + 1):
                px = int(round(x0 + (x1 - x0) * s / steps))
                py = int(round(y0 + (y1 - y0) * s / steps))
                if thickness <= 1:
                    _set_px(px, py, r, g, b)
                else:
                    _draw_disc(px, py, thickness, r, g, b)

        # 2. Highlight latest LiDAR scan endpoints in bright white-gold
        for gx, gy in self.last_scan_world_pts:
            _draw_disc(gx * scale + 1, gy * scale + 1, 2, 255, 235, 130)

        # 2b. Draw planned A* path if active
        if len(self.last_planned_path) >= 2:
            prev_ap = None
            for wx, wy in self.last_planned_path:
                cx, cy = self.world_to_cell(wx, wy)
                px, py = cx * scale + 1, cy * scale + 1
                if prev_ap is not None:
                    _draw_line(prev_ap[0], prev_ap[1], px, py, 185, 255, 95, thickness=1)
                prev_ap = (px, py)

        # 3. Draw trajectory path & waypoints
        prev_px = None
        for wp in self.poses:
            cx, cy = self.world_to_cell(wp['x_m'], wp['y_m'])
            px, py = cx * scale + 1, cy * scale + 1
            if prev_px is not None:
                _draw_line(prev_px[0], prev_px[1], px, py, 80, 225, 255, thickness=2)
            prev_px = (px, py)
        for i, wp in enumerate(self.poses):
            cx, cy = self.world_to_cell(wp['x_m'], wp['y_m'])
            px, py = cx * scale + 1, cy * scale + 1
            if i == 0:
                _draw_disc(px, py, 5, 70, 240, 130)
            else:
                _draw_disc(px, py, 3, 255, 255, 255)

        # 3b. Draw Charging Dock beacon marker
        dp = self.dock_pose or dict(x_m=0.0, y_m=0.0)
        dcx, dcy = self.world_to_cell(dp.get('x_m', 0.0), dp.get('y_m', 0.0))
        dpx, dpy = dcx * scale + 1, dcy * scale + 1
        _draw_disc(dpx, dpy, 11, 40, 235, 120)
        _draw_disc(dpx, dpy, 8, 16, 48, 30)
        _draw_disc(dpx, dpy, 4, 80, 255, 150)

        # 3c. Draw Named Room / Waypoint pins
        place_pins = []
        for pk, pv in sorted(self.named_places.items()):
            if pk == 'dock':
                continue
            pcx, pcy = self.world_to_cell(pv.get('x_m', 0.0), pv.get('y_m', 0.0))
            ppx, ppy = pcx * scale + 1, pcy * scale + 1
            _draw_disc(ppx, ppy, 8, 255, 195, 65)
            _draw_disc(ppx, ppy, 5, 45, 32, 18)
            _draw_disc(ppx, ppy, 2, 255, 225, 120)
            place_pins.append((ppx, ppy, str(pv.get('label', pk)).upper()))

        # 3d. Draw Active Unexplored Frontier Target
        if isinstance(self.last_frontier_goal, dict) and 'x_m' in self.last_frontier_goal:
            fcx, fcy = self.world_to_cell(self.last_frontier_goal['x_m'], self.last_frontier_goal['y_m'])
            fpx, fpy = fcx * scale + 1, fcy * scale + 1
            _draw_disc(fpx, fpy, 7, 235, 95, 255)
            _draw_disc(fpx, fpy, 4, 38, 18, 48)
            _draw_disc(fpx, fpy, 2, 250, 160, 255)
            place_pins.append((fpx, fpy, 'FRONTIER'))

        # 4. Draw Toto's current robot body + heading arrow
        rcx, rcy = self.world_to_cell(self.x_m, self.y_m)
        rpx, rpy = rcx * scale + 1, rcy * scale + 1
        _draw_disc(rpx, rpy, 10, 0, 195, 255)
        _draw_disc(rpx, rpy, 7, 15, 35, 55)
        hx = int(round(rpx + 18 * math.cos(self.yaw_rad)))
        hy = int(round(rpy - 18 * math.sin(self.yaw_rad)))
        _draw_line(rpx, rpy, hx, hy, 255, 240, 90, thickness=2)

        ppm_path = os.path.join(out_dir, f'mission-{mission_id}-map.ppm')
        with open(ppm_path, 'wb') as f:
            f.write(f'P6\n{W} {H}\n255\n'.encode('ascii') + bytes(buf))

        png_path = os.path.join(out_dir, f'mission-{mission_id}-map.png')
        latest_png = os.path.join(out_dir, 'latest-house-map.png')
        try:
            import cv2
            import numpy as np
            img_rgb = np.frombuffer(bytes(buf), dtype=np.uint8).reshape((H, W, 3))
            img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
            cv2.rectangle(img_bgr, (0, 0), (W, 64), (16, 20, 28), -1)
            t1 = (f'TOTO AUTONOMOUS HOUSE MAP | mission={mission_id[:8]} | '
                  f'segs={len(self.poses)-1} | dist={total_distance_m:.2f}m | dock_dist={m["dist_to_dock_m"]:.2f}m')
            t2 = (f'Mapped Floor: {m["free_area_m2"]:.2f} m^2 ({m["explored_span_x_m"]:.1f}m x {m["explored_span_y_m"]:.1f}m) | '
                  f'Walls: {m["occupied_cells"]} pts | Pose: ({self.x_m:+.2f}m, {self.y_m:+.2f}m, {math.degrees(self.yaw_rad):+.0f} deg) | '
                  f'M18={m18_v:.2f}V')
            cv2.putText(img_bgr, t1, (14, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.54, (110, 235, 255), 1, cv2.LINE_AA)
            cv2.putText(img_bgr, t2, (14, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.47, (220, 230, 240), 1, cv2.LINE_AA)
            if 10 <= dpx < W - 45 and 70 <= dpy < H - 10:
                cv2.putText(img_bgr, 'DOCK', (dpx + 13, dpy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (100, 255, 160), 1, cv2.LINE_AA)
            for ppx, ppy, plabel in place_pins:
                if 10 <= ppx < W - 75 and 70 <= ppy < H - 10:
                    cv2.putText(img_bgr, plabel[:16], (ppx + 11, ppy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.39, (90, 215, 255), 1, cv2.LINE_AA)
            cv2.imwrite(png_path, img_bgr)
            cv2.imwrite(latest_png, img_bgr)
        except Exception:
            png_path = None

        json_payload = dict(
            schema='toto-house-map-v1',
            mission_id=mission_id,
            updated_at=time.time(),
            metrics=m,
            poses=self.poses,
            map_ppm=os.path.basename(ppm_path),
            map_png=os.path.basename(png_path) if png_path else None,
        )
        json_path = os.path.join(out_dir, f'mission-{mission_id}-map.json')
        latest_json = os.path.join(out_dir, 'latest-house-map.json')
        for p in (json_path, latest_json):
            with open(p, 'w') as jf:
                json.dump(json_payload, jf, indent=1)
        if self.persist_path:
            try:
                with open(self.persist_path, 'w') as pf:
                    json.dump(dict(
                        boot_id=self.boot_id,
                        size=self.size,
                        resolution_m=self.res,
                        x_m=self.x_m,
                        y_m=self.y_m,
                        yaw_rad=self.yaw_rad,
                        dock_pose=self.dock_pose,
                        named_places=self.named_places,
                        poses=self.poses,
                        visited_cells=[list(c) for c in self.visited_cells],
                        grid=self.grid,
                    ), pf)
            except Exception:
                pass
        return json_payload
