"""Multi-source reverse BFS. Other exits are never intermediate passages."""

from collections import deque
from types import MappingProxyType

import numpy as np

from ..storage.models import Cell, Scenario

DIRECTIONS = ((0, -1), (1, 0), (0, 1), (-1, 0))


def build_distance_fields(scenario: Scenario, open_exit_ids=None):
    open_ids = {exit_.exit_id for exit_ in scenario.exits} if open_exit_ids is None else set(open_exit_ids)
    result = {}
    for exit_ in sorted(scenario.exits, key=lambda item: item.exit_id):
        if exit_.exit_id not in open_ids:
            continue
        distance = np.full((scenario.height, scenario.width), -1, dtype=np.int32)
        queue = deque(sorted(exit_.cells))
        for x, y in queue:
            distance[y, x] = 0
        while queue:
            x, y = queue.popleft()
            for dx, dy in DIRECTIONS:
                nx, ny = x + dx, y + dy
                if 0 <= nx < scenario.width and 0 <= ny < scenario.height and scenario.grid[ny][nx] == Cell.FREE and distance[ny, nx] < 0:
                    distance[ny, nx] = distance[y, x] + 1
                    queue.append((nx, ny))
        distance.flags.writeable = False
        result[exit_.exit_id] = distance
    return MappingProxyType(result)
