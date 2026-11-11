"""Continuous-space movement model, using metre-based protocol 2.0."""

from .engine import initialize_continuous, run_continuous_headless
from .models import (
    AgentInit, CloseEvent, ExitEvent, ContinuousConfig, ContinuousResult, ContinuousScenario,
    Exit, Rectangle, Snapshot, ServiceRate, StrategyParams, PopulationClass, from_grid_scenario,
)

__all__ = [
    "initialize_continuous", "run_continuous_headless", "from_grid_scenario",
    "AgentInit", "CloseEvent", "ExitEvent", "ContinuousConfig", "ContinuousScenario", "PopulationClass",
    "ContinuousResult", "Exit", "Rectangle", "Snapshot", "ServiceRate", "StrategyParams",
]
