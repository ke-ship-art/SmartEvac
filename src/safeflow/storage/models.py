"""Version 1.0 contracts. Coordinates are (x, y), grid indexing is [y][x]."""

from dataclasses import asdict, dataclass, field, is_dataclass
from enum import IntEnum
from typing import Any

SCHEMA_VERSION = "1.0"
MOVEMENT_RULE_VERSION = "conservative-v1"
TERMINAL_STATUSES = frozenset({
    "completed", "trapped", "stalled", "timeout", "cancelled", "error",
})


class Cell(IntEnum):
    FREE = 0
    WALL = 1
    EXIT = 2


@dataclass(frozen=True, slots=True)
class AgentInit:
    agent_id: str
    x: int
    y: int
    speed_m_s: float = 1.0
    reaction_steps: int = 0


@dataclass(frozen=True, slots=True)
class Exit:
    exit_id: str
    cells: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class ExitCloseEvent:
    event_id: str
    exit_id: str
    requested_step: int


@dataclass(frozen=True, slots=True)
class Scenario:
    scenario_id: str
    name: str
    width: int
    height: int
    grid: tuple[tuple[int, ...], ...]
    exits: tuple[Exit, ...]
    agents: tuple[AgentInit, ...]
    cell_size_m: float = 0.5
    events: tuple[ExitCloseEvent, ...] = ()
    schema_version: str = SCHEMA_VERSION
    generation_seed: int | None = None


@dataclass(frozen=True, slots=True)
class ServiceRate:
    exit_id: str
    rate_per_s: float
    calibration_id: str
    width_cells: int
    speed_m_s: float = 1.0
    cell_size_m: float = 0.5
    dt_s: float = 0.25
    movement_rule_version: str = MOVEMENT_RULE_VERSION


@dataclass(frozen=True, slots=True)
class StrategyParams:
    beta: float = 1.0
    evaluation_interval_steps: int = 4
    min_improvement_s: float = 1.0
    min_improvement_fraction: float = 0.1
    cooldown_s: float = 2.0
    service_rates: tuple[ServiceRate, ...] = ()


@dataclass(frozen=True, slots=True)
class MetricsConfig:
    density_interval_steps: int = 4
    flow_window_s: float = 1.0


@dataclass(frozen=True, slots=True)
class StallConfig:
    window_s: float = 20.0
    grace_s: float = 5.0


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    dt_s: float = 0.25
    max_steps: int = 2400
    strategy: str = "A"
    motion_seed: int = 0
    strategy_params: StrategyParams = field(default_factory=StrategyParams)
    metrics_config: MetricsConfig = field(default_factory=MetricsConfig)
    stall_config: StallConfig = field(default_factory=StallConfig)
    movement_rule_version: str = MOVEMENT_RULE_VERSION
    allow_zero_speed: bool = False


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    path: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.issues

    def require_valid(self) -> None:
        if self.issues:
            raise ValidationError(self)


class ValidationError(ValueError):
    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__("\n".join(f"{i.path}: {i.message}" for i in report.issues))


@dataclass(frozen=True, slots=True)
class ActivePosition:
    agent_id: str
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    run_id: str
    step_index: int
    time_s: float
    active_positions: tuple[ActivePosition, ...]
    target_exit_ids: tuple[tuple[str, str | None], ...]
    evacuated_count: int
    exit_counts: tuple[tuple[str, int], ...]
    status: str
    density: tuple[tuple[float | None, ...], ...]


@dataclass(frozen=True, slots=True)
class ExitRecord:
    agent_id: str
    exit_id: str
    step_index: int
    time_s: float


@dataclass(frozen=True, slots=True)
class EventRecord:
    event_id: str
    exit_id: str
    requested_step: int
    actual_step: int | None
    status: str


@dataclass(frozen=True, slots=True)
class TargetChange:
    agent_id: str
    step_index: int
    previous_exit_id: str | None
    target_exit_id: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    step_index: int
    time_s: float
    evacuated_count: int
    remaining_count: int
    exit_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class FlowPoint:
    start_s: float
    end_s: float
    exit_flows_per_s: tuple[tuple[str, float], ...]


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
    mean_target_changes: float
    blocked_steps: tuple[tuple[str, int], ...]
    target_change_counts: tuple[tuple[str, int], ...]
    exit_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class StepResult:
    step_index: int
    status: str
    moved_agent_ids: tuple[str, ...] = ()
    evacuated_agent_ids: tuple[str, ...] = ()
    termination_reason: str | None = None


@dataclass(frozen=True, slots=True)
class RunResult:
    run_id: str
    schema_version: str
    program_version: str
    dependency_versions: tuple[tuple[str, str], ...]
    scenario: Scenario
    config: SimulationConfig
    input_hash: str
    logical_digest: str
    status: str
    termination_reason: str | None
    step_index: int
    metrics: Metrics
    series: tuple[SeriesPoint, ...]
    flows: tuple[FlowPoint, ...]
    exit_events: tuple[ExitRecord, ...]
    event_log: tuple[EventRecord, ...]
    target_changes: tuple[TargetChange, ...]
    final_snapshot: Snapshot
    heatmap: tuple[tuple[float | None, ...], ...]
    output_files: tuple[str, ...] = ()


def to_dict(value: Any) -> Any:
    """Return JSON-compatible values without mutating a public object."""
    if isinstance(value, IntEnum):
        return int(value)
    if is_dataclass(value):
        return to_dict(asdict(value))
    if isinstance(value, dict):
        return {key: to_dict(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_dict(item) for item in value]
    return value
