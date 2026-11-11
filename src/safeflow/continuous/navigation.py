"""Visibility paths within a radius-eroded polygon, with cached exit fields."""

import heapq

import numpy as np
import shapely

from .contact import clear_motion


def yield_point(geometry, agent, agents, waypoint):
    """Choose a clear retreat in sparse local deadlocks, preserving body rules."""
    others = [other for other in agents if other.init.agent_id != agent.init.agent_id]
    positions = np.array([other.position for other in others]).reshape((-1, 2))
    radii = np.array([other.init.radius_m for other in others])
    current_gaps = np.linalg.norm(positions - agent.position, axis=1) - radii - agent.init.radius_m
    if len(current_gaps) and current_gaps.min() < agent.init.radius_m * 0.5:
        return None
    backward = agent.position - waypoint
    length = float(np.linalg.norm(backward))
    if length < 1e-6:
        return None
    backward /= length
    sideways = np.array((-backward[1], backward[0]))
    if sum(agent.init.agent_id.encode("utf-8")) % 2:
        sideways *= -1
    directions = [backward, (backward + sideways) / np.sqrt(2),
                  (backward - sideways) / np.sqrt(2), sideways, -sideways]
    candidates = []
    for index, direction in enumerate(directions):
        candidate = agent.position + direction * max(0.4, 2 * agent.init.radius_m)
        if not geometry.point_clear(candidate, agent.init.radius_m + 0.01):
            continue
        if not clear_motion(geometry, agent.position, candidate, agent.init.radius_m):
            continue
        gaps = np.linalg.norm(positions - candidate, axis=1) - radii - agent.init.radius_m
        clearance = float(gaps.min()) if len(gaps) else 1.0
        if clearance >= agent.init.radius_m * 0.25:
            candidates.append((min(clearance, 1.0), -index, candidate))
    return max(candidates, key=lambda item: item[:2])[2] if candidates else None


class VisibilityRouter:
    def __init__(self, polygon):
        self.polygon = polygon
        shapely.prepare(polygon)
        rings = [polygon.exterior, *polygon.interiors]
        self.vertices = np.unique(np.array([p for ring in rings for p in list(ring.coords)[:-1]]), axis=0)
        count = len(self.vertices)
        self.weights = np.full((count, count), np.inf)
        for i, point in enumerate(self.vertices):
            visible = self._visible(point, self.vertices)
            self.weights[i, visible] = np.linalg.norm(self.vertices[visible] - point, axis=1)
        self.fields = {}

    def _visible(self, point, destinations):
        starts = np.broadcast_to(point, destinations.shape)
        lines = shapely.linestrings(np.stack((starts, destinations), axis=1))
        return shapely.covers(self.polygon, lines)

    def _exit_field(self, goals):
        key = tuple(map(tuple, goals))
        if key in self.fields:
            return self.fields[key]
        costs = np.full(len(self.vertices), np.inf)
        successors = np.full(len(self.vertices), -1, dtype=int)
        for goal_index, goal in enumerate(goals):
            visible = self._visible(goal, self.vertices)
            distances = np.linalg.norm(self.vertices - goal, axis=1)
            better = visible & (distances < costs)
            costs[better] = distances[better]
            successors[better] = -goal_index - 1
        queue = [(float(cost), i) for i, cost in enumerate(costs) if np.isfinite(cost)]
        heapq.heapify(queue)
        while queue:
            cost, i = heapq.heappop(queue)
            if cost > costs[i]:
                continue
            candidate = cost + self.weights[:, i]
            for j in np.flatnonzero(candidate < costs - 1e-12):
                costs[j] = candidate[j]
                successors[j] = i
                heapq.heappush(queue, (float(costs[j]), int(j)))
        self.fields[key] = costs, successors
        return costs, successors

    def path(self, source, goals):
        costs, successors = self._exit_field(goals)
        direct = np.where(self._visible(source, goals), np.linalg.norm(goals - source, axis=1), np.inf)
        goal_index = int(np.argmin(direct))
        via_costs = costs + np.linalg.norm(self.vertices - source, axis=1)
        # Invisible vertices can only increase the minimum. If the direct path
        # already beats this lower bound, testing every vertex cannot change it.
        if np.isfinite(direct[goal_index]) and direct[goal_index] <= np.min(via_costs):
            return [source, goals[goal_index]], float(direct[goal_index])
        through = np.where(
            self._visible(source, self.vertices),
            via_costs, np.inf,
        )
        goal_index, vertex_index = int(np.argmin(direct)), int(np.argmin(through))
        if np.isfinite(direct[goal_index]) and direct[goal_index] <= through[vertex_index]:
            return [source, goals[goal_index]], float(direct[goal_index])
        if not np.isfinite(through[vertex_index]):
            return None, np.inf
        path = [source]
        current = vertex_index
        while current >= 0:
            path.append(self.vertices[current])
            current = int(successors[current])
        path.append(goals[-current - 1])
        return path, float(through[vertex_index])
