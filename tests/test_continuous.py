"""Analytical movement, finite bodies and continuous-v2 yielding regressions."""

import math
import sys
import threading
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest
pytest.importorskip("jupedsim")

from safeflow.continuous import (
    AgentInit, CloseEvent, ContinuousConfig, ContinuousScenario, Exit, Rectangle,
    from_grid_scenario, initialize_continuous, run_continuous_headless,
)
from safeflow.continuous.codec import result_from_dict, scenario_from_dict
from safeflow.application.scenarios import room, verification_scene
from safeflow.core.generation import generate_population
from safeflow.storage.codec import dumps, loads


def corridor(speed=1.3):
    return ContinuousScenario(
        "free", "Free corridor", 40.0, 4.0, (), (Exit("right", "right", 1.0, 3.0),),
        (AgentInit("a", 1.0, 2.0, speed),),
    )


class ContinuousTests(unittest.TestCase):
    def test_free_speed_and_subcell_positions(self):
        for speed in (0.6, 1.0, 1.3, 1.5, 2.0):
            with self.subTest(speed=speed):
                engine = initialize_continuous(corridor(speed))
                for _ in range(round(5.0 / engine.config.dt_s)):
                    engine.step()
                position = engine.snapshot().active_positions[0]
                self.assertAlmostEqual(position.x_m, 1.0 + 5 * speed, places=9)
                self.assertAlmostEqual(position.vx_m_s, speed, places=9)
                self.assertAlmostEqual(position.y_m, 2.0)

    def test_free_velocity_respects_desired_speed(self):
        engine = initialize_continuous(corridor())
        engine.step()
        position = engine.snapshot().active_positions[0]
        self.assertGreater(position.vx_m_s, 0)
        self.assertAlmostEqual(position.vx_m_s, 1.3, places=9)

    def test_diagonal_motion(self):
        scene = replace(corridor(), agents=(AgentInit("a", 2.0, 1.0),))
        engine = initialize_continuous(scene)
        for _ in range(20):
            engine.step()
        position = engine.snapshot().active_positions[0]
        self.assertGreater(position.x_m, 2.0)
        self.assertGreater(position.y_m, 1.0)

    def test_conversion_preserves_units_and_times(self):
        from safeflow.storage.models import ExitCloseEvent
        original = replace(verification_scene(), events=(ExitCloseEvent("close", "e1", 12),))
        scene = from_grid_scenario(original, source_dt_s=0.25)
        self.assertEqual(scene.width_m, 1.5)
        self.assertEqual(scene.height_m, 2.5)
        self.assertEqual(scene.agents[0].x_m, 0.75)
        self.assertEqual(scene.agents[0].y_m, 1.75)
        self.assertEqual(scene.events[0].requested_time_s, 3.0)
        self.assertAlmostEqual(scene.exits[0].end_m - scene.exits[0].start_m, 0.5)

    def test_radius_must_fit_door(self):
        scene = from_grid_scenario(verification_scene(), radius_m=0.3)
        with self.assertRaises(ValueError):
            initialize_continuous(scene)

    def test_initial_body_wall_overlap(self):
        scene = corridor()
        bad = replace(scene.agents[0], x_m=0.1)
        with self.assertRaises(ValueError):
            initialize_continuous(replace(scene, agents=(bad,)))

    def test_initial_body_overlap(self):
        scene = corridor()
        other = replace(scene.agents[0], agent_id="b", x_m=1.1)
        with self.assertRaises(ValueError):
            initialize_continuous(replace(scene, agents=scene.agents + (other,)))

    def test_too_large_step_rejected(self):
        with self.assertRaises(ValueError):
            initialize_continuous(corridor(), ContinuousConfig(dt_s=0.25))

    def test_backend_version_guard(self):
        with self.assertRaises(ValueError):
            initialize_continuous(corridor(), ContinuousConfig(backend="unknown"))

    def test_wall_detour_and_clearance(self):
        scene = replace(corridor(1.0), walls=(Rectangle(3.0, 0.0, 4.0, 3.0),))
        result = run_continuous_headless(scene, ContinuousConfig(max_steps=4000))
        self.assertEqual(result.status, "completed")
        self.assertGreater(dict(result.metrics.distance_walked_m)["a"], 39.2)

    def test_pair_bodies_remain_disjoint(self):
        scene = replace(corridor(1.0), agents=(
            AgentInit("a", 1.0, 1.8), AgentInit("b", 1.5, 2.2),
        ))
        engine = initialize_continuous(scene, ContinuousConfig(max_steps=200))
        while not engine.finished:
            engine.step()
            positions = engine.snapshot().active_positions
            for i, a in enumerate(positions):
                for b in positions[i + 1:]:
                    self.assertGreaterEqual(math.hypot(a.x_m - b.x_m, a.y_m - b.y_m), a.radius_m + b.radius_m - 1e-7)

    def test_crossing_swept_conflict(self):
        scene = replace(corridor(), agents=(AgentInit("a", 5.0, 1.75), AgentInit("b", 5.0, 2.25)))
        engine = initialize_continuous(scene)
        # Directly test crossing proposals, including an end-point-disjoint case.
        import numpy as np
        agents = list(engine.agents.values())
        from safeflow.continuous.contact import constrain_motion
        proposed = {"a": agents[0].position + (0.0, 0.4), "b": agents[1].position + (0.0, -0.4)}
        accepted, corrections = constrain_motion(engine.geometry, agents, proposed)
        self.assertGreater(corrections, 0)
        for fraction in np.linspace(0, 1, 101):
            first = agents[0].position + (accepted[0] - agents[0].position) * fraction
            second = agents[1].position + (accepted[1] - agents[1].position) * fraction
            self.assertGreaterEqual(float(np.linalg.norm(first - second)), 0.4 - 1e-7)

    def test_repeat_and_storage_order(self):
        scene = from_grid_scenario(generate_population(room(), 20, 0))
        a = run_continuous_headless(scene)
        b = run_continuous_headless(replace(scene, agents=tuple(reversed(scene.agents)), exits=tuple(reversed(scene.exits))))
        self.assertEqual(a.status, "completed")
        self.assertEqual(a.logical_digest, b.logical_digest)

    def test_snapshot_does_not_advance_or_alias(self):
        engine = initialize_continuous(corridor())
        before = engine.snapshot()
        with self.assertRaises(FrozenInstanceError):
            before.step_index = 2
        engine.step()
        self.assertEqual(before.step_index, 0)
        self.assertEqual(before.active_positions[0].x_m, 1.0)

    def test_snapshot_frequency_preserves_results(self):
        scene = from_grid_scenario(verification_scene())
        engine = initialize_continuous(scene)
        while not engine.finished:
            engine.snapshot()
            engine.step()
        self.assertEqual(engine.result().logical_digest, run_continuous_headless(scene).logical_digest)

    def test_timeout_and_cancel(self):
        result = run_continuous_headless(corridor(), ContinuousConfig(max_steps=1))
        self.assertEqual(result.status, "timeout")
        self.assertIsNone(result.metrics.t95_s)
        token = threading.Event()
        token.set()
        result = run_continuous_headless(corridor(), cancel_token=token)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.metrics.remaining_count, 1)

    def test_result_roundtrip_and_integrity(self):
        result = run_continuous_headless(from_grid_scenario(verification_scene()))
        self.assertEqual(result, result_from_dict(loads(dumps(result))))
        changed = loads(dumps(result))
        changed["metrics"]["t100_s"] = 999
        with self.assertRaises(ValueError):
            result_from_dict(changed)

    def test_closing_all_exits_preserves_people(self):
        scene = replace(corridor(), events=(CloseEvent("close", "right", 0.0),))
        result = run_continuous_headless(scene)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.metrics.remaining_count, 1)
        self.assertEqual(result.event_log[0].actual_time_s, 0)

    def test_reaction_delay(self):
        scene = replace(corridor(), agents=(AgentInit("a", 1.0, 2.0, reaction_time_s=1.0),))
        engine = initialize_continuous(scene)
        for _ in range(round(1.0 / engine.config.dt_s)):
            engine.step()
        self.assertEqual(engine.snapshot().active_positions[0].x_m, 1.0)
        engine.step()
        self.assertGreater(engine.snapshot().active_positions[0].x_m, 1.0)

    def test_explicit_policy_guard(self):
        with self.assertRaises(ValueError):
            initialize_continuous(corridor(), ContinuousConfig(exit_policy="B"))

    def test_route_recovers_near_navigation_margin(self):
        scene = from_grid_scenario(generate_population(room(), 1, 0))
        person = replace(scene.agents[0], x_m=0.7203, y_m=11.2243)
        result = run_continuous_headless(replace(scene, agents=(person,)))
        self.assertEqual(result.status, "completed")

    def test_close_occupied_portal_defers_until_empty(self):
        scene = replace(corridor(), agents=(
            AgentInit("front", 39.85, 2.0),
            AgentInit("back", 37.0, 2.0, reaction_time_s=10.0),
        ), events=(CloseEvent("close", "right", 0.0),))
        result = run_continuous_headless(scene)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.metrics.evacuated_count, 1)
        self.assertGreater(result.event_log[0].actual_time_s, 0)

    def test_occupied_portal_event_can_fail(self):
        scene = replace(corridor(), agents=(AgentInit("waiting", 39.85, 2.0, reaction_time_s=100.0),),
                        events=(CloseEvent("close", "right", 0.0),))
        result = run_continuous_headless(scene)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.termination_reason, "invalid_event")
        self.assertEqual(result.metrics.remaining_count, 1)

    def test_native_json_requires_version(self):
        from safeflow.continuous.codec import scenario_from_dict
        from safeflow.storage.models import to_dict
        value = to_dict(corridor())
        value.pop("schema_version")
        with self.assertRaises(ValueError):
            scenario_from_dict(value)

    def test_single_cell_exit_conversion_on_every_side(self):
        scene = verification_scene()
        for side in ("top", "right", "bottom", "left"):
            with self.subTest(side=side):
                converted = from_grid_scenario(scene)
                self.assertEqual(converted.exits[0].side, side)
                self.assertEqual(run_continuous_headless(converted).status, "completed")
            scene = replace(
                scene, width=scene.height, height=scene.width,
                grid=tuple(zip(*reversed(scene.grid))),
                exits=tuple(replace(e, cells=tuple((scene.height - 1 - y, x) for x, y in e.cells)) for e in scene.exits),
                agents=tuple(replace(a, x=scene.height - 1 - a.y, y=a.x) for a in scene.agents),
            )

    def test_speed_cap_after_contact_projection(self):
        import numpy as np
        from safeflow.continuous.contact import constrain_motion
        scene = replace(corridor(), agents=(AgentInit("a", 5.0, 2.0), AgentInit("b", 5.5, 2.0)))
        engine = initialize_continuous(scene)
        agents = list(engine.agents.values())
        proposed = {"a": np.array((5.3, 2.0)), "b": np.array((5.5, 2.0))}
        accepted, _ = constrain_motion(engine.geometry, agents, proposed, np.array((0.02, 0.0)))
        self.assertLessEqual(np.linalg.norm(accepted[0] - agents[0].position), 0.02 + 1e-12)
        np.testing.assert_array_equal(accepted[1], agents[1].position)

    def test_wall_contact_keeps_tangential_motion(self):
        import numpy as np
        from safeflow.continuous.contact import clear_motion, constrain_motion
        scene = replace(corridor(), walls=(Rectangle(3.0, 0.0, 4.0, 3.0),))
        engine = initialize_continuous(scene)
        agent = engine.agents["a"]
        agent.position = np.array((4.0, 3.0)) + 0.20001 / math.sqrt(2)
        accepted, _ = constrain_motion(engine.geometry, [agent], {"a": agent.position + (-0.02, 0.0)})
        self.assertGreater(float(np.linalg.norm(accepted[0] - agent.position)), 0.001)
        self.assertTrue(clear_motion(engine.geometry, agent.position, accepted[0], 0.2))

    def test_body_contact_preserves_common_tangential_motion(self):
        import numpy as np
        from safeflow.continuous.contact import constrain_motion
        scene = replace(corridor(), agents=(AgentInit("a", 5.0, 2.0), AgentInit("b", 5.40001, 2.0)))
        engine = initialize_continuous(scene)
        agents = list(engine.agents.values())
        proposed = {"a": agents[0].position + (0.02, 0.02), "b": agents[1].position + (-0.02, 0.02)}
        accepted, _ = constrain_motion(engine.geometry, agents, proposed, np.array((0.03, 0.03)))
        self.assertGreaterEqual(np.linalg.norm(accepted[0] - accepted[1]), 0.4)
        self.assertGreater(accepted[0][1] - agents[0].position[1], 0.019)
        self.assertGreater(accepted[1][1] - agents[1].position[1], 0.019)

    def test_zero_speed_is_preserved_from_legacy_input(self):
        scene = verification_scene()
        scene = replace(scene, agents=(replace(scene.agents[0], speed_m_s=0.0),))
        result = run_continuous_headless(from_grid_scenario(scene), ContinuousConfig(stall_window_s=0.1))
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.metrics.remaining_count, 1)

    def test_density_excludes_centres_outside_building(self):
        import numpy as np
        engine = initialize_continuous(corridor())
        engine.agents["a"].position = np.array((40.1, 2.0))
        engine._sample_density()
        self.assertEqual(float(engine.density_values.max()), 0.0)

    def test_narrow_turn_uses_forward_path(self):
        from safeflow.application.scenarios import make_condition
        scene = from_grid_scenario(make_condition({
            "condition_id": "turn", "layout": "bottleneck", "population": 1,
            "bottleneck_width": 1,
        }, 0))
        scene = replace(scene, agents=(replace(scene.agents[0], x_m=9.79882169, y_m=5.83829856),))
        engine = initialize_continuous(scene)
        self.assertGreater(engine.agents["p0000"].waypoint[0], 9.9)
        self.assertEqual(run_continuous_headless(scene, ContinuousConfig(max_steps=3000)).status, "completed")

    def test_door_with_small_positive_body_clearance(self):
        scene = replace(corridor(1.0), width_m=6.0, exits=(Exit("right", "right", 1.0, 1.45),),
                        agents=(AgentInit("a", 1.0, 1.225),))
        self.assertEqual(run_continuous_headless(scene, ContinuousConfig(max_steps=1000)).status, "completed")

    def test_body_clear_of_portal_corner_does_not_delay_closure(self):
        scene = replace(corridor(), width_m=6.0,
                        agents=(AgentInit("corner", 5.79, 0.83, reaction_time_s=100.0),),
                        events=(CloseEvent("close", "right", 0.0),))
        result = run_continuous_headless(scene)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.event_log[0].actual_time_s, 0.0)

    def test_largest_supported_body_can_fully_leave(self):
        scene = ContinuousScenario("large", "large body", 10.0, 8.0, (),
                                   (Exit("right", "right", 1.0, 7.0),),
                                   (AgentInit("a", 2.0, 4.0, radius_m=1.0),))
        result = run_continuous_headless(scene, ContinuousConfig(max_steps=1000))
        self.assertEqual(result.status, "completed")
        self.assertAlmostEqual(result.metrics.t100_s, 9.0)

    def test_exit_flow_uses_the_crossed_portal(self):
        import numpy as np
        from unittest.mock import patch
        scene = ContinuousScenario("actual-exit", "actual exit", 8.0, 6.0, (),
                                   (Exit("e1", "top", 1.0, 2.0), Exit("e2", "top", 3.0, 4.0)),
                                   (AgentInit("a", 3.5, 0.01),))
        engine = initialize_continuous(scene)
        engine.agents["a"].target = "e1"
        with patch.object(engine.backend, "step", return_value={"a": np.array((3.5, -0.21))}):
            engine.step()
        result = engine.result()
        self.assertEqual(result.exit_events[0].exit_id, "e2")
        self.assertEqual(dict(result.final_snapshot.exit_counts), {"e1": 0, "e2": 1})

    def test_three_person_deadlock_recovers_with_rotation_and_step_variations(self):
        path = Path(__file__).resolve().parents[1] / "scenarios/continuous/narrow-three-regression.json"
        scene = scenario_from_dict(loads(path.read_text(encoding="utf-8")))
        for rotation in range(4):
            for dt in (0.01, 0.02, 0.04):
                with self.subTest(rotation=rotation, dt=dt):
                    result = run_continuous_headless(scene, ContinuousConfig(dt_s=dt, max_steps=round(120 / dt)))
                    self.assertEqual(result.status, "completed")
                    self.assertEqual(result.metrics.remaining_count, 0)
                    self.assertGreater(result.metrics.navigation_yields, 0)
            h = scene.height_m
            scene = replace(
                scene, width_m=scene.height_m, height_m=scene.width_m,
                walls=tuple(Rectangle(h - w.bottom_m, w.left_m, h - w.top_m, w.right_m) for w in scene.walls),
                agents=tuple(replace(a, x_m=h - a.y_m, y_m=a.x_m) for a in scene.agents),
                exits=tuple(replace(
                    e, side={"top": "right", "right": "bottom", "bottom": "left", "left": "top"}[e.side],
                    start_m=h - e.end_m if e.side in ("left", "right") else e.start_m,
                    end_m=h - e.start_m if e.side in ("left", "right") else e.end_m,
                ) for e in scene.exits),
            )

    def test_yielding_is_repeatable_under_agent_permutation(self):
        from safeflow.continuous.codec import scenario_from_dict
        scene = scenario_from_dict(loads((Path(__file__).resolve().parents[1] /
                                         "scenarios/continuous/narrow-three-regression.json").read_text(encoding="utf-8")))
        first = run_continuous_headless(scene)
        second = run_continuous_headless(replace(scene, agents=tuple(reversed(scene.agents))))
        self.assertEqual(first.logical_digest, second.logical_digest)

    def test_free_slow_agent_does_not_yield(self):
        result = run_continuous_headless(corridor(0.001), ContinuousConfig(max_steps=1000))
        self.assertEqual(result.metrics.navigation_yields, 0)
        self.assertAlmostEqual(result.final_snapshot.active_positions[0].x_m, 1.02, places=8)

    def test_dense_contact_does_not_start_retreat(self):
        from safeflow.continuous.navigation import yield_point
        scene = replace(corridor(), agents=(AgentInit("a", 5.0, 2.0), AgentInit("b", 5.40001, 2.0)))
        engine = initialize_continuous(scene)
        self.assertIsNone(yield_point(engine.geometry, engine.agents["a"], list(engine.agents.values()),
                                     engine.agents["a"].waypoint))

    def test_closure_resets_temporary_navigation_goal(self):
        import numpy as np
        scene = ContinuousScenario("close-yield", "close yield", 10.0, 6.0, (),
                                   (Exit("e1", "top", 1.0, 3.0), Exit("e2", "right", 2.0, 4.0)),
                                   (AgentInit("a", 2.0, 3.0),), (CloseEvent("close", "e1", 0.0),))
        engine = initialize_continuous(scene)
        engine.agents["a"].yield_waypoint = np.array((2.0, -0.5))
        engine.agents["a"].yield_until_s = 10.0
        engine.step()
        self.assertIsNone(engine.agents["a"].yield_waypoint)
        self.assertEqual(engine.agents["a"].target, "e2")

    def test_v1_result_is_readable_and_v1_runtime_is_explicitly_rejected(self):
        value = loads((Path(__file__).parent / "fixtures/continuous-v1-result.json").read_text(encoding="utf-8"))
        result = result_from_dict(value)
        self.assertEqual(result.logical_digest, value["logical_digest"])
        self.assertEqual(result.metrics.navigation_yields, 0)
        with self.assertRaises(ValueError):
            initialize_continuous(result.scenario, result.config)


if __name__ == "__main__":
    unittest.main()
