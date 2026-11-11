"""Metre-based contracts for the independently versioned continuous model."""

import math
from dataclasses import dataclass, replace

from ..storage.codec import decode
from ..storage.models import Scenario, to_dict
from ..storage.validation import validate_scenario

MODEL_VERSION = "continuous-v3"
SUPPORTED_MODEL_VERSIONS = ("continuous-v1", "continuous-v2", MODEL_VERSION)
SCHEMA_VERSION = "2.1"


@dataclass(frozen=True, slots=True)
class Rectangle:
    left_m: float
    top_m: float
    right_m: float
    bottom_m: float


@dataclass(frozen=True, slots=True)
class Exit:
    exit_id: str
    side: str
    start_m: float
    end_m: float
    depth_m: float = 0.1


@dataclass(frozen=True, slots=True)
class AgentInit:
    agent_id: str
    x_m: float
    y_m: float
    desired_speed_m_s: float = 1.0
    radius_m: float = 0.2
    reaction_time_s: float = 0.0


@dataclass(frozen=True, slots=True)
class ExitEvent:
    event_id: str
    exit_id: str
    requested_time_s: float
    action: str = "close"


# Keep source compatibility with the original close-only constructor.
CloseEvent = ExitEvent


@dataclass(frozen=True, slots=True)
class ContinuousScenario:
    scenario_id: str
    name: str
    width_m: float
    height_m: float
    walls: tuple[Rectangle, ...]
    exits: tuple[Exit, ...]
    agents: tuple[AgentInit, ...]
    events: tuple[ExitEvent, ...] = ()
    schema_version: str = SCHEMA_VERSION
    source_grid_cell_size_m: float | None = None


@dataclass(frozen=True, slots=True)
class ServiceRate:
    exit_id: str
    width_m: float
    rate_per_s: float
    calibration_id: str
    motion_signature: str


@dataclass(frozen=True, slots=True)
class PopulationClass:
    desired_speed_m_s: float
    radius_m: float
    weight: int = 1


@dataclass(frozen=True, slots=True)
class StrategyParams:
    beta: float = 1.0
    evaluation_interval_s: float = 1.0
    cohorts: int = 4
    cooldown_s: float = 2.0
    min_improvement_s: float = 1.0
    min_improvement_fraction: float = 0.1
    near_distance_m: float = 3.0
    blocked_window_s: float = 2.0
    max_congestion_switches: int = 2
    service_rates: tuple[ServiceRate, ...] = ()


@dataclass(frozen=True, slots=True)
class ContinuousConfig:
    exit_policy: str = "nearest"
    dt_s: float = 0.02
    max_steps: int = 30000
    backend: str = "jupedsim-cfsm-v2"
    time_gap_s: float = 1.0
    tactical_interval_s: float = 0.2
    neighbor_repulsion_strength: float = 8.0
    neighbor_repulsion_range_m: float = 0.1
    wall_repulsion_strength: float = 1.0
    wall_repulsion_range_m: float = 0.02
    density_cell_size_m: float = 0.5
    density_window_m: float = 1.5
    density_interval_s: float = 1.0
    stall_window_s: float = 25.0
    event_max_delay_s: float = 5.0
    movement_rule_version: str = MODEL_VERSION
    strategy_params: StrategyParams | None = None


@dataclass(frozen=True, slots=True)
class Position:
    agent_id: str
    x_m: float
    y_m: float
    vx_m_s: float
    vy_m_s: float
    radius_m: float
    target_exit_id: str | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    run_id: str
    step_index: int
    time_s: float
    active_positions: tuple[Position, ...]
    evacuated_count: int
    exit_counts: tuple[tuple[str, int], ...]
    status: str
    density: tuple[tuple[float | None, ...], ...]
    density_cell_size_m: float
    schema_version: str = "2.2"
    open_exit_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExitRecord:
    agent_id: str
    exit_id: str
    step_index: int
    time_s: float


@dataclass(frozen=True, slots=True)
class EventRecord:
    event_id: str
    requested_time_s: float
    actual_time_s: float | None
    status: str
    exit_id: str = ""
    action: str = "close"
    superseded_by: str | None = None


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    time_s: float
    evacuated_count: int
    remaining_count: int


@dataclass(frozen=True, slots=True)
class Metrics:
    initial_count: int
    evacuated_count: int
    remaining_count: int
    completion_rate: float
    t95_s: float | None
    t100_s: float | None
    mean_blocked_wait_s: float
    max_local_density_per_m2: float
    distance_walked_m: tuple[tuple[str, float], ...]
    contact_corrections: int = 0
    navigation_yields: int = 0
    mean_congestion_switches: float = 0.0


@dataclass(frozen=True, slots=True)
class TargetChange:
    agent_id: str
    time_s: float
    old_exit_id: str | None
    new_exit_id: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class AgentSummary:
    agent_id: str
    initial_exit_id: str | None
    departed_exit_id: str | None
    distance_lower_bound_m: float
    walked_distance_m: float
    congestion_switches: int
    forced_reselections: int
    blocked_wait_s: float


@dataclass(frozen=True, slots=True)
class StepResult:
    step_index: int
    status: str
    termination_reason: str | None


@dataclass(frozen=True, slots=True)
class ContinuousResult:
    run_id: str
    scenario: ContinuousScenario
    config: ContinuousConfig
    input_hash: str
    logical_digest: str
    status: str
    termination_reason: str | None
    step_index: int
    metrics: Metrics
    exit_events: tuple[ExitRecord, ...]
    event_log: tuple[EventRecord, ...]
    series: tuple[SeriesPoint, ...]
    final_snapshot: Snapshot
    heatmap: tuple[tuple[float | None, ...], ...]
    schema_version: str = "2.2"
    program_version: str = "0.7.0-continuous"
    dependency_versions: tuple[tuple[str, str], ...] = ()
    initial_targets: tuple[tuple[str, str | None], ...] = ()
    target_changes: tuple[TargetChange, ...] = ()
    agent_summaries: tuple[AgentSummary, ...] = ()
    source_hash: str = ""


def from_grid_scenario(scenario: Scenario, *, radius_m=0.2, source_dt_s=0.25):
    """Convert cell centres and physical times, preserving the building's size."""
    scenario = decode(to_dict(scenario), Scenario)
    validate_scenario(scenario, for_run=True).require_valid()
    if not math.isfinite(source_dt_s) or source_dt_s <= 0:
        raise ValueError("原场景时间步长必须大于零")
    h = scenario.cell_size_m
    rectangles = []
    previous = {}
    for y, row in enumerate(scenario.grid):
        current = {}
        x = 0
        while x < scenario.width:
            if row[x] != 1:
                x += 1
                continue
            start = x
            while x < scenario.width and row[x] == 1:
                x += 1
            key = (start, x)
            if key in previous:
                index = previous[key]
                rectangles[index] = replace(rectangles[index], bottom_m=(y + 1) * h)
            else:
                index = len(rectangles)
                rectangles.append(Rectangle(start * h, y * h, x * h, (y + 1) * h))
            current[key] = index
        previous = current
    exits = []
    for exit_ in sorted(scenario.exits, key=lambda item: item.exit_id):
        xs, ys = zip(*exit_.cells)
        if ys[0] in (0, scenario.height - 1):
            side = "top" if ys[0] == 0 else "bottom"
            start, end = min(xs) * h, (max(xs) + 1) * h
        else:
            side = "left" if xs[0] == 0 else "right"
            start, end = min(ys) * h, (max(ys) + 1) * h
        exits.append(Exit(exit_.exit_id, side, start, end, h))
    agents = tuple(
        AgentInit(a.agent_id, (a.x + 0.5) * h, (a.y + 0.5) * h,
                  a.speed_m_s, radius_m, a.reaction_steps * source_dt_s)
        for a in sorted(scenario.agents, key=lambda item: item.agent_id)
    )
    events = tuple(
        CloseEvent(e.event_id, e.exit_id, e.requested_step * source_dt_s)
        for e in scenario.events
    )
    return ContinuousScenario(
        scenario.scenario_id, scenario.name, scenario.width * h, scenario.height * h,
        tuple(rectangles), tuple(exits), agents, events, source_grid_cell_size_m=h,
    )
