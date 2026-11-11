"""Metre-based lifecycle and metrics around JuPedSim CFSM-v2."""

import math
import uuid
import platform
import jupedsim
import shapely
from dataclasses import dataclass, replace
from shapely.geometry import Point, box

import numpy as np

from .backend import Backend
from .geometry import EPS, Geometry
from .models import (
    AgentInit, ContinuousConfig, ContinuousResult, ContinuousScenario, EventRecord,
    ExitRecord, Metrics, Position, SeriesPoint, Snapshot, StepResult, MODEL_VERSION,
    AgentSummary, TargetChange, SUPPORTED_MODEL_VERSIONS, StrategyParams,
)
from .policies import ExitPolicy, POLICIES, population_profile, profile_signature
from ..core.simulation import canonical_hash
from ..storage.codec import decode
from ..storage.models import to_dict


def validate(scenario, config, *, historical=False):
    versions = SUPPORTED_MODEL_VERSIONS if historical else (MODEL_VERSION,)
    if scenario.schema_version not in ("2.0", "2.1") or config.movement_rule_version not in versions:
        raise ValueError(f"连续运行仅支持场景协议 2.0/2.1 和 {MODEL_VERSION}")
    if config.exit_policy not in POLICIES:
        raise ValueError("未知出口策略修订")
    if not 0 < scenario.width_m <= 100 or not 0 < scenario.height_m <= 100:
        raise ValueError("连续场景的宽高必须在 0—100 米之间")
    if not 1 <= len(scenario.agents) <= 300 or not 1 <= len(scenario.exits) <= 4:
        raise ValueError("连续模型支持 1—300 人和 1—4 个出口")
    if len(scenario.walls) > 128:
        raise ValueError("当前模型支持最多 128 个墙体矩形，请先合并几何")
    positive = (
        config.dt_s, config.max_steps, config.time_gap_s, config.tactical_interval_s,
        config.neighbor_repulsion_range_m,
        config.wall_repulsion_range_m,
        config.density_cell_size_m, config.density_window_m, config.density_interval_s,
        config.stall_window_s, config.event_max_delay_s,
    )
    if min(positive) <= 0 or not 0.001 <= config.dt_s <= 0.1:
        raise ValueError("连续模型参数必须为正，dt_s 应在 0.001—0.1 秒之间")
    if config.neighbor_repulsion_strength < 0 or config.wall_repulsion_strength < 0:
        raise ValueError("避让强度不能为负")
    if not 0.1 <= config.time_gap_s <= 10:
        raise ValueError("跟随时间应在 0.1—10 秒之间")
    if config.backend != "jupedsim-cfsm-v2" or jupedsim.__version__ != "1.4.2":
        raise ValueError("连续模型锁定 JuPedSim 1.4.2 CFSM，请使用指定依赖")
    if math.ceil(scenario.width_m / config.density_cell_size_m) * math.ceil(scenario.height_m / config.density_cell_size_m) > 20000:
        raise ValueError("密度输出最多支持 20000 个采样格")
    if config.density_window_m < config.density_cell_size_m:
        raise ValueError("密度窗口必须至少覆盖一个采样格")
    if len({a.radius_m for a in scenario.agents}) > 16:
        raise ValueError("当前版本支持最多 16 种身体半径")
    agent_ids = [a.agent_id for a in scenario.agents]
    exit_ids = [e.exit_id for e in scenario.exits]
    if len(set(agent_ids)) != len(agent_ids) or any(not item.strip() for item in agent_ids):
        raise ValueError("人员 id 必须非空且唯一")
    if len(set(exit_ids)) != len(exit_ids) or any(not item.strip() for item in exit_ids):
        raise ValueError("出口 id 必须非空且唯一")
    for wall in scenario.walls:
        if not (0 <= wall.left_m < wall.right_m <= scenario.width_m and 0 <= wall.top_m < wall.bottom_m <= scenario.height_m):
            raise ValueError("墙体矩形范围无效")
    for i, a in enumerate(scenario.walls):
        for b in scenario.walls[i + 1:]:
            if min(a.right_m, b.right_m) > max(a.left_m, b.left_m) + EPS and min(a.bottom_m, b.bottom_m) > max(a.top_m, b.top_m) + EPS:
                raise ValueError("墙体矩形应合并或拆分为无重叠区域")
    for exit_ in scenario.exits:
        if exit_.side not in ("top", "bottom", "left", "right"):
            raise ValueError("出口 side 必须为 top、bottom、left 或 right")
        length = scenario.width_m if exit_.side in ("top", "bottom") else scenario.height_m
        if not 0 < exit_.start_m < exit_.end_m < length or not 0 < exit_.depth_m < min(scenario.width_m, scenario.height_m):
            raise ValueError("出口范围无效，出口应避开拐角")
    for i, a in enumerate(scenario.exits):
        for b in scenario.exits[i + 1:]:
            if a.side == b.side and min(a.end_m, b.end_m) > max(a.start_m, b.start_m):
                raise ValueError("出口不能重叠")
    for agent in scenario.agents:
        if not 0 <= agent.x_m <= scenario.width_m or not 0 <= agent.y_m <= scenario.height_m:
            raise ValueError("初始人员中心必须位于建筑范围内")
        if not 0 < agent.radius_m <= 1 or not 0 <= agent.desired_speed_m_s <= 3 or agent.reaction_time_s < 0:
            raise ValueError("半径应大于 0 且不超过 1 米，期望速度应在 0—3 米/秒之间，反应时间不能为负")
        if config.dt_s * agent.desired_speed_m_s > agent.radius_m:
            raise ValueError("每步位移上限应不超过身体半径，请减小时间步长")
    event_ids = [e.event_id for e in scenario.events]
    if len(set(event_ids)) != len(event_ids) or any(not item.strip() for item in event_ids):
        raise ValueError("事件 id 必须非空且唯一")
    if any(e.exit_id not in exit_ids or e.requested_time_s < 0 or e.action not in ("close", "open")
           for e in scenario.events):
        raise ValueError("事件须引用存在的出口，时间不能为负，action 须为 close 或 open")
    if scenario.schema_version == "2.0" and (any(e.action != "close" for e in scenario.events)
            or len({e.exit_id for e in scenario.events}) != len(scenario.events)):
        raise ValueError("场景协议 2.0 每个出口仅支持一次关闭；反复开关请使用协议 2.1")
    if config.exit_policy != "nearest":
        profile = population_profile(scenario.agents)
        params = config.strategy_params or StrategyParams()
        if profile and config.strategy_params is None:
            raise ValueError("出口策略需要参数与连续运动服务率标定")
        if min(params.evaluation_interval_s, params.near_distance_m, params.blocked_window_s) <= 0:
            raise ValueError("策略周期、距离和阻塞窗口必须为正")
        if min(params.beta, params.cooldown_s, params.min_improvement_s, params.min_improvement_fraction) < 0:
            raise ValueError("策略权重、冷却与阈值不能为负")
        if not 1 <= params.cohorts <= 32 or not 0 <= params.max_congestion_switches <= 100:
            raise ValueError("评估组数或改道预算超出支持范围")
        if params.evaluation_interval_s / params.cohorts < config.dt_s:
            raise ValueError("评估分组间隔不能小于物理步长")
        rates = {rate.exit_id: rate for rate in params.service_rates}
        if len(rates) != len(params.service_rates) or (profile or rates) and set(rates) != set(exit_ids):
            raise ValueError("每个出口必须恰好有一份服务率标定")
        signature = profile_signature(config, profile)
        accepted_signatures = {signature}
        if historical:
            accepted_signatures.add(profile_signature(config, profile, legacy=True))
        for exit_ in scenario.exits:
            if not rates:
                break
            rate = rates[exit_.exit_id]
            if rate.rate_per_s <= 0 or not rate.calibration_id or profile and rate.motion_signature not in accepted_signatures:
                raise ValueError("服务率无效或与运动参数不匹配（含人群速度/半径组成），请重新标定")
            if not math.isclose(rate.width_m, exit_.end_m - exit_.start_m, abs_tol=1e-8):
                raise ValueError("服务率与出口物理宽度不匹配")


@dataclass(slots=True)
class _Agent:
    init: AgentInit
    position: np.ndarray
    velocity: np.ndarray
    target: str | None = None
    waypoint: np.ndarray | None = None
    best_remaining_m: float = math.inf
    progress_time_s: float = 0.0
    yield_waypoint: np.ndarray | None = None
    yield_until_s: float = 0.0


class ContinuousEngine:
    def __init__(self, scenario, config, diagnostics=None):
        from ..application.experiment import implementation_hash
        self.scenario, self.config = scenario, config
        self.source_hash = implementation_hash()
        self.run_id = uuid.uuid4().hex
        self.step_index = 0
        self.status = "running"
        self.termination_reason = None
        self.open_ids = {e.exit_id for e in scenario.exits}
        self.geometry = Geometry(scenario, self.open_ids)
        self.agents = {
            a.agent_id: _Agent(a, np.array((a.x_m, a.y_m)), np.zeros(2))
            for a in scenario.agents
        }
        self.exit_counts = {e.exit_id: 0 for e in scenario.exits}
        self.exit_events = []
        self.event_log = {}
        self.pending = list(scenario.events)
        self.distances = dict.fromkeys(self.agents, 0.0)
        self.blocked = dict.fromkeys(self.agents, 0.0)
        self.last_blocked = dict.fromkeys(self.agents, -math.inf)
        self.initial_targets = {}
        self.lower_bounds = {}
        self.target_changes = []
        self.forced_reselections = dict.fromkeys(self.agents, 0)
        self.diagnostics = diagnostics
        self.series = [SeriesPoint(0.0, 0, len(self.agents))]
        self.last_progress_step = 0
        self.t95 = None
        self.t100 = None
        self.peak_density = 0.0
        self.contact_corrections = 0
        self.navigation_yields = 0
        self.density_rows = math.ceil(scenario.height_m / config.density_cell_size_m)
        self.density_cols = math.ceil(scenario.width_m / config.density_cell_size_m)
        self.density_values = np.zeros((self.density_rows, self.density_cols))
        self.heat_integral = np.zeros_like(self.density_values)
        self._build_density_areas()
        self.heat_valid = self.density_valid.copy()
        self._set_targets()
        self.policy = ExitPolicy(self)
        self.policy.initialize()
        self.initial_targets = {key: agent.target for key, agent in self.agents.items()}
        for agent in scenario.agents:
            self.lower_bounds[agent.agent_id] = self._distance_lower_bound(agent)
        self._sample_density()
        self.input_hash = canonical_hash(input_payload(scenario, config))
        self._build_backend()
        if self.diagnostics is not None:
            self.diagnostics.sample(self)

    @property
    def finished(self):
        return self.status != "running"

    def _finish(self, status, reason=None):
        self.status, self.termination_reason = status, reason
        try:
            if self.diagnostics is not None:
                self.diagnostics.sample(self, phase="terminal")
        finally:
            close = getattr(self.backend, "close", None)
            if close is not None:
                close()

    def _set_targets(self, *, rebalance=False, reopened=False):
        previous = {key: agent.target for key, agent in self.agents.items()}
        unreachable = set()
        for key, agent in self.agents.items():
            agent.best_remaining_m = math.inf
            agent.progress_time_s = self.step_index * self.config.dt_s
            agent.yield_waypoint = None
            agent.yield_until_s = 0.0
            if agent.target in self.open_ids:
                waypoint, _ = self.geometry.route(agent.position, agent.init.radius_m + 1e-6, agent.target)
                if waypoint is not None and not (reopened and self.config.exit_policy == "nearest"):
                    agent.waypoint = waypoint
                    continue
                if waypoint is None:
                    unreachable.add(key)
            else:
                unreachable.add(key)
            choices = []
            for exit_ in self.scenario.exits:
                radius = agent.init.radius_m + 1e-6
                if exit_.exit_id not in self.open_ids or exit_.end_m - exit_.start_m <= 2 * radius:
                    continue
                waypoint, distance = self.geometry.route(agent.position, radius, exit_.exit_id)
                if waypoint is not None:
                    choices.append((distance, exit_.exit_id, waypoint))
            if choices:
                _, agent.target, agent.waypoint = min(choices, key=lambda item: item[:2])
            else:
                agent.target, agent.waypoint = None, None
        if rebalance:
            self.policy.initialize(after_closure=True)
        if self.initial_targets:
            time_s = self.step_index * self.config.dt_s
            for key, agent in self.agents.items():
                if previous[key] != agent.target:
                    reason = "unreachable" if key in unreachable else (
                        "event_nearest" if self.config.exit_policy == "nearest" else "event_capacity")
                    self.target_changes.append(TargetChange(key, time_s, previous[key], agent.target, reason))
                    if key in unreachable:
                        self.forced_reselections[key] += 1
                    self.policy.last_switch[key] = time_s

    def _distance_lower_bound(self, agent):
        distances = []
        for exit_ in self.scenario.exits:
            point = self.geometry.goal(exit_, agent.radius_m, extra=0.0)
            along = 0 if exit_.side in ("top", "bottom") else 1
            coordinate = agent.x_m if along == 0 else agent.y_m
            point[along] = np.clip(coordinate, exit_.start_m + agent.radius_m, exit_.end_m - agent.radius_m)
            distances.append(float(np.linalg.norm(point - (agent.x_m, agent.y_m))))
        return min(distances)

    def change_target(self, agent_id, target, reason):
        agent = self.agents[agent_id]
        if target == agent.target:
            return
        time_s = self.step_index * self.config.dt_s
        self.target_changes.append(TargetChange(agent_id, time_s, agent.target, target, reason))
        agent.target = target
        agent.waypoint = self.geometry.route(agent.position, agent.init.radius_m + 1e-6, target)[0]
        agent.best_remaining_m = math.inf
        agent.progress_time_s = time_s
        agent.yield_waypoint = None
        agent.yield_until_s = 0.0

    def record_decision(self, agent_id, candidate, current, proposed, accepted, reason, current_walk, candidate_walk):
        if self.diagnostics is not None:
            self.diagnostics.decision(agent_id=agent_id, step=self.step_index,
                                      time_s=self.step_index * self.config.dt_s,
                                      old_target=self.agents[agent_id].target, candidate=candidate,
                                      current_cost_s=current, candidate_cost_s=proposed,
                                      current_walk_s=current_walk, candidate_walk_s=candidate_walk,
                                      current_weighted_wait_s=current - current_walk if current_walk is not None else None,
                                      candidate_weighted_wait_s=proposed - candidate_walk,
                                      absolute_threshold_s=self.policy.params.min_improvement_s,
                                      relative_threshold_s=current * self.policy.params.min_improvement_fraction,
                                      accepted=accepted, reason=reason)

    def _process_events(self):
        time_s = self.step_index * self.config.dt_s
        pending = [e for e in self.pending if e.requested_time_s > time_s + EPS]
        due = sorted((e for e in self.pending if e.requested_time_s <= time_s + EPS),
                     key=lambda e: (e.requested_time_s, e.event_id))
        latest = {e.exit_id: e for e in due}
        changed = False
        reopened = False
        failed = False
        for event in due:
            def record(status, actual=None, superseded_by=None):
                self.event_log[event.event_id] = EventRecord(event.event_id, event.requested_time_s,
                    actual, status, event.exit_id, event.action, superseded_by)

            if latest[event.exit_id] is not event:
                record("superseded", superseded_by=latest[event.exit_id].event_id)
                continue
            is_open = event.exit_id in self.open_ids
            if (event.action == "open") == is_open:
                record("noop", time_s)
                continue
            if event.action == "open":
                self.open_ids.add(event.exit_id)
                record("applied", time_s)
                changed = True
                reopened = True
                continue
            exit_ = next(e for e in self.scenario.exits if e.exit_id == event.exit_id)
            portal = self.geometry.portal_rectangle(exit_)
            portal_shape = box(portal.left_m, portal.top_m, portal.right_m, portal.bottom_m)
            occupied = any(
                portal_shape.distance(Point(a.position)) <= a.init.radius_m + EPS
                for a in self.agents.values()
            )
            if not occupied:
                self.open_ids.remove(event.exit_id)
                record("applied", time_s)
                changed = True
            elif time_s - event.requested_time_s >= self.config.event_max_delay_s - EPS:
                record("failed")
                failed = True
            else:
                pending.append(event)
        self.pending = pending
        if changed:
            self.geometry = Geometry(self.scenario, self.open_ids)
            self._set_targets(rebalance=True, reopened=reopened)
            self._build_backend()
            self._build_density_areas()
            self.heat_valid |= self.density_valid
            self._sample_density()
        if failed:
            self._finish("error", "invalid_event")

    def _build_backend(self):
        previous = getattr(self, "backend", None)
        self.backend = Backend(self.geometry, list(self.agents.values()), self.config,
                               self.step_index * self.config.dt_s)
        close = getattr(previous, "close", None)
        if close is not None:
            close()

    def _departed_exit(self, agent):
        x, y = agent.position
        radius = agent.init.radius_m
        for exit_ in self.scenario.exits:
            if exit_.exit_id not in self.open_ids:
                continue
            beyond = {
                "top": y <= -radius + EPS,
                "bottom": y >= self.scenario.height_m + radius - EPS,
                "left": x <= -radius + EPS,
                "right": x >= self.scenario.width_m + radius - EPS,
            }[exit_.side]
            along = x if exit_.side in ("top", "bottom") else y
            if beyond and exit_.start_m + radius - EPS <= along <= exit_.end_m - radius + EPS:
                return exit_.exit_id
        return None

    def _assert_invariants(self):
        if len(self.agents) + len(self.exit_events) != len(self.scenario.agents):
            raise RuntimeError("population_conservation")
        agents = list(self.agents.values())
        if agents:
            positions = np.array([a.position for a in agents])
            radii = np.array([a.init.radius_m for a in agents])
            if not np.all(self.geometry.points_clear(positions, radii - 1e-7)):
                raise RuntimeError("wall_collision")
            separation = positions[:, None, :] - positions[None, :, :]
            squared = np.sum(separation ** 2, axis=2)
            np.fill_diagonal(squared, np.inf)
            if not np.all(squared >= (radii[:, None] + radii[None, :] - 1e-7) ** 2):
                raise RuntimeError("body_overlap")

    def _step_result(self):
        return StepResult(self.step_index, self.status, self.termination_reason)

    def step(self):
        if self.finished:
            return self._step_result()
        try:
            self._process_events()
        except (RuntimeError, ValueError) as error:
            self._finish("error", f"event: {error}")
        if self.finished:
            return self._step_result()
        waiting_for_open = any(e.action == "open" for e in self.pending)
        if all(a.target is None for a in self.agents.values()) and not waiting_for_open:
            self._finish("trapped", "no_reachable_exit")
            return self._step_result()
        agents = list(self.agents.values())
        try:
            self.policy.update()
            positions = self.backend.step(agents, self.step_index * self.config.dt_s)
            self.contact_corrections += self.backend.last_corrections
            self.navigation_yields += self.backend.last_yields
        except (RuntimeError, ValueError) as error:
            self._finish("error", f"backend: {error}")
            return self._step_result()
        velocities = [(positions[a.init.agent_id] - a.position) / self.config.dt_s for a in agents]
        self.heat_integral += self.density_values * self.config.dt_s
        moved = False
        for agent, velocity in zip(agents, velocities):
            agent.velocity = velocity
            displacement = velocity * self.config.dt_s
            distance = float(np.linalg.norm(displacement))
            self.distances[agent.init.agent_id] += distance
            moved |= distance > 1e-12
            reacted = self.step_index * self.config.dt_s >= agent.init.reaction_time_s
            if reacted and np.linalg.norm(velocity) < 0.05 * agent.init.desired_speed_m_s:
                self.blocked[agent.init.agent_id] += self.config.dt_s
                self.last_blocked[agent.init.agent_id] = (self.step_index + 1) * self.config.dt_s
            agent.position += displacement
            departed_exit = self._departed_exit(agent)
            if departed_exit is not None:
                self.backend.remove(agent.init.agent_id)
                del self.agents[agent.init.agent_id]
                self.exit_counts[departed_exit] += 1
                self.exit_events.append(ExitRecord(
                    agent.init.agent_id, departed_exit, self.step_index + 1,
                    (self.step_index + 1) * self.config.dt_s,
                ))
                moved = True
        self.step_index += 1
        if moved:
            self.last_progress_step = self.step_index
        time_s = self.step_index * self.config.dt_s
        evacuated = len(self.exit_events)
        if self.t95 is None and evacuated >= math.ceil(0.95 * len(self.scenario.agents)):
            self.t95 = time_s
        self.series.append(SeriesPoint(time_s, evacuated, len(self.agents)))
        interval = max(1, round(self.config.density_interval_s / self.config.dt_s))
        if self.step_index % interval == 0:
            self._sample_density()
            if self.diagnostics is not None:
                self.diagnostics.sample(self)
        try:
            self._assert_invariants()
        except RuntimeError as error:
            self._finish("error", str(error))
        if not self.finished:
            if not self.agents:
                self.t100 = time_s
                self._finish("completed")
            elif self.step_index >= self.config.max_steps:
                self._finish("timeout", "max_steps")
            elif not self.pending and all(time_s >= a.init.reaction_time_s for a in self.agents.values()):
                idle_time = (self.step_index - self.last_progress_step) * self.config.dt_s
                if idle_time >= self.config.stall_window_s:
                    self._finish("stalled", "no_progress")
        return self._step_result()

    def _build_density_areas(self):
        cell = self.config.density_cell_size_m
        half = self.config.density_window_m / 2
        self.density_areas = np.zeros_like(self.density_values)
        self.density_valid = np.zeros_like(self.density_values, dtype=bool)
        for y in range(self.density_rows):
            for x in range(self.density_cols):
                cx, cy = (x + 0.5) * cell, (y + 0.5) * cell
                if cx > self.scenario.width_m or cy > self.scenario.height_m:
                    continue
                self.density_valid[y, x] = self.geometry.point_clear((cx, cy), 0)
                left, right = max(0, cx - half), min(self.scenario.width_m, cx + half)
                top, bottom = max(0, cy - half), min(self.scenario.height_m, cy + half)
                window = box(left, top, right, bottom)
                self.density_areas[y, x] = self.geometry.walkable.intersection(window).area

    def _sample_density(self):
        cell, half = self.config.density_cell_size_m, self.config.density_window_m / 2
        ys, xs = np.indices(self.density_values.shape)
        xs, ys = (xs + 0.5) * cell, (ys + 0.5) * cell
        counts = np.zeros_like(self.density_values)
        for agent in self.agents.values():
            x, y = agent.position
            if not (0 <= x <= self.scenario.width_m and 0 <= y <= self.scenario.height_m):
                continue
            counts += (np.abs(xs - agent.position[0]) < half) & (np.abs(ys - agent.position[1]) < half)
        self.density_values = np.divide(counts, self.density_areas, out=np.zeros_like(counts), where=self.density_areas > EPS)
        self.density_values[~self.density_valid] = 0
        self.peak_density = max(self.peak_density, float(self.density_values.max()))

    def _matrix(self, values, valid):
        return tuple(tuple(float(v) if mask else None for v, mask in zip(row, masks)) for row, masks in zip(values, valid))

    def snapshot(self):
        return Snapshot(
            self.run_id, self.step_index, self.step_index * self.config.dt_s,
            tuple(Position(a.init.agent_id, float(a.position[0]), float(a.position[1]),
                           float(a.velocity[0]), float(a.velocity[1]), a.init.radius_m, a.target)
                  for a in self.agents.values()),
            len(self.exit_events), tuple(self.exit_counts.items()), self.status,
            self._matrix(self.density_values, self.density_valid), self.config.density_cell_size_m,
            open_exit_ids=tuple(sorted(self.open_ids)),
        )

    def cancel(self):
        if not self.finished:
            self._finish("cancelled", "user_cancelled")

    def result(self):
        if not self.finished:
            raise RuntimeError("请先运行到终态或取消后读取结果")
        n, evacuated = len(self.scenario.agents), len(self.exit_events)
        duration = self.step_index * self.config.dt_s
        metrics = Metrics(n, evacuated, len(self.agents), evacuated / n, self.t95, self.t100,
                          sum(self.blocked.values()) / n, self.peak_density,
                          tuple(self.distances.items()), self.contact_corrections, self.navigation_yields,
                          sum(self.policy.switches.values()) / n)
        events = list(self.event_log.values())
        events += [EventRecord(e.event_id, e.requested_time_s, None, "pending", e.exit_id, e.action)
                   for e in self.pending]
        events.sort(key=lambda e: (e.requested_time_s, e.event_id))
        heat = self.heat_integral / duration if duration else self.heat_integral
        result = ContinuousResult(
            self.run_id, self.scenario, self.config, self.input_hash, "", self.status,
            self.termination_reason, self.step_index, metrics, tuple(self.exit_events),
            tuple(events), tuple(self.series), self.snapshot(), self._matrix(heat, self.heat_valid),
            dependency_versions=(("python", platform.python_version()), ("numpy", np.__version__),
                                 ("jupedsim", jupedsim.__version__), ("shapely", shapely.__version__))
                                + getattr(self.backend, "dependency_versions", ()),
            initial_targets=tuple(self.initial_targets.items()), target_changes=tuple(self.target_changes),
            agent_summaries=tuple(AgentSummary(
                agent.agent_id, self.initial_targets[agent.agent_id],
                next((record.exit_id for record in self.exit_events if record.agent_id == agent.agent_id), None),
                self.lower_bounds[agent.agent_id], self.distances[agent.agent_id],
                self.policy.switches[agent.agent_id], self.forced_reselections[agent.agent_id],
                self.blocked[agent.agent_id],
            ) for agent in self.scenario.agents),
            source_hash=self.source_hash,
        )
        return replace(result, logical_digest=logical_digest(result))


def logical_digest(result):
    data = to_dict(result)
    for key in ("run_id", "logical_digest"):
        data.pop(key)
    data["final_snapshot"]["run_id"] = ""
    if data["config"].get("strategy_params") is None:
        data["config"].pop("strategy_params", None)
    if result.scenario.schema_version == "2.0":
        for event in data["scenario"]["events"]:
            event.pop("action", None)
    if result.schema_version in ("2.0", "2.1"):
        data["final_snapshot"].pop("open_exit_ids", None)
        for event in data["event_log"]:
            for key in ("exit_id", "action", "superseded_by"):
                event.pop(key, None)
    if result.schema_version == "2.0":
        for key in ("initial_targets", "target_changes", "agent_summaries", "source_hash"):
            data.pop(key)
        data["metrics"].pop("mean_congestion_switches")
    if result.config.movement_rule_version == "continuous-v1":
        data["metrics"].pop("navigation_yields")
    return canonical_hash(data)


def input_payload(scenario, config):
    data = {"scenario": to_dict(scenario), "config": to_dict(config)}
    if scenario.schema_version == "2.0":
        for event in data["scenario"]["events"]:
            event.pop("action", None)
    if data["config"].get("strategy_params") is None:
        data["config"].pop("strategy_params", None)
    return data


def initialize_continuous(scenario, config=None, *, diagnostics=None):
    scenario = decode(to_dict(scenario), ContinuousScenario)
    config = decode(to_dict(config or ContinuousConfig()), ContinuousConfig)
    scenario = replace(scenario, agents=tuple(sorted(scenario.agents, key=lambda a: a.agent_id)),
                       exits=tuple(sorted(scenario.exits, key=lambda e: e.exit_id)),
                       events=tuple(sorted(scenario.events, key=lambda e: (e.requested_time_s, e.event_id))))
    validate(scenario, config)
    geometry = Geometry(scenario, {e.exit_id for e in scenario.exits})
    for i, agent in enumerate(scenario.agents):
        if not geometry.point_clear((agent.x_m, agent.y_m), agent.radius_m + 1e-6):
            raise ValueError(f"人员 {agent.agent_id} 的身体与边界或墙体重叠")
        for other in scenario.agents[i + 1:]:
            if math.hypot(agent.x_m - other.x_m, agent.y_m - other.y_m) <= agent.radius_m + other.radius_m + 2e-6:
                raise ValueError("初始人员身体重叠或未留出数值间隙")
    engine = ContinuousEngine(scenario, config, diagnostics)
    if any(a.target is None and a.init.desired_speed_m_s > 0 for a in engine.agents.values()):
        engine.backend.close()
        raise ValueError("初始人员无法以当前身体半径通过任何开放出口")
    return engine


def run_continuous_headless(scenario, config=None, cancel_token=None, *, diagnostics=None):
    engine = initialize_continuous(scenario, config, diagnostics=diagnostics)
    while not engine.finished:
        if cancel_token is not None and cancel_token.is_set():
            engine.cancel()
        else:
            engine.step()
    return engine.result()
