"""Metre-based geometry, circular body clearance and verified visibility paths."""

import math
from collections import OrderedDict
import numpy as np
import shapely
from shapely.geometry import Point, box
from shapely.ops import unary_union
from shapely.ops import nearest_points

from .models import Rectangle
from .navigation import VisibilityRouter

EPS = 1e-9


class Geometry:
    def __init__(self, scenario, open_ids):
        self.scenario = scenario
        self.open_ids = frozenset(open_ids)
        walls = list(scenario.walls)
        for exit_ in scenario.exits:
            if exit_.exit_id not in self.open_ids:
                walls.append(self.portal_rectangle(exit_))
        self.walls = tuple(walls)
        self.boxes = np.array([
            (w.left_m, w.top_m, w.right_m, w.bottom_m) for w in walls
        ], dtype=float).reshape((-1, 4))
        area = box(0, 0, scenario.width_m, scenario.height_m)
        extensions = []
        for exit_ in scenario.exits:
            if exit_.exit_id in self.open_ids:
                extensions.append(self.outside_rectangle(exit_))
        area = unary_union([area, *extensions])
        self.walkable = area.difference(unary_union([box(*bounds) for bounds in self.boxes]))
        shapely.prepare(self.walkable)
        self.boundary = self.walkable.boundary
        self.routes = {}
        self.route_plans = {}
        self.route_cache = OrderedDict()
        self.route_cache_limit = 4096
        self.exits = {exit_.exit_id: exit_ for exit_ in scenario.exits}

    def portal_rectangle(self, exit_):
        w, h, depth = self.scenario.width_m, self.scenario.height_m, exit_.depth_m
        if exit_.side == "top":
            return Rectangle(exit_.start_m, 0, exit_.end_m, depth)
        if exit_.side == "bottom":
            return Rectangle(exit_.start_m, h - depth, exit_.end_m, h)
        if exit_.side == "left":
            return Rectangle(0, exit_.start_m, depth, exit_.end_m)
        return Rectangle(w - depth, exit_.start_m, w, exit_.end_m)

    def outside_rectangle(self, exit_):
        w, h = self.scenario.width_m, self.scenario.height_m
        if exit_.side == "top":
            return box(exit_.start_m, -3, exit_.end_m, 0.01)
        if exit_.side == "bottom":
            return box(exit_.start_m, h - 0.01, exit_.end_m, h + 3)
        if exit_.side == "left":
            return box(-3, exit_.start_m, 0.01, exit_.end_m)
        return box(w - 0.01, exit_.start_m, w + 3, exit_.end_m)

    def goal(self, exit_, radius, extra=0.03):
        middle = (exit_.start_m + exit_.end_m) / 2
        outside = radius + extra
        if exit_.side == "top":
            return np.array((middle, -outside))
        if exit_.side == "bottom":
            return np.array((middle, self.scenario.height_m + outside))
        if exit_.side == "left":
            return np.array((-outside, middle))
        return np.array((self.scenario.width_m + outside, middle))

    def points_clear(self, points, radii):
        # Distance from each centre to the polygon boundary enforces a disc body.
        shapes = shapely.points(points)
        return shapely.covers(self.walkable, shapes) & (shapely.distance(self.boundary, shapes) >= np.maximum(0, radii) - 1e-7)

    def point_clear(self, point, radius):
        return bool(self.points_clear(np.asarray([point]), np.asarray([radius]))[0])

    def route(self, point, radius, exit_id):
        # Reuse only identical coordinates. Quantising a moving body's position
        # would change corner clearance and the route used by the integrator.
        key = (float(point[0]), float(point[1]), radius, exit_id)
        if key in self.route_cache:
            waypoint, distance = self.route_cache[key]
            self.route_cache.move_to_end(key)
            return None if waypoint is None else waypoint.copy(), distance
        waypoint, distance = self._route(point, radius, exit_id)
        self.route_cache[key] = (None if waypoint is None else waypoint.copy(), distance)
        if len(self.route_cache) > self.route_cache_limit:
            self.route_cache.popitem(last=False)
        return None if waypoint is None else waypoint.copy(), distance

    def _route(self, point, radius, exit_id):
        if radius not in self.routes:
            self.routes[radius] = []
            for margin in (0.1, 0.045, 1e-5):
                accessible = self.walkable.buffer(-radius - margin, join_style="mitre")
                parts = [accessible] if accessible.geom_type == "Polygon" else list(accessible.geoms)
                self.routes[radius].extend(
                    (part, VisibilityRouter(part), part.buffer(-1e-4))
                    for part in parts if not part.is_empty
                )
        plan_key = (radius, exit_id)
        if plan_key not in self.route_plans:
            exit_ = self.exits[exit_id]
            goal = self.goal(exit_, radius)
            along_axis = 0 if exit_.side in ("top", "bottom") else 1
            # Jamb clearance, available goals and eroded components are static
            # until an exit event constructs a new Geometry instance.
            clearance = min(radius + 0.101, (exit_.end_m - exit_.start_m) / 2)
            goals = np.array([goal.copy() for _ in range(3)])
            goals[:, along_axis] = np.linspace(exit_.start_m + clearance, exit_.end_m - clearance, 3)
            plans = []
            for part, router, interior in self.routes[radius]:
                available = goals[shapely.covers(interior, shapely.points(goals))]
                if len(available):
                    shapely.prepare(interior)
                    plans.append((router, interior, available))
            self.route_plans[plan_key] = plans
        for router, interior, available_goals in self.route_plans[plan_key]:
            source = Point(point)
            projected = nearest_points(interior, source)[0] if not interior.covers(source) else source
            recovery_distance = math.sqrt(2) * (radius + 0.1) - radius + 0.001
            if projected.distance(source) > recovery_distance:
                continue
            from .contact import clear_motion
            if not clear_motion(self, np.asarray(point), np.asarray(projected.coords[0]), radius - 1e-6):
                continue
            waypoints, distance = router.path(np.array(projected.coords[0]), available_goals)
            if waypoints is None:
                continue
            if projected.distance(source) > 1e-6:
                waypoints.insert(0, np.asarray(point))
                distance += projected.distance(source)
            segments = list(zip(waypoints, waypoints[1:]))
            for first, second in reversed(segments):
                start, end = np.asarray(first), np.asarray(second)
                if clear_motion(self, np.asarray(point), end, radius - 1e-6):
                    return end, distance
                if not clear_motion(self, np.asarray(point), start, radius - 1e-6):
                    continue
                # Look ahead along the path, including the interior of a
                # navigation segment. A corner vertex can lie behind a body
                # that has already started to turn into a narrow opening.
                low, high = 0.0, 1.0
                for _ in range(16):
                    middle = (low + high) / 2
                    candidate = start + (end - start) * middle
                    if clear_motion(self, np.asarray(point), candidate, radius - 1e-6):
                        low = middle
                    else:
                        high = middle
                return start + (end - start) * low * 0.8, distance
            return np.asarray(waypoints[1]), distance
        return None, math.inf
