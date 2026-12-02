"""Runtime guards survive -O and route pruning preserves complete queue decisions."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
pytest.importorskip("jupedsim")

from safeflow.continuous import CloseEvent, initialize_continuous
from safeflow.continuous.engine import validate
from safeflow.continuous.policies import motion_signature
from test_exit_policies import config_for, small_scene

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("fault", ("population_conservation", "wall_collision", "body_overlap"))
def test_invariants_remain_active_in_optimized_python(fault):
    code = '''
import numpy as np
from safeflow.continuous import AgentInit, ContinuousScenario, Exit, initialize_continuous
scene = ContinuousScenario("guards", "guards", 10., 6., (), (Exit("r", "right", 1., 5.),),
                           (AgentInit("a", 2., 2.), AgentInit("b", 4., 2.)))
engine = initialize_continuous(scene)
fault = FAULT
if fault == "population_conservation":
    engine.agents.pop("a")
elif fault == "wall_collision":
    engine.agents["a"].position = np.array((-2., 2.))
else:
    engine.agents["a"].position = engine.agents["b"].position.copy()
try:
    engine._assert_invariants()
except RuntimeError as error:
    if str(error) != fault:
        raise
else:
    raise SystemExit("Runtime invariant guard disappeared")
'''.replace("FAULT", repr(fault))
    extra_py = os.environ.get("PYTHONPATH", "")
    py_path = os.pathsep.join([str(ROOT / "src"), *(p for p in [extra_py] if p)])
    completed = subprocess.run([sys.executable, "-O", "-c", code], cwd=ROOT,
                               env={**os.environ, "PYTHONPATH": py_path},
                               capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr or completed.stdout


def test_calibration_rejects_a_changed_navigation_interval():
    scene = small_scene()
    config = config_for(scene, "B-v2")
    with pytest.raises(ValueError, match="运动参数不匹配"):
        initialize_continuous(scene, replace(config, tactical_interval_s=.4))


def test_legacy_calibration_is_readable_but_requires_upgrade_for_execution():
    scene = small_scene()
    config = config_for(scene, "B-v2")
    legacy = motion_signature(config, 1., .2, legacy=True)
    params = replace(config.strategy_params, service_rates=tuple(
        replace(rate, motion_signature=legacy) for rate in config.strategy_params.service_rates))
    config = replace(config, strategy_params=params)
    validate(scene, config, historical=True)
    with pytest.raises(ValueError, match="运动参数不匹配"):
        initialize_continuous(scene, config)


@pytest.mark.parametrize("policy", ("B-v2", "C1", "C2", "C3"))
def test_route_pruning_matches_full_route_evaluations_with_an_exit_event(policy):
    scene = replace(small_scene(), events=(CloseEvent("close", "l", 5.),))
    config = config_for(scene, policy)
    optimized = initialize_continuous(scene, config)
    full = initialize_continuous(scene, config)
    original_walks = full.policy.walks
    with patch.object(full.policy, "walks", side_effect=lambda eligible=None: original_walks()):
        while not optimized.finished or not full.finished:
            optimized.step()
            full.step()
    assert optimized.result().logical_digest == full.result().logical_digest
