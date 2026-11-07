"""Metric definitions and deterministic 3x3 density sampling."""

import math

import numpy as np

from ..storage.models import Cell, FlowPoint, Metrics, SeriesPoint


def _window_sum(values):
    padded = np.pad(values, 1)
    height, width = values.shape
    result = np.zeros(values.shape, dtype=float)
    for dy in range(3):
        for dx in range(3):
            result += padded[dy:dy + height, dx:dx + width]
    return result


def matrix_tuple(values, valid):
    return tuple(tuple(float(value) if allowed else None for value, allowed in zip(row, mask)) for row, mask in zip(values, valid))


class MetricCollector:
    def __init__(self, scenario, config, open_ids):
        self.scenario = scenario
        self.config = config
        self.initial_count = len(scenario.agents)
        self.blocked = {a.agent_id: 0 for a in sorted(scenario.agents, key=lambda item: item.agent_id)}
        self.switches = dict.fromkeys(self.blocked, 0)
        self.exit_counts = {e.exit_id: 0 for e in sorted(scenario.exits, key=lambda item: item.exit_id)}
        self.t95 = None
        self.t100 = None
        self.peak_density = 0.0
        self.density_values = np.zeros((scenario.height, scenario.width), dtype=float)
        self.heat_integral = np.zeros_like(self.density_values)
        self.heat_valid = np.zeros_like(self.density_values, dtype=bool)
        self.valid = np.zeros_like(self.density_values, dtype=bool)
        self.series = []
        self.exit_events = []
        self.set_topology(open_ids)

    def set_topology(self, open_ids):
        self.valid = np.array(self.scenario.grid) == Cell.FREE
        for exit_ in self.scenario.exits:
            if exit_.exit_id in open_ids:
                for x, y in exit_.cells:
                    self.valid[y, x] = True
        self.areas = _window_sum(self.valid) * self.scenario.cell_size_m ** 2
        self.heat_valid |= self.valid

    def sample_density(self, agents):
        occupancy = np.zeros_like(self.density_values)
        for agent in agents:
            occupancy[agent.y, agent.x] = 1
        counts = _window_sum(occupancy)
        self.density_values = np.divide(counts, self.areas, out=np.zeros_like(counts), where=self.areas > 0)
        self.density_values[~self.valid] = 0
        self.peak_density = max(self.peak_density, float(self.density_values.max()))

    def integrate(self):
        # The last sampled density is held until the next sample.
        self.heat_integral += self.density_values * self.config.dt_s

    def record(self, step, remaining):
        evacuated = sum(self.exit_counts.values())
        time_s = step * self.config.dt_s
        if self.t95 is None and evacuated >= math.ceil(0.95 * self.initial_count):
            self.t95 = time_s
        if not remaining:
            self.t100 = time_s
        self.series.append(SeriesPoint(step, time_s, evacuated, remaining, tuple(self.exit_counts.items())))

    def summary(self):
        evacuated = sum(self.exit_counts.values())
        return Metrics(
            self.initial_count, evacuated, self.initial_count - evacuated,
            evacuated / self.initial_count, self.t95, self.t100,
            sum(self.blocked.values()) * self.config.dt_s / self.initial_count,
            self.peak_density, sum(self.switches.values()) / self.initial_count,
            tuple(self.blocked.items()), tuple(self.switches.items()), tuple(self.exit_counts.items()),
        )

    def flow_series(self, duration):
        if duration <= 0:
            return ()
        window = self.config.metrics_config.flow_window_s
        count = max(1, math.ceil(duration / window - 1e-12))
        buckets = [dict.fromkeys(self.exit_counts, 0) for _ in range(count)]
        # Each bin includes its right endpoint and excludes its left endpoint.
        for event in self.exit_events:
            index = max(0, math.ceil(event.time_s / window - 1e-12) - 1)
            buckets[min(index, count - 1)][event.exit_id] += 1
        return tuple(
            FlowPoint(i * window, min((i + 1) * window, duration), tuple(
                (exit_id, value / (min((i + 1) * window, duration) - i * window))
                for exit_id, value in bucket.items()
            )) for i, bucket in enumerate(buckets)
        )

    def density(self):
        return matrix_tuple(self.density_values, self.valid)

    def heatmap(self, duration):
        values = self.heat_integral / duration if duration > 0 else np.zeros_like(self.heat_integral)
        return matrix_tuple(values, self.heat_valid)
