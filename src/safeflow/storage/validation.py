"""One validator shared by the editor, engine and experiment runner."""

import math

from .codec import decode
from .models import (
    Cell, Scenario, SimulationConfig, ValidationError, ValidationIssue,
    ValidationReport, SCHEMA_VERSION, MOVEMENT_RULE_VERSION, to_dict,
)


def validate_scenario(scenario, *, for_run=False, allow_unreachable=False) -> ValidationReport:
    try:
        scenario = decode(to_dict(scenario), Scenario)
    except ValidationError as error:
        return error.report
    issues = []

    def add(path, code, message):
        issues.append(ValidationIssue(path, code, message))

    if scenario.schema_version != SCHEMA_VERSION:
        add("schema_version", "version", "仅支持场景版本 1.0")
    for name in ("scenario_id", "name"):
        if not getattr(scenario, name).strip():
            add(name, "required", "内容不能为空")
    if not (3 <= scenario.width <= 80 and 3 <= scenario.height <= 60):
        add("grid", "capacity", "地图宽应为 3—80 格，高应为 3—60 格")
    cell_area = scenario.cell_size_m * scenario.cell_size_m
    if scenario.cell_size_m <= 0 or cell_area == 0 or not math.isfinite(cell_area):
        add("cell_size_m", "range", "格宽必须为正且面积在可计算范围内")
    if len(scenario.agents) > 300 or len(scenario.exits) > 4:
        add("scenario", "capacity", "最多支持 300 人、4 个出口")
    if len(scenario.grid) != scenario.height or any(len(row) != scenario.width for row in scenario.grid):
        add("grid", "shape", "网格行列数与声明尺寸不一致")
        return ValidationReport(tuple(issues))
    encoded_exits = set()
    for y, row in enumerate(scenario.grid):
        for x, cell in enumerate(row):
            if cell not in (Cell.FREE, Cell.WALL, Cell.EXIT):
                add(f"grid[{y}][{x}]", "cell", "单元编码仅支持 0、1、2")
            if cell == Cell.EXIT:
                encoded_exits.add((x, y))
            if (x in (0, scenario.width - 1) or y in (0, scenario.height - 1)) and cell == Cell.FREE:
                add(f"grid[{y}][{x}]", "boundary", "边界应为墙体或显式出口")
    declared = set()
    exit_ids = set()
    for i, exit_ in enumerate(scenario.exits):
        path = f"exits[{i}]"
        if not exit_.exit_id.strip() or exit_.exit_id in exit_ids:
            add(path, "id", "出口 id 必须非空且唯一")
        exit_ids.add(exit_.exit_id)
        cells = set(exit_.cells)
        if not cells or len(cells) != len(exit_.cells) or cells & declared:
            add(path, "cells", "出口单元不能为空、重复或重叠")
        declared.update(cells)
        sides = set()
        for x, y in cells:
            if not (0 <= x < scenario.width and 0 <= y < scenario.height):
                add(path, "bounds", "出口坐标超出地图")
                continue
            on_x = x in (0, scenario.width - 1)
            on_y = y in (0, scenario.height - 1)
            if on_x == on_y:
                add(path, "boundary", "出口必须位于边界且避开拐角")
                continue
            side = ("x", x) if on_x else ("y", y)
            sides.add(side)
            inner = (1 if x == 0 else scenario.width - 2, y) if on_x else (x, 1 if y == 0 else scenario.height - 2)
            if scenario.grid[inner[1]][inner[0]] != Cell.FREE:
                add(path, "access", "出口内侧必须是可通行格")
        if len(sides) != 1:
            add(path, "side", "同一出口必须位于同一边")
        if cells:
            ordered = sorted(cells)
            if any(abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1 for a, b in zip(ordered, ordered[1:])):
                add(path, "continuity", "同一出口的单元必须连续")
    if declared != encoded_exits:
        add("exits", "grid_mismatch", "出口定义必须与网格中的 EXIT 单元完全一致")
    agent_ids, positions = set(), set()
    for i, agent in enumerate(scenario.agents):
        path = f"agents[{i}]"
        if not agent.agent_id.strip() or agent.agent_id in agent_ids:
            add(path, "id", "人员 id 必须非空且唯一")
        agent_ids.add(agent.agent_id)
        if (agent.x, agent.y) in positions:
            add(path, "occupied", "人员初始位置重复")
        positions.add((agent.x, agent.y))
        if not (0 <= agent.x < scenario.width and 0 <= agent.y < scenario.height):
            add(path, "bounds", "人员坐标超出地图")
        elif scenario.grid[agent.y][agent.x] != Cell.FREE:
            add(path, "cell", "人员必须从 FREE 单元开始")
        if agent.speed_m_s < 0 or agent.reaction_steps < 0:
            add(path, "range", "速度与反应步数不能为负")
    event_ids, event_exits = set(), set()
    for i, event in enumerate(scenario.events):
        if not event.event_id.strip() or event.event_id in event_ids:
            add(f"events[{i}]", "id", "事件 id 必须非空且唯一")
        event_ids.add(event.event_id)
        if event.exit_id not in exit_ids or event.requested_step < 0:
            add(f"events[{i}]", "reference", "事件须引用存在的出口，步号不能为负")
        if event.exit_id in event_exits:
            add(f"events[{i}]", "duplicate_close", "首版同一出口只安排一次关闭")
        event_exits.add(event.exit_id)
    if for_run:
        if not scenario.exits or not scenario.agents:
            add("scenario", "required", "开始运行需要至少一个出口和一名人员")
        if not issues and not allow_unreachable:
            from ..core.pathfinding import build_distance_fields
            fields = build_distance_fields(scenario)
            for agent in scenario.agents:
                if all(distance[agent.y, agent.x] < 0 for distance in fields.values()):
                    add(f"agents.{agent.agent_id}", "unreachable", "初始人员无法到达任何出口")
    return ValidationReport(tuple(issues))


def validate_config(scenario, config) -> ValidationReport:
    try:
        config = decode(to_dict(config), SimulationConfig)
        scenario = decode(to_dict(scenario), Scenario)
    except ValidationError as error:
        return error.report
    issues = []

    def add(path, message):
        issues.append(ValidationIssue(path, "config", message))

    if config.dt_s <= 0 or config.max_steps <= 0:
        add("config", "时间步长和最大步数必须大于零")
    try:
        if not math.isfinite(config.max_steps * config.dt_s):
            add("config", "最大模拟时长超出可计算范围")
    except OverflowError:
        add("config", "最大模拟时长超出可计算范围")
    if config.movement_rule_version != MOVEMENT_RULE_VERSION:
        add("movement_rule_version", "仅支持 conservative-v1")
    if config.strategy not in ("A", "B"):
        add("strategy", "策略仅支持 A 或 B")
    metrics, stall, params = config.metrics_config, config.stall_config, config.strategy_params
    if metrics.density_interval_steps <= 0 or metrics.flow_window_s <= 0:
        add("metrics_config", "采样步数和流量窗口必须大于零")
    if stall.window_s <= 0 or stall.grace_s < 0:
        add("stall_config", "停滞窗口必须大于零，宽限期不能为负")
    if params.evaluation_interval_steps <= 0 or min(params.beta, params.min_improvement_s, params.min_improvement_fraction, params.cooldown_s) < 0:
        add("strategy_params", "评估间隔必须大于零，策略参数不能为负")
    for agent in scenario.agents:
        if agent.speed_m_s <= 0 and not config.allow_zero_speed:
            add(f"agents.{agent.agent_id}.speed_m_s", "正式运行需要正速度")
        if config.dt_s > 0 and agent.speed_m_s > scenario.cell_size_m / config.dt_s + 1e-12:
            add(f"agents.{agent.agent_id}.speed_m_s", "速度超过每步一格上限，请降低速度或减小时间步长")
    if config.strategy == "B":
        rates = {rate.exit_id: rate for rate in params.service_rates}
        if len(rates) != len(params.service_rates) or set(rates) != {e.exit_id for e in scenario.exits}:
            add("strategy_params.service_rates", "每个出口必须恰好有一份服务率标定")
        for exit_ in scenario.exits:
            rate = rates.get(exit_.exit_id)
            if rate is None:
                continue
            if rate.rate_per_s <= 0 or rate.speed_m_s <= 0 or not rate.calibration_id.strip():
                add("strategy_params.service_rates", "服务率必须为正并有可追溯标定编号")
            matching = (
                rate.width_cells == len(exit_.cells)
                and rate.movement_rule_version == config.movement_rule_version
                and math.isclose(rate.cell_size_m, scenario.cell_size_m)
                and math.isclose(rate.dt_s, config.dt_s)
                and all(math.isclose(a.speed_m_s, rate.speed_m_s) for a in scenario.agents)
            )
            if not matching:
                add("strategy_params.service_rates", "服务率与当前出口宽度、速度或运动参数不匹配")
    return ValidationReport(tuple(issues))
