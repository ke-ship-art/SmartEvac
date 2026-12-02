"""Freeze generated people into the scenario before running a strategy."""

from dataclasses import replace

from .pathfinding import build_distance_fields
from .randomness import event_priority
from ..storage.models import AgentInit, Cell, Scenario, ValidationError, ValidationIssue, ValidationReport
from ..storage.validation import validate_scenario


def generate_population(scenario: Scenario, count: int, seed: int, *, speed_m_s=1.0, reaction_steps=0, cells=None) -> Scenario:
    validate_scenario(scenario).require_valid()
    if type(count) is not int or not 0 <= count <= 300:
        raise ValueError("人数必须为 0—300 的整数")
    allowed = None if cells is None else set(cells)
    reachable = None
    if count > 0 and scenario.exits:
        fields = build_distance_fields(scenario)
        reachable = {
            (x, y) for y in range(scenario.height) for x in range(scenario.width)
            if any(field[y, x] >= 0 for field in fields.values())
        }
    candidates = [
        (x, y) for y, row in enumerate(scenario.grid) for x, value in enumerate(row)
        if value == Cell.FREE
        and (allowed is None or (x, y) in allowed)
        and (reachable is None or (x, y) in reachable)
    ]
    candidates.sort(key=lambda cell: (event_priority(seed, 0, "population", "", cell[1] * scenario.width + cell[0]), cell))
    if count > len(candidates):
        raise ValidationError(ValidationReport((ValidationIssue("agents", "capacity", "生成区域容纳不下指定人数"),)))
    agents = tuple(AgentInit(f"p{i:04d}", x, y, speed_m_s, reaction_steps) for i, (x, y) in enumerate(candidates[:count]))
    result = replace(scenario, agents=agents, generation_seed=seed)
    validate_scenario(result, for_run=count > 0).require_valid()
    return result
