"""Continuous-space movement model, using metre-based protocol 2.0."""

from .engine import initialize_continuous, run_continuous_headless
from .models import (
    AgentInit, CloseEvent, ContinuousConfig, ContinuousResult, ContinuousScenario,
    Exit, Rectangle, Snapshot, ServiceRate, StrategyParams, from_grid_scenario,
)

__all__ = [
    "initialize_continuous", "run_continuous_headless", "from_grid_scenario",
    "AgentInit", "CloseEvent", "ContinuousConfig", "ContinuousScenario",
    "ContinuousResult", "Exit", "Rectangle", "Snapshot", "ServiceRate", "StrategyParams",
]
