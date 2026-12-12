"""Pure, bounded grid route planning (geometry evidence only; never motion authority)."""
import heapq
import math

import navigation_path_guard as guard

MAX_ROUTE_M = 1.524
MAX_EXPANSIONS = 20000
MAX_CELLS = 200000
MAX_SEARCH_CHECKS = 500000
# Search-pruning arithmetic roundoff only. Final distance accounting is strict.
DISTANCE_EPS = 1e-12


def _finite_pose(p):
    return isinstance(p, (tuple, list)) and len(p) == 3 and all(guard.number(x) for x in p)


def plan_route(grid, footprint, start, goal, *, expected_session, expected_frame='toto_map',
               clearance_m=.05, used_distance_m=0., remaining_budget_m=None):
    """Plan a known-free 4-neighbor route, returning evidence and no authority."""
    out = dict(route_found=False, motion_authorized=False, poses=[], planned_length_m=0.,
               reason='', expansions=0, cell_checks=0,
               limitation='Model-space distance budget only; not a calibrated physical geofence, tether, or e-stop')
    try:
        if not _finite_pose(start) or not _finite_pose(goal):
            raise ValueError('Malformed start or goal pose')
        if any(not -math.pi <= p[2] <= math.pi for p in (start, goal)):
            raise ValueError('Start/goal yaw must be canonical')
        if type(used_distance_m) not in (int, float) or not math.isfinite(used_distance_m) or used_distance_m < 0:
            raise ValueError('Invalid used distance budget')
        if remaining_budget_m is None:
            remaining_budget_m = MAX_ROUTE_M - used_distance_m
        if type(remaining_budget_m) not in (int, float) or not math.isfinite(remaining_budget_m) or remaining_budget_m < 0:
            raise ValueError('Invalid remaining distance budget')
        if (used_distance_m > MAX_ROUTE_M or remaining_budget_m > MAX_ROUTE_M or
                used_distance_m + remaining_budget_m > MAX_ROUTE_M):
            raise ValueError('Distance budget exceeds 1.524 m bound')
        vertices, _, radius, origin, width, height, resolution, cells = guard.contract(
            grid, footprint, {'session': expected_session, 'frame_id': expected_frame, 'poses':[start]},
            expected_session, expected_frame, clearance_m)
        if width * height > MAX_CELLS:
            raise ValueError('Planner cell bound exceeded')
        ox, oy, oyaw = origin
        co, so = math.cos(oyaw), math.sin(oyaw)
        def to_cell(p):
            dx, dy = p[0]-ox, p[1]-oy
            mx, my = co*dx + so*dy, -so*dx + co*dy
            c, r = math.floor(mx/resolution), math.floor(my/resolution)
            if not (0 <= c < width and 0 <= r < height): raise ValueError('Start/goal outside map bounds')
            return c, r
        def world(cell):
            c, r = cell
            mx, my = (c+.5)*resolution, (r+.5)*resolution
            return (ox + co*mx - so*my, oy + so*mx + co*my)
        s_cell, g_cell = to_cell(start), to_cell(goal)
        # Known-free-only: every occupancy other than exactly zero is blocked.
        def free(cell):
            c, r = cell
            return cells[r*width+c] == 0
        if not free(s_cell) or not free(g_cell): raise ValueError('Occupied or unknown start/goal cell')
        # Conservative circular footprint test for search candidates.
        inflate = radius + clearance_m + math.sqrt(2)*resolution
        safe_cache = {}
        def safe(cell):
            if cell in safe_cache:
                return safe_cache[cell]
            c, r = cell
            x, y = (c+.5)*resolution, (r+.5)*resolution
            if min(x, y, width*resolution-x, height*resolution-y) <= radius+clearance_m+resolution*.5:
                safe_cache[cell] = False
                return False
            span = math.ceil(inflate/resolution)
            for rr in range(max(0, r-span), min(height-1, r+span)+1):
                for cc in range(max(0, c-span), min(width-1, c+span)+1):
                    if out['cell_checks'] >= MAX_SEARCH_CHECKS:
                        raise ValueError('Planner collision-check budget exceeded')
                    out['cell_checks'] += 1
                    if cells[rr*width+cc] != 0 and math.hypot(c-cc, r-rr)*resolution <= inflate:
                        safe_cache[cell] = False
                        return False
            safe_cache[cell] = True
            return True
        if not safe(s_cell) or not safe(g_cell): raise ValueError('Footprint cannot fit at start/goal')
        direct_start = math.dist(start[:2], world(s_cell)) if s_cell != g_cell else 0.
        direct_goal = math.dist(goal[:2], world(g_cell)) if s_cell != g_cell else math.dist(start[:2], goal[:2])
        if s_cell == g_cell:
            poses = [start] if start == goal else [start, goal]
            length = math.dist(start[:2], goal[:2])
            if length > remaining_budget_m: raise ValueError('Route exceeds remaining distance budget')
            checked = guard.check_path(grid, footprint, {'session':expected_session,'frame_id':expected_frame,'poses':poses}, expected_session=expected_session, expected_frame=expected_frame, clearance_m=clearance_m)
            if not checked.get('path_geometry_clear'): raise ValueError(checked.get('reason','Final path rejected'))
            out.update(route_found=True, poses=poses, planned_length_m=length, final_sweep_cell_checks=checked.get('cell_checks',0), reason='Route verified by swept-footprint geometry')
            return out
        if direct_start + direct_goal > remaining_budget_m + DISTANCE_EPS: raise ValueError('Route exceeds remaining distance budget')
        def h(cell): return abs(cell[0]-g_cell[0])+abs(cell[1]-g_cell[1])
        # Integer edge counts avoid accumulating grid-resolution roundoff.
        q=[(h(s_cell), 0, s_cell)]; best={s_cell:0}; prev={}; expansions=0
        goal_reached = False
        while q and expansions < MAX_EXPANSIONS:
            _, cost, cell = heapq.heappop(q)
            if cost != best.get(cell): continue
            expansions += 1
            if cell == g_cell:
                goal_reached = True
                break
            for nxt in ((cell[0]+1,cell[1]),(cell[0],cell[1]+1),(cell[0]-1,cell[1]),(cell[0],cell[1]-1)):
                if not (0 <= nxt[0] < width and 0 <= nxt[1] < height) or not free(nxt) or not safe(nxt): continue
                nc=cost+1
                if nc*resolution + direct_start + direct_goal > remaining_budget_m + DISTANCE_EPS: continue
                if nc < best.get(nxt, float('inf')): best[nxt]=nc; prev[nxt]=cell; heapq.heappush(q,(nc+h(nxt),nc,nxt))
        out['expansions'] = expansions
        if not goal_reached:
            raise ValueError('Planner expansion budget exceeded' if q else 'No route within bounds or distance budget')
        cells_path=[]; cur=g_cell
        while cur != s_cell: cells_path.append(cur); cur=prev[cur]
        cells_path.append(s_cell); cells_path.reverse()
        # Retain endpoints/corners, not every collinear grid cell. This does not
        # skip collision validation: check_path still validates the full sweep
        # and its own cumulative resource bounds (never split to evade them).
        cells_path = [cell for i, cell in enumerate(cells_path)
                      if i == 0 or i == len(cells_path)-1 or
                      (cell[0]-cells_path[i-1][0], cell[1]-cells_path[i-1][1]) !=
                      (cells_path[i+1][0]-cell[0], cells_path[i+1][1]-cell[1])]
        poses=[start]
        for i, cell in enumerate(cells_path):
            x,y=world(cell)
            nxt=world(cells_path[i+1]) if i+1 < len(cells_path) else goal[:2]
            yaw = math.atan2(nxt[1]-y,nxt[0]-x) if (x,y) != tuple(nxt) else goal[2]
            poses.append((x,y,yaw))
        poses.append(goal)
        length=math.fsum(math.dist(a[:2],b[:2]) for a,b in zip(poses,poses[1:]))
        if length > remaining_budget_m or used_distance_m + length > MAX_ROUTE_M:
            raise ValueError('Route exceeds remaining distance budget')
        checked=guard.check_path(grid, footprint, {'session':expected_session,'frame_id':expected_frame,'poses':poses}, expected_session=expected_session, expected_frame=expected_frame, clearance_m=clearance_m)
        out['final_sweep_cell_checks']=checked.get('cell_checks',0)
        if not checked.get('path_geometry_clear'): raise ValueError(checked.get('reason','Final path rejected'))
        out.update(route_found=True, poses=poses, planned_length_m=length, reason='Route verified by swept-footprint geometry')
    except Exception as e:
        out['reason']=str(e)
    return out
