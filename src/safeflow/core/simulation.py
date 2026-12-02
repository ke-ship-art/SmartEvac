"""Conservative synchronous cellular automaton, independent of UI and clock."""

import hashlib
import json
import platform
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import numpy as np

from .metrics import MetricCollector
from .pathfinding import DIRECTIONS, build_distance_fields
from .randomness import event_priority
from ..storage.codec import decode
from ..storage.models import (
    ActivePosition, Cell, EventRecord, ExitRecord, RunResult, Scenario,
    SimulationConfig, Snapshot, StepResult, TargetChange, TERMINAL_STATUSES, to_dict,
)
from ..storage.validation import validate_config, validate_scenario


def canonical_hash(value):
    payload = json.dumps(to_dict(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def logical_digest_for_result(result):
    """Exclude run identity and machine metadata, retain all logical outputs."""
    return canonical_hash({
        "status": result.status, "reason": result.termination_reason, "step": result.step_index,
        "metrics": result.metrics, "exit_events": result.exit_events, "events": result.event_log,
        "changes": result.target_changes, "snapshot": replace(result.final_snapshot, run_id=""),
        "series": result.series, "flows": result.flows, "heatmap": result.heatmap,
    })


@dataclass(slots=True)
class _Agent:
    agent_id: str
    x: int
    y: int
    speed: float
    reaction_steps: int
    credit: float = 0.0
    target: str | None = None
    last_switch_step: int = 0
    last_action_step: int = -1
    can_sidestep: bool = True


class Engine:
    """Use initialize() so all input validation runs before construction."""

    def __init__(self, scenario, config):
        self.scenario = scenario
        self.config = config
        self.run_id = uuid.uuid4().hex
        self.step_index = 0
        self.status = "running"
        self.termination_reason = None
        self._agents = {
            a.agent_id: _Agent(a.agent_id, a.x, a.y, a.speed_m_s, a.reaction_steps)
            for a in sorted(scenario.agents, key=lambda item: item.agent_id)
        }
        self._open = {exit_.exit_id for exit_ in scenario.exits}
        self._exit_cells = {cell: e.exit_id for e in scenario.exits for cell in e.cells}
        self._fields = build_distance_fields(scenario, self._open)
        self._pending = sorted(scenario.events, key=lambda event: (event.requested_step, event.event_id))
        self._event_records = {}
        self._changes = []
        self._last_progress = 0
        self._metrics = MetricCollector(scenario, config, self._open)
        self._rates = {rate.exit_id: rate.rate_per_s for rate in config.strategy_params.service_rates}
        self._input_hash = canonical_hash({"scenario": scenario, "config": config})
        for agent in self._agents.values():
            candidates = self._reachable(agent)
            agent.target = min(candidates, key=lambda e: (int(self._fields[e][agent.y, agent.x]), e), default=None)
        self._metrics.sample_density(self._agents.values())
        self._metrics.record(0, len(self._agents))

    @property
    def finished(self):
        return self.status in TERMINAL_STATUSES

    def _reachable(self, agent):
        return [exit_id for exit_id, field in self._fields.items() if field[agent.y, agent.x] >= 0]

    def _finish(self, status, reason=None):
        self.status = status
        self.termination_reason = reason

    def cancel(self):
        """Call at a step boundary. Repeated calls preserve the final status."""
        if not self.finished:
            self._finish("cancelled", "user_cancelled")

    def _process_events(self):
        occupied = {(agent.x, agent.y) for agent in self._agents.values()}
        pending = []
        to_apply = []
        failed = False
        for event in sorted(self._pending, key=lambda item: item.event_id):
            if event.requested_step > self.step_index:
                pending.append(event)
                continue
            cells = next(exit_.cells for exit_ in self.scenario.exits if exit_.exit_id == event.exit_id)
            if not occupied.intersection(cells):
                to_apply.append(event)
            elif (self.step_index - event.requested_step) * self.config.dt_s >= 5.0:
                self._event_records[event.event_id] = EventRecord(event.event_id, event.exit_id, event.requested_step, None, "failed")
                failed = True
            else:
                pending.append(event)
        if failed:
            self._pending = sorted([*pending, *to_apply], key=lambda item: item.event_id)
            self._finish("error", "invalid_event")
            return
        self._pending = pending
        changed = bool(to_apply)
        for event in to_apply:
            self._open.discard(event.exit_id)
            self._event_records[event.event_id] = EventRecord(event.event_id, event.exit_id, event.requested_step, self.step_index, "applied")
        if changed:
            self._fields = build_distance_fields(self.scenario, self._open)
            self._metrics.set_topology(self._open)
            self._metrics.sample_density(self._agents.values())

    def _set_target(self, agent, target, reason):
        if agent.target != target:
            self._changes.append(TargetChange(agent.agent_id, self.step_index, agent.target, target, reason))
            self._metrics.switches[agent.agent_id] += 1
            agent.target = target
            agent.last_switch_step = self.step_index

    def _update_targets(self):
        assigned = Counter(agent.target for agent in self._agents.values())
        params = self.config.strategy_params
        evaluate = self.step_index > 0 and self.step_index % params.evaluation_interval_steps == 0
        updates = []
        for agent in self._agents.values():
            candidates = self._reachable(agent)
            if agent.target not in candidates:
                nearest = min(candidates, key=lambda e: (int(self._fields[e][agent.y, agent.x]), e), default=None)
                updates.append((agent, nearest, "unreachable"))
                continue
            if self.config.strategy != "B" or not evaluate or (agent.x, agent.y) in self._exit_cells:
                continue

            def cost(exit_id):
                walking = (int(self._fields[exit_id][agent.y, agent.x]) + 1) * self.scenario.cell_size_m / agent.speed
                waiting = max(0, assigned[exit_id] - int(agent.target == exit_id)) / self._rates[exit_id]
                return walking + params.beta * waiting

            candidate = min(candidates, key=lambda e: (cost(e), e))
            current_cost, new_cost = cost(agent.target), cost(candidate)
            improvement = current_cost - new_cost
            cooled = (self.step_index - agent.last_switch_step) * self.config.dt_s > params.cooldown_s
            if cooled and improvement > params.min_improvement_s and improvement > current_cost * params.min_improvement_fraction:
                updates.append((agent, candidate, "congestion"))
        for update in updates:
            self._set_target(*update)

    def _eligible(self, agent):
        if self.step_index < agent.reaction_steps:
            return False
        agent.credit = min(1.0, agent.credit + agent.speed * self.config.dt_s / self.scenario.cell_size_m)
        if agent.credit < 1.0 - 1e-12:
            return False
        agent.credit = 0.0
        agent.last_action_step = self.step_index
        return True

    def _move(self):
        occupied = {(agent.x, agent.y) for agent in self._agents.values()}
        proposals = defaultdict(list)
        departures = []
        for agent in self._agents.values():
            if not self._eligible(agent):
                continue
            cell = (agent.x, agent.y)
            if cell in self._exit_cells and self._exit_cells[cell] in self._open:
                departures.append(agent.agent_id)
                continue
            if agent.target is None:
                continue
            field = self._fields[agent.target]
            current_distance = int(field[agent.y, agent.x])
            candidates = []
            for dx, dy in DIRECTIONS:
                x, y = agent.x + dx, agent.y + dy
                if (
                    0 <= x < self.scenario.width
                    and 0 <= y < self.scenario.height
                    and (x, y) not in occupied
                    and 0 <= field[y, x] < current_distance
                ):
                    candidates.append((x, y))
            if candidates:
                minimum = min(int(field[y, x]) for x, y in candidates)
                candidates = [(x, y) for x, y in candidates if field[y, x] == minimum]
                sidestep = False
            else:
                # Only sidestep laterally on alternating blocked/distance turns when an equal-distance lane has an open forward cell.
                if (
                    current_distance > 0
                    and agent.can_sidestep
                    and (current_distance + self._metrics.blocked[agent.agent_id]) % 2 == 1
                ):
                    candidates = [
                        (x, y)
                        for dx, dy in DIRECTIONS
                        for x, y in ((agent.x + dx, agent.y + dy),)
                        if 0 <= x < self.scenario.width
                        and 0 <= y < self.scenario.height
                        and (x, y) not in occupied
                        and field[y, x] == current_distance
                        and any(
                            0 <= x + ndx < self.scenario.width
                            and 0 <= y + ndy < self.scenario.height
                            and (x + ndx, y + ndy) not in occupied
                            and 0 <= field[y + ndy, x + ndx] < current_distance
                            for ndx, ndy in DIRECTIONS
                        )
                    ]
                if not candidates:
                    self._metrics.blocked[agent.agent_id] += 1
                    continue
                sidestep = True
            priority = event_priority(
                self.config.motion_seed, self.step_index, "direction",
                agent.agent_id, agent.y * self.scenario.width + agent.x,
            )
            index = priority % len(candidates)
            proposals[candidates[index]].append((agent, sidestep))
        moved = []
        for (x, y), contenders in sorted(proposals.items()):
            cell_index = y * self.scenario.width + x
            winner, sidestep = min(contenders, key=lambda item: (
                event_priority(self.config.motion_seed, self.step_index, "conflict", item[0].agent_id, cell_index), item[0].agent_id,
            ))
            winner.x, winner.y = x, y
            winner.can_sidestep = not sidestep
            moved.append(winner.agent_id)
            for agent, _ in contenders:
                if agent is not winner:
                    self._metrics.blocked[agent.agent_id] += 1
        for agent_id in departures:
            agent = self._agents.pop(agent_id)
            exit_id = self._exit_cells[(agent.x, agent.y)]
            self._metrics.exit_counts[exit_id] += 1
            self._metrics.exit_events.append(ExitRecord(agent_id, exit_id, self.step_index + 1, (self.step_index + 1) * self.config.dt_s))
        return tuple(sorted(moved)), tuple(departures)

    def _assert_invariants(self):
        if len(self._agents) + len(self._metrics.exit_events) != len(self.scenario.agents):
            raise RuntimeError("population_conservation")
        cells = [(agent.x, agent.y) for agent in self._agents.values()]
        if len(set(cells)) != len(cells):
            raise RuntimeError("overlapping_agents")
        if len({event.agent_id for event in self._metrics.exit_events}) != len(self._metrics.exit_events):
            raise RuntimeError("duplicate_departure")
        for cell in cells:
            x, y = cell
            if self.scenario.grid[y][x] == Cell.WALL:
                raise RuntimeError("agent_in_wall")
            if cell in self._exit_cells and self._exit_cells[cell] not in self._open:
                raise RuntimeError("agent_in_closed_exit")

    def _check_termination(self):
        if not self._agents:
            self._finish("completed")
            return
        if all(not self._reachable(agent) for agent in self._agents.values()):
            self._finish("trapped", "no_reachable_open_exit")
            return
        if self.step_index >= self.config.max_steps:
            self._finish("timeout", "max_steps")
            return
        stall = self.config.stall_config
        no_progress = (self.step_index - self._last_progress) * self.config.dt_s
        future_reactions = any(agent.reaction_steps >= self.step_index for agent in self._agents.values())
        positive = [agent for agent in self._agents.values() if agent.speed > 0]
        all_had_chance = positive and all(agent.last_action_step >= self._last_progress for agent in positive)
        if no_progress >= stall.window_s + stall.grace_s and all_had_chance and not self._pending and not future_reactions:
            self._finish("stalled", "no_progress_after_grace")

    def step(self) -> StepResult:
        if self.finished:
            return StepResult(self.step_index, self.status, termination_reason=self.termination_reason)
        try:
            self._process_events()
            if self.finished:
                return StepResult(self.step_index, self.status, termination_reason=self.termination_reason)
            self._update_targets()
            self._metrics.integrate()
            moved, evacuated = self._move()
            self.step_index += 1
            if moved or evacuated:
                self._last_progress = self.step_index
            if self.step_index % self.config.metrics_config.density_interval_steps == 0:
                self._metrics.sample_density(self._agents.values())
            self._metrics.record(self.step_index, len(self._agents))
            self._assert_invariants()
            self._check_termination()
            return StepResult(self.step_index, self.status, moved, evacuated, self.termination_reason)
        except (AssertionError, RuntimeError, ArithmeticError, KeyError, IndexError) as error:
            self._finish("error", f"{type(error).__name__}: {error}")
            return StepResult(self.step_index, self.status, termination_reason=self.termination_reason)

    def snapshot(self) -> Snapshot:
        return Snapshot(
            self.run_id, self.step_index, self.step_index * self.config.dt_s,
            tuple(ActivePosition(agent.agent_id, agent.x, agent.y) for agent in self._agents.values()),
            tuple((agent.agent_id, agent.target) for agent in self._agents.values()),
            len(self._metrics.exit_events), tuple(self._metrics.exit_counts.items()),
            self.status, self._metrics.density(),
        )

    def result(self) -> RunResult:
        if not self.finished:
            raise RuntimeError("运行尚未结束，请先运行到终止状态或调用 cancel()")
        logs = list(self._event_records.values())
        logs.extend(EventRecord(e.event_id, e.exit_id, e.requested_step, None, "pending") for e in self._pending)
        logs.sort(key=lambda event: (event.requested_step, event.event_id))
        summary = self._metrics.summary()
        snapshot = self.snapshot()
        result = RunResult(
            self.run_id, "1.0", "0.1.0",
            (("python", platform.python_version()), ("numpy", np.__version__)),
            self.scenario, self.config, self._input_hash, "", self.status,
            self.termination_reason, self.step_index, summary, tuple(self._metrics.series),
            self._metrics.flow_series(self.step_index * self.config.dt_s),
            tuple(self._metrics.exit_events), tuple(logs), tuple(self._changes), snapshot,
            self._metrics.heatmap(self.step_index * self.config.dt_s),
        )
        return replace(result, logical_digest=logical_digest_for_result(result))


def initialize(scenario, config=None, *, allow_unreachable=False) -> Engine:
    """Copy/freeze inputs. The explicit test hook permits unreachable people."""
    scenario = decode(to_dict(scenario), Scenario)
    config = decode(to_dict(config or SimulationConfig()), SimulationConfig)
    validate_scenario(scenario, for_run=True, allow_unreachable=allow_unreachable).require_valid()
    validate_config(scenario, config).require_valid()
    # Canonical input ordering also makes hashes independent of array order.
    scenario = replace(
        scenario,
        agents=tuple(sorted(scenario.agents, key=lambda a: a.agent_id)),
        exits=tuple(sorted(scenario.exits, key=lambda e: e.exit_id)),
        events=tuple(sorted(scenario.events, key=lambda e: (e.requested_step, e.event_id))),
    )
    return Engine(scenario, config)


def run_headless(scenario, config=None, cancel_token=None, *, allow_unreachable=False) -> RunResult:
    engine = initialize(scenario, config, allow_unreachable=allow_unreachable)
    while not engine.finished:
        if cancel_token is not None and cancel_token.is_set():
            engine.cancel()
        else:
            engine.step()
    return engine.result()
