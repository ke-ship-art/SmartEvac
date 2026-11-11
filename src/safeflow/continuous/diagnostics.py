"""Optional observations with no feedback into movement or policy state."""

import csv
import math
from collections import Counter
from pathlib import Path

import numpy as np


class Diagnostics:
    def __init__(self, regions=()):
        self.assignments = []
        self.decisions = []
        self.exits = []
        self.regions = []
        self.region_definitions = tuple(regions)
        self.previous_members = {}

    def decision(self, **row):
        self.decisions.append({key: None if isinstance(value, float) and not math.isfinite(value) else value
                               for key, value in row.items()})

    def sample(self, engine, phase="step_end"):
        time_s = engine.step_index * engine.config.dt_s
        counts = Counter(agent.target for agent in engine.agents.values())
        if sum(counts.values()) != len(engine.agents):
            raise RuntimeError("diagnostic_population_conservation")
        for exit_id in sorted(engine.exit_counts):
            self.assignments.append({"step": engine.step_index, "time_s": time_s, "phase": phase, "exit_id": exit_id,
                                     "assigned": counts[exit_id], "unassigned": counts[None],
                                     "remaining": len(engine.agents)})
            near = blocked = 0
            if exit_id in engine.open_ids:
                for agent in engine.agents.values():
                    _, distance = engine.geometry.route(agent.position, agent.init.radius_m + 1e-6, exit_id)
                    if distance <= 3.0:
                        near += 1
                        blocked += engine.last_blocked[agent.init.agent_id] > time_s - 2.0 + 1e-9
            flow = sum(record.exit_id == exit_id and time_s - 1.0 < record.time_s <= time_s
                       for record in engine.exit_events)
            self.exits.append({"step": engine.step_index, "time_s": time_s, "phase": phase, "exit_id": exit_id,
                               "near_count": near, "recently_blocked_count": blocked,
                               "assigned": counts[exit_id], "departures_last_second": flow,
                               "open": exit_id in engine.open_ids})
        agents = list(engine.agents.values())
        opposing = 0
        for i, first in enumerate(agents):
            if first.waypoint is None:
                continue
            heading = first.waypoint - first.position
            for second in agents[i + 1:]:
                if second.waypoint is None or first.target == second.target:
                    continue
                offset = second.position - first.position
                distance = float(np.linalg.norm(offset))
                if distance < 2.0 and distance > 1e-8:
                    other = second.waypoint - second.position
                    toward = float(np.dot(heading, offset)) / max(np.linalg.norm(heading) * distance, 1e-12)
                    reverse = float(np.dot(other, -offset)) / max(np.linalg.norm(other) * distance, 1e-12)
                    opposing += toward > 0.5 and reverse > 0.5
        self.regions.append({"step": engine.step_index, "time_s": time_s, "phase": phase,
                             "region": "whole_domain", "population": len(agents),
                             "opposing_direction_pairs_within_2m": opposing})
        from shapely.geometry import box
        for name, rectangle in self.region_definitions:
            members = {agent.init.agent_id for agent in agents
                       if rectangle.left_m <= agent.position[0] < rectangle.right_m
                       and rectangle.top_m <= agent.position[1] < rectangle.bottom_m}
            area = engine.geometry.walkable.intersection(box(rectangle.left_m, rectangle.top_m,
                                                            rectangle.right_m, rectangle.bottom_m)).area
            previous = self.previous_members.get(name, members)
            self.regions.append({"step": engine.step_index, "time_s": time_s, "phase": phase,
                                 "region": name, "population": len(members),
                                 "opposing_direction_pairs_within_2m": None,
                                 "area_m2": area, "density_per_m2": len(members) / area if area else None,
                                 "entries_since_sample": len(members - previous),
                                 "departures_since_sample": len(previous - members)})
            self.previous_members[name] = members

    def write(self, directory, result):
        from dataclasses import asdict
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        tables = {"assignment_series": self.assignments, "switch_events": self.decisions,
                  "exit_diagnostics": self.exits, "region_diagnostics": self.regions,
                  "agent_summary": [asdict(row) for row in result.agent_summaries]}
        for name, rows in tables.items():
            path = directory / f"{name}.csv"
            temporary = path.with_suffix(".csv.tmp")
            try:
                with temporary.open("w", encoding="utf-8", newline="") as stream:
                    defaults = {"switch_events": ["agent_id", "step", "time_s", "old_target", "candidate",
                                                   "current_cost_s", "candidate_cost_s", "accepted", "reason"],
                                "agent_summary": ["agent_id", "initial_exit_id", "departed_exit_id",
                                                  "distance_lower_bound_m", "walked_distance_m", "congestion_switches",
                                                  "forced_reselections", "blocked_wait_s"]}
                    fieldnames = list(dict.fromkeys(key for row in rows for key in row)) or defaults.get(name, ["step", "time_s"])
                    if fieldnames:
                        writer = csv.DictWriter(stream, fieldnames=fieldnames)
                        writer.writeheader()
                        writer.writerows(rows)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
