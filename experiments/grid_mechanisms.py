"""Historical grid controls. Movement and random arbitration are inherited."""

from collections import Counter
import math

from safeflow.core.simulation import Engine, initialize
from safeflow.continuous.models import StrategyParams
from safeflow.continuous.policies import due, initial_capacity_assignment


class MechanismEngine(Engine):
    def configure(self, mechanism):
        self.mechanism = mechanism
        self.recent_blocked = dict.fromkeys(self._agents, -math.inf)
        if mechanism == "capacity":
            walks = {key: {exit_id: (int(field[agent.y, agent.x]) + 1) * self.scenario.cell_size_m / agent.speed
                           for exit_id, field in self._fields.items() if field[agent.y, agent.x] >= 0}
                     for key, agent in self._agents.items()}
            for key, target in initial_capacity_assignment(walks, self._rates).items():
                self._agents[key].target = target
        return self

    def _update_targets(self):
        if self.mechanism == "C0":
            return super()._update_targets()
        assigned = Counter(agent.target for agent in self._agents.values())
        params = self.config.strategy_params
        clock = StrategyParams(evaluation_interval_s=params.evaluation_interval_steps * self.config.dt_s,
                               cooldown_s=params.cooldown_s)
        time_s = self.step_index * self.config.dt_s
        local = Counter(agent.target for agent in self._agents.values()
                        if agent.target is not None and self._fields[agent.target][agent.y, agent.x] <= 6
                        and self.recent_blocked[agent.agent_id] > time_s - 2.0 + 1e-9)
        updates = []
        for agent in self._agents.values():
            candidates = self._reachable(agent)
            if agent.target not in candidates:
                target = min(candidates, key=lambda key: (self._fields[key][agent.y, agent.x], key), default=None)
                updates.append((agent, target, "unreachable"))
                continue
            if self.mechanism == "capacity" or (agent.x, agent.y) in self._exit_cells:
                continue
            schedule = "C1" if self.mechanism in ("C1", "C3") else "B-v1"
            if self.mechanism == "C1-natural":
                schedule = "C1-natural"
            if not due(time_s, self.config.dt_s, agent.agent_id, schedule, clock):
                continue
            costs = {}
            for exit_id in candidates:
                distance = int(self._fields[exit_id][agent.y, agent.x])
                own = agent.target == exit_id
                demand = assigned[exit_id] - int(own)
                if self.mechanism in ("C2", "C3"):
                    counted = own and distance <= 6 and self.recent_blocked[agent.agent_id] > time_s - 2.0 + 1e-9
                    demand = local[exit_id] - int(counted)
                costs[exit_id] = (distance + 1) * self.scenario.cell_size_m / agent.speed + params.beta * max(0, demand) / self._rates[exit_id]
            candidate = min(costs, key=lambda key: (costs[key], key))
            improvement = costs[agent.target] - costs[candidate]
            if ((self.step_index - agent.last_switch_step) * self.config.dt_s > params.cooldown_s
                    and improvement > params.min_improvement_s
                    and improvement > costs[agent.target] * params.min_improvement_fraction):
                updates.append((agent, candidate, "congestion"))
        for update in updates:
            self._set_target(*update)

    def step(self):
        before = self._metrics.blocked.copy()
        result = super().step()
        for key, value in self._metrics.blocked.items():
            if value > before[key]:
                self.recent_blocked[key] = self.step_index * self.config.dt_s
        return result


def run(scene, config, mechanism):
    original = initialize(scene, config)
    engine = MechanismEngine(original.scenario, original.config).configure(mechanism)
    while not engine.finished:
        engine.step()
    return engine.result()
