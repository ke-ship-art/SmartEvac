"""SmartEvac's Qt-independent simulation core."""

__version__ = "0.1.0"

from .core.simulation import Engine, initialize, run_headless
from .storage.models import (
    AgentInit, Exit, ExitCloseEvent, Scenario, SimulationConfig,
    Snapshot, RunResult, StrategyParams, ServiceRate,
)
from .storage.validation import validate_scenario, validate_config

__all__ = [
    "Engine", "initialize", "run_headless", "AgentInit", "Exit",
    "ExitCloseEvent", "Scenario", "SimulationConfig", "Snapshot", "RunResult",
    "StrategyParams", "ServiceRate", "validate_scenario", "validate_config",
]
