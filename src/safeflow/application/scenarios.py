"""Small verification maps and the three competition demonstration layouts."""

from dataclasses import replace

from ..core.generation import generate_population
from ..storage.models import AgentInit, Exit, ExitCloseEvent, Scenario


def room(width=32, height=24, *, exit_count=2, exit_width=2, scenario_id="room"):
    if not 1 <= exit_count <= 4:
        raise ValueError("出口数量必须为 1—4")
    if width < 3 or height < 3:
        raise ValueError("地图宽和高至少为 3 格")
    if exit_width < 1:
        raise ValueError("出口宽度至少为 1 格")
    if exit_count * exit_width + (exit_count - 1) > width - 2:
        raise ValueError("地图宽度不足以容纳互不相邻的出口")
    grid = [[1 if x in (0, width - 1) or y in (0, height - 1) else 0 for x in range(width)] for y in range(height)]
    use_wide_margin = (
        width - exit_width - 6 >= (exit_count - 1) * (exit_width + 1)
        and (exit_count > 1 or width >= exit_width + 4)
    )
    margin = 3 if use_wide_margin else 1
    span = width - exit_width - 2 * margin
    starts = [margin] if exit_count == 1 else [round(margin + i * span / (exit_count - 1)) for i in range(exit_count)]
    exits = []
    for i, start in enumerate(starts):
        cells = tuple((start + offset, 0) for offset in range(exit_width))
        for x, y in cells:
            grid[y][x] = 2
        exits.append(Exit(f"e{i + 1}", cells))
    return Scenario(scenario_id, scenario_id, width, height, tuple(map(tuple, grid)), tuple(exits), ())


def classroom(*, exit_count=2):
    scene = room(exit_count=exit_count, scenario_id="classroom")
    grid = [list(row) for row in scene.grid]
    for y in (6, 10, 14, 18):
        for x0 in (7, 14, 21):
            for x in range(x0, x0 + 3):
                grid[y][x] = 1
    return replace(scene, grid=tuple(map(tuple, grid)), name="教室")


def auditorium():
    return replace(room(42, 30, scenario_id="auditorium"), name="报告厅")


def bottleneck(width_cells=1):
    if width_cells not in (1, 2, 3):
        raise ValueError("瓶颈宽度仅支持 1、2、3 格")
    scene = room(40, 24, scenario_id=f"bottleneck-{width_cells}")
    grid = [list(row) for row in scene.grid]
    for exit_ in scene.exits:
        for x, y in exit_.cells:
            grid[y][x] = 1
    cells = ((39, 11), (39, 12))
    for x, y in cells:
        grid[y][x] = 2
    for y in range(1, 23):
        grid[y][20] = 0 if 11 <= y < 11 + width_cells else 1
    return replace(scene, grid=tuple(map(tuple, grid)), exits=(Exit("e1", cells),), name=f"窄通道 {width_cells} 格")


def verification_scene():
    grid = ((1, 2, 1), (1, 0, 1), (1, 0, 1), (1, 0, 1), (1, 1, 1))
    return Scenario("single-person", "单人直线验证", 3, 5, grid, (Exit("e1", ((1, 0),)),), (AgentInit("p0000", 1, 3, 2.0),))


def make_condition(spec, seed):
    layout = spec["layout"]
    if layout == "classroom":
        scene = classroom(exit_count=spec.get("exit_count", 2))
    elif layout == "bottleneck":
        scene = bottleneck(spec["bottleneck_width"])
    elif layout == "auditorium":
        scene = auditorium()
    else:
        raise ValueError(f"未知布局 {layout}")
    distribution = spec.get("distribution", "uniform")
    if distribution not in ("uniform", "left", "right"):
        raise ValueError(f"未知分布 {distribution}")
    cells = [
        (x, y) for y in range(1, scene.height - 1) for x in range(1, scene.width - 1)
        if (distribution != "left" or x < scene.width // 2)
        and (distribution != "right" or x >= scene.width // 2)
        and (layout != "bottleneck" or x < 20)
        and (not spec.get("event_comparison") or y >= 10)
    ]
    scene = generate_population(scene, spec["population"], seed, cells=cells)
    events = (ExitCloseEvent("close-e1", "e1", 12),) if spec.get("close_exit") else ()
    return replace(scene, scenario_id=spec["condition_id"], events=events)
