"""Pure editor operations; simulation state is never edited."""
from dataclasses import replace
from ..storage.models import Exit


def paint_cell(scene, x, y, tool):
    if not (0 <= x < scene.width and 0 <= y < scene.height):
        return scene
    if any(a.x == x and a.y == y for a in scene.agents):
        raise ValueError('该格已有人员，请先清空人员再修改')
    boundary = x in (0, scene.width - 1) or y in (0, scene.height - 1)
    corner = x in (0, scene.width - 1) and y in (0, scene.height - 1)
    if tool == 'exit' and (not boundary or corner):
        raise ValueError('出口应绘制在非拐角的边界格')
    grid = [list(row) for row in scene.grid]
    value = {'wall': 1, 'erase': 1 if boundary else 0, 'exit': 2}[tool]
    if grid[y][x] == value:
        return scene
    grid[y][x] = value
    remaining = {(xx, yy) for yy, row in enumerate(grid) for xx, v in enumerate(row) if v == 2}
    groups = []
    while remaining:
        cell = min(remaining)
        remaining.remove(cell)
        group, queue = [cell], [cell]
        while queue:
            xx, yy = queue.pop()
            for neighbor in [(xx-1, yy), (xx+1, yy), (xx, yy-1), (xx, yy+1)]:
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    group.append(neighbor)
                    queue.append(neighbor)
        groups.append(tuple(sorted(group)))
    if len(groups) > 4 or any(len(g) > 4 for g in groups):
        raise ValueError('最多四个出口，每个出口宽度最多四格')
    exits = tuple(Exit(f'e{i+1}', g) for i, g in enumerate(groups))
    # Geometry edits invalidate scheduled references to old exit identifiers.
    return replace(scene, grid=tuple(map(tuple, grid)), exits=exits, events=())
