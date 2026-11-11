"""Exit decisions in physical units, independent of the movement integrator."""

import hashlib
import math
from collections import Counter

import numpy as np

from .models import StrategyParams, PopulationClass

POLICIES = ("nearest", "capacity", "capacity-safe", "B-v1", "C1", "C1-natural", "C2", "C3", "B-v2")


def motion_signature(config, speed, radius, *, legacy=False):
    from ..core.simulation import canonical_hash
    keys = ("movement_rule_version", "backend", "dt_s", "time_gap_s",
            "neighbor_repulsion_strength", "neighbor_repulsion_range_m",
            "wall_repulsion_strength", "wall_repulsion_range_m")
    if not legacy:
        keys += ("tactical_interval_s",)
    return canonical_hash({"motion": {key: getattr(config, key) for key in keys},
                           "speed_m_s": speed, "radius_m": radius, "jupedsim": "1.4.2"})


def normalize_profile(profile):
    """Canonical mobile composition; weights are ratios, never agent ids."""
    counts = Counter()
    for item in profile:
        if (not math.isfinite(item.desired_speed_m_s) or not math.isfinite(item.radius_m)
                or not 0 < item.desired_speed_m_s <= 3 or not 0 < item.radius_m <= 1
                or type(item.weight) is not int or item.weight <= 0):
            raise ValueError("混合标定须使用正速度、正半径和正整数权重；零速度人员不进入出口队列")
        counts[item.desired_speed_m_s, item.radius_m] += item.weight
    if not counts:
        return ()
    divisor = math.gcd(*counts.values())
    return tuple(PopulationClass(speed, radius, count // divisor)
                 for (speed, radius), count in sorted(counts.items()))


def population_profile(agents):
    return normalize_profile(PopulationClass(a.desired_speed_m_s, a.radius_m)
                             for a in agents if a.desired_speed_m_s > 0)


def profile_signature(config, profile, *, legacy=False):
    from ..core.simulation import canonical_hash
    profile = normalize_profile(profile)
    if len(profile) == 1:
        item = profile[0]
        return motion_signature(config, item.desired_speed_m_s, item.radius_m, legacy=legacy)
    return canonical_hash({"revision": "mobile-mixture-v1", "components": [
        (motion_signature(config, item.desired_speed_m_s, item.radius_m, legacy=legacy), item.weight)
        for item in profile]})


def scheduled_finish(arrivals, rate):
    finish = 0.0
    total = 0.0
    for arrival, _ in sorted(arrivals):
        finish = max(finish, arrival) + 1.0 / rate
        total += finish
    return finish, total


def initial_capacity_assignment(walks, rates, fixed=None):
    queues = {exit_id: [] for exit_id in rates}
    tails = dict.fromkeys(rates, 0.0)
    totals = dict.fromkeys(rates, 0.0)
    targets = dict(fixed or {})
    for agent_id, target in targets.items():
        queues[target].append((walks[agent_id][target], agent_id))
    for exit_id in rates:
        tails[exit_id], totals[exit_id] = scheduled_finish(queues[exit_id], rates[exit_id])

    def priority(agent_id):
        times = sorted(walks[agent_id].values())
        regret = times[1] - times[0] if len(times) > 1 else math.inf
        return len(times), -regret, agent_id

    reachable = {key: choices for key, choices in walks.items() if choices}
    for agent_id in sorted(reachable, key=priority):
        if agent_id in targets:
            continue
        choices = []
        for exit_id, travel in walks[agent_id].items():
            tail, total = scheduled_finish([*queues[exit_id], (travel, agent_id)], rates[exit_id])
            makespan = max([tail, *(value for key, value in tails.items() if key != exit_id)])
            choices.append((makespan, total - totals[exit_id], travel, exit_id))
        exit_id = min(choices)[-1]
        targets[agent_id] = exit_id
        queues[exit_id].append((walks[agent_id][exit_id], agent_id))
        tails[exit_id], totals[exit_id] = scheduled_finish(queues[exit_id], rates[exit_id])
    return targets


def due(time_s, dt_s, agent_id, policy, params):
    interval = params.evaluation_interval_s
    staggered = policy in ("C1", "C1-natural", "C3", "B-v2")
    phase = int.from_bytes(hashlib.sha256(agent_id.encode()).digest()[:8], "big") % params.cohorts
    offset = phase * interval / params.cohorts if staggered else 0.0
    gate = 0.0 if policy == "C1-natural" else interval * (math.floor(params.cooldown_s / interval) + 1)
    origin = gate + offset
    current = math.floor((time_s - origin + 1e-9) / interval)
    previous = math.floor((time_s - dt_s - origin + 1e-9) / interval)
    return time_s > 0 and current >= 0 and current > previous


class ExitPolicy:
    def __init__(self, engine):
        self.engine = engine
        self.params = engine.config.strategy_params or StrategyParams()
        self.rates = {rate.exit_id: rate.rate_per_s for rate in self.params.service_rates}
        self.last_switch = dict.fromkeys(engine.agents, 0.0)
        self.switches = dict.fromkeys(engine.agents, 0)

    def walks(self, eligible=None):
        result = {}
        for agent_id, agent in self.engine.agents.items():
            times = {}
            if agent.init.desired_speed_m_s == 0:
                result[agent_id] = times
                continue
            exits = self.engine.open_ids if eligible is None or agent_id in eligible else {agent.target} & self.engine.open_ids
            for exit_id in sorted(exits):
                _, distance = self.engine.geometry.route(agent.position, agent.init.radius_m + 1e-6, exit_id)
                if math.isfinite(distance):
                    times[exit_id] = distance / agent.init.desired_speed_m_s
            result[agent_id] = times
        return result

    def arrival_times(self, walks):
        time_s = self.engine.step_index * self.engine.config.dt_s
        return {
            agent_id: {exit_id: travel + max(0., self.engine.agents[agent_id].init.reaction_time_s - time_s)
                       for exit_id, travel in choices.items()}
            for agent_id, choices in walks.items()
        }

    def initialize(self, *, after_closure=False):
        policy = self.engine.config.exit_policy
        if policy in ("capacity", "capacity-safe", "B-v2") and len(self.engine.open_ids) > 1:
            walks = self.walks()
            if not any(walks.values()):
                return
            fixed = {}
            if after_closure:
                time_s = self.engine.step_index * self.engine.config.dt_s
                for key, agent in self.engine.agents.items():
                    if agent.target is None or agent.target not in walks[key]:
                        continue
                    distance = walks[key].get(agent.target, math.inf) * agent.init.desired_speed_m_s
                    near = distance <= self.params.near_distance_m or self.in_exit_zone(agent)
                    narrow = not self.engine.geometry.point_clear(agent.position, 2 * agent.init.radius_m)
                    recent = self.switches[key] > 0 and time_s - self.last_switch[key] <= self.params.cooldown_s
                    if near or narrow or recent:
                        fixed[key] = agent.target
            elif policy in ("capacity-safe", "B-v2"):
                fixed = {key: agent.target for key, agent in self.engine.agents.items()
                         if agent.target is not None
                         and agent.target in walks[key]
                         and not self.engine.geometry.point_clear(agent.position, 2 * agent.init.radius_m)}
            open_rates = {exit_id: self.rates[exit_id] for exit_id in sorted(self.engine.open_ids)}
            targets = initial_capacity_assignment(self.arrival_times(walks), open_rates, fixed)
            for agent_id, target in targets.items():
                self.engine.agents[agent_id].target = target
                self.engine.agents[agent_id].waypoint = self.engine.geometry.route(
                    self.engine.agents[agent_id].position,
                    self.engine.agents[agent_id].init.radius_m + 1e-6, target,
                )[0]

    def update(self):
        engine, params = self.engine, self.params
        policy = engine.config.exit_policy
        if policy in ("nearest", "capacity", "capacity-safe") or len(engine.open_ids) <= 1:
            return
        time_s = engine.step_index * engine.config.dt_s
        eligible = [agent_id for agent_id, agent in engine.agents.items()
                    if agent.target is not None and agent.init.desired_speed_m_s > 0
                    and time_s >= agent.init.reaction_time_s
                    and due(time_s, engine.config.dt_s, agent_id, policy, params)
                    and not self.in_exit_zone(agent)]
        if not eligible:
            return
        walks = self.walks(set(eligible))
        arrival_times = self.arrival_times(walks)
        assigned = Counter(agent.target for agent in engine.agents.values() if agent.init.desired_speed_m_s > 0)
        local = Counter()
        for agent_id, agent in engine.agents.items():
            if agent.init.desired_speed_m_s == 0:
                continue
            distance = walks[agent_id].get(agent.target, math.inf) * agent.init.desired_speed_m_s
            recent = engine.last_blocked[agent_id] > time_s - params.blocked_window_s + 1e-9
            if distance <= params.near_distance_m and recent:
                local[agent.target] += 1
        arrivals = {exit_id: sorted((arrival_times[agent_id][exit_id], agent_id)
                                   for agent_id, agent in engine.agents.items()
                                   if agent.target == exit_id and exit_id in walks[agent_id])
                    for exit_id in engine.open_ids}
        updates = []
        for agent_id in eligible:
            agent = engine.agents[agent_id]
            costs = {}
            for exit_id, travel in walks[agent_id].items():
                arrival = arrival_times[agent_id][exit_id]
                if policy == "B-v2":
                    preceding = [item for item in arrivals[exit_id]
                                 if item[1] != agent_id and item <= (arrival, agent_id)]
                    finish, _ = scheduled_finish(preceding, self.rates[exit_id])
                    waiting = max(0.0, finish - arrival)
                elif policy in ("C2", "C3"):
                    own_recent = engine.last_blocked[agent_id] > time_s - params.blocked_window_s + 1e-9
                    own = agent.target == exit_id and travel * agent.init.desired_speed_m_s <= params.near_distance_m and own_recent
                    waiting = max(0, local[exit_id] - int(own)) / self.rates[exit_id]
                else:
                    waiting = max(0, assigned[exit_id] - int(agent.target == exit_id)) / self.rates[exit_id]
                costs[exit_id] = arrival + params.beta * waiting
            if not costs:
                continue
            candidate = min(costs, key=lambda key: (costs[key], key))
            current_cost = costs.get(agent.target, math.inf)
            improvement = current_cost - costs[candidate]
            reason = "threshold"
            accepted = improvement > params.min_improvement_s and improvement > current_cost * params.min_improvement_fraction
            if accepted and time_s - self.last_switch[agent_id] <= params.cooldown_s + 1e-9:
                accepted, reason = False, "cooldown"
            if accepted and policy == "B-v2" and self.switches[agent_id] >= params.max_congestion_switches:
                accepted, reason = False, "switch_budget"
            if accepted and policy == "B-v2":
                waypoint = engine.geometry.route(agent.position, agent.init.radius_m + 1e-6, candidate)[0]
                narrow = not engine.geometry.point_clear(agent.position, 2 * agent.init.radius_m)
                if narrow and agent.waypoint is not None and waypoint is not None:
                    before, after = agent.waypoint - agent.position, waypoint - agent.position
                    if float(np.dot(before, after)) < 0:
                        accepted, reason = False, "passage_commitment"
            if accepted:
                reason = "congestion"
                updates.append((agent_id, candidate))
            engine.record_decision(agent_id, candidate, current_cost, costs[candidate], accepted, reason,
                                   walks[agent_id].get(agent.target), walks[agent_id][candidate])
        for agent_id, target in updates:
            engine.change_target(agent_id, target, "congestion")
            self.last_switch[agent_id] = time_s
            self.switches[agent_id] += 1

    def in_exit_zone(self, agent):
        x, y = agent.position
        for exit_ in self.engine.scenario.exits:
            if exit_.exit_id not in self.engine.open_ids:
                continue
            portal = self.engine.geometry.portal_rectangle(exit_)
            dx = max(portal.left_m - x, 0.0, x - portal.right_m)
            dy = max(portal.top_m - y, 0.0, y - portal.bottom_m)
            if math.hypot(dx, dy) <= agent.init.radius_m:
                return True
        return False
