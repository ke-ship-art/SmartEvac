"""Resting wall contacts retain clearance while moving tangentially or away."""

from pathlib import Path
import math

import numpy as np
import pytest
pytest.importorskip("jupedsim")
from shapely.geometry import Point

from safeflow.continuous import ContinuousConfig, initialize_continuous, run_continuous_headless
from safeflow.continuous.codec import result_from_dict, scenario_from_dict
from safeflow.continuous.contact import clear_motion
from safeflow.storage.codec import loads

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("side", ("left", "right"))
@pytest.mark.parametrize("dt_s", (.001, .02, .1))
def test_resting_corner_is_escaped_for_supported_step_sizes(side, dt_s):
    scene = scenario_from_dict(loads((ROOT / f"scenarios/continuous/corner-{side}-regression.json").read_text(encoding="utf-8")))
    result = run_continuous_headless(scene, ContinuousConfig(dt_s=dt_s, max_steps=math.ceil(4. / dt_s)))
    assert result.status == "completed"
    assert result.metrics.remaining_count == 0
    assert result.metrics.t100_s < 4.


def test_tangent_contact_does_not_accumulate_wall_penetration():
    scene = scenario_from_dict(loads((ROOT / "scenarios/continuous/corner-left-regression.json").read_text(encoding="utf-8")))
    engine = initialize_continuous(scene)
    start = np.array((scene.agents[0].x_m, scene.agents[0].y_m))
    geometry = engine.geometry
    gap = geometry.boundary.distance(Point(start))
    assert clear_motion(geometry, start, start + (.02, .01), .200001, initial_clearance=gap)
    assert not clear_motion(geometry, start, start + (.02, -1e-7), .200001, initial_clearance=gap)
    for _ in range(1000):
        end = start + (.0001, 0.)
        assert clear_motion(geometry, start, end, .200001, initial_clearance=gap)
        actual_gap = geometry.boundary.distance(Point(end))
        assert actual_gap >= gap
        gap = actual_gap
        start = end


def test_historical_calibrated_v2_policy_result_can_be_imported():
    path = ROOT / "tests/fixtures/continuous-v2-policy-result.json"
    result = result_from_dict(loads(path.read_text(encoding="utf-8")))
    assert result.config.movement_rule_version == "continuous-v2"
    assert result.config.exit_policy == "B-v2"


def test_historical_v2_motion_requires_its_archived_runtime():
    path = ROOT / "tests/fixtures/continuous-v2-policy-result.json"
    result = result_from_dict(loads(path.read_text(encoding="utf-8")))
    with pytest.raises(ValueError, match="continuous-v3"):
        initialize_continuous(result.scenario, result.config)
