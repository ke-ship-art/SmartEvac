import json
import sys
import threading
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from safeflow import initialize, run_headless
from safeflow.application.calibration import calibrate_service_rate, config_for_strategy
from safeflow.application.scenarios import auditorium, bottleneck, room, verification_scene
from safeflow.core.generation import generate_population
from safeflow.core.pathfinding import build_distance_fields
from safeflow.storage.codec import config_from_dict, dumps, loads, result_from_dict, scenario_from_dict
from safeflow.storage.models import AgentInit, Exit, ExitCloseEvent, MetricsConfig, Scenario, SimulationConfig, StallConfig, ValidationError, to_dict
from safeflow.storage.validation import validate_scenario


class CoreTests(unittest.TestCase):
    def test_single_person_hand_calculation(self):
        result = run_headless(verification_scene())
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.step_index, 4)
        self.assertEqual(result.metrics.t95_s, 1.0)
        self.assertEqual(result.metrics.t100_s, 1.0)
        self.assertEqual(result.metrics.mean_blocked_wait_s, 0)

    def test_exit_entry_is_not_departure(self):
        engine = initialize(verification_scene())
        for _ in range(3):
            engine.step()
        self.assertEqual(engine.snapshot().evacuated_count, 0)
        self.assertEqual(engine.snapshot().active_positions[0].y, 0)
        engine.step()
        self.assertEqual(engine.snapshot().evacuated_count, 1)
        engine.step()
        self.assertEqual(len(engine.result().exit_events), 1)

    def test_reaction_and_speed(self):
        scene = verification_scene()
        person = replace(scene.agents[0], speed_m_s=1.0, reaction_steps=3)
        result = run_headless(replace(scene, agents=(person,)))
        self.assertEqual(result.step_index, 11)
        self.assertEqual(result.metrics.mean_blocked_wait_s, 0)

    def test_following_is_blocked_at_step_start(self):
        scene = verification_scene()
        scene = replace(scene, agents=(AgentInit("front", 1, 1, 2.0), AgentInit("back", 1, 2, 2.0)))
        engine = initialize(scene)
        engine.step()
        positions = {p.agent_id: p.y for p in engine.snapshot().active_positions}
        self.assertEqual(positions, {"back": 2, "front": 0})
        engine.step()
        self.assertEqual(engine.snapshot().active_positions[0].y, 1)

    def test_no_credit_hoarding(self):
        scene = verification_scene()
        scene = replace(scene, agents=(AgentInit("front", 1, 1, 1.0, 20), AgentInit("back", 1, 2, 1.0)))
        engine = initialize(scene)
        moved_steps = []
        while not engine.finished:
            step = engine.step()
            if "back" in step.moved_agent_ids:
                moved_steps.append(step.step_index)
        self.assertTrue(all(b - a >= 2 for a, b in zip(moved_steps, moved_steps[1:])))

    def test_target_cell_competition(self):
        scene = room(7, 5, exit_count=1, exit_width=1)
        scene = replace(scene, agents=(AgentInit("a", 2, 1, 2.0), AgentInit("b", 4, 1, 2.0)))
        engine = initialize(scene)
        step = engine.step()
        self.assertEqual(len(step.moved_agent_ids), 1)
        self.assertEqual(len(set((p.x, p.y) for p in engine.snapshot().active_positions)), 2)

    def test_swap_is_forbidden(self):
        scene = room(7, 5, exit_count=1, exit_width=1)
        scene = replace(scene, agents=(AgentInit("a", 2, 2, 2.0), AgentInit("b", 3, 2, 2.0)))
        engine = initialize(scene)
        # Force opposing targets in a controlled internal regression test.
        import numpy as np
        fa = np.full((5, 7), -1, dtype=int)
        fb = fa.copy()
        fa[2, 2], fa[2, 3] = 1, 0
        fb[2, 2], fb[2, 3] = 0, 1
        engine._fields = {"a": fa, "b": fb}
        engine._agents["a"].target = "a"
        engine._agents["b"].target = "b"
        self.assertEqual(engine.step().moved_agent_ids, ())

    def test_unknown_version(self):
        self.assertFalse(validate_scenario(replace(verification_scene(), schema_version="99")).valid)

    def test_strict_json(self):
        for text in ('{"x":NaN}', '{"x":Infinity}', '{"x":1,"x":2}', '{broken'):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                loads(text)
        value = to_dict(verification_scene())
        value["width"] = True
        with self.assertRaises(ValidationError):
            scenario_from_dict(value)

    def test_unknown_field_rejected(self):
        value = to_dict(verification_scene())
        value["typo"] = 1
        with self.assertRaises(ValidationError):
            scenario_from_dict(value)

    def test_missing_wire_version_and_config_fields_rejected(self):
        value = to_dict(verification_scene())
        del value["schema_version"]
        with self.assertRaises(ValidationError):
            scenario_from_dict(value)
        with self.assertRaises(ValidationError):
            config_from_dict({})

    def test_scene_roundtrip(self):
        scene = verification_scene()
        self.assertEqual(scene, scenario_from_dict(loads(dumps(scene))))

    def test_result_roundtrip(self):
        result = run_headless(verification_scene())
        self.assertEqual(result, result_from_dict(loads(dumps(result))))

    def test_config_roundtrip(self):
        config = SimulationConfig()
        self.assertEqual(config, config_from_dict(loads(dumps(config))))

    def test_grid_shape(self):
        self.assertFalse(validate_scenario(replace(verification_scene(), width=6)).valid)

    def test_duplicate_agents(self):
        scene = verification_scene()
        self.assertFalse(validate_scenario(replace(scene, agents=scene.agents * 2)).valid)

    def test_exit_constraints(self):
        scene = verification_scene()
        for cells in (((0, 0),), ((1, 0), (1, 4)), ((1, 0), (1, 0))):
            with self.subTest(cells=cells):
                self.assertFalse(validate_scenario(replace(scene, exits=(Exit("e1", cells),))).valid)

    def test_draft_without_people_or_exits(self):
        scene = room()
        grid = tuple(tuple(1 if c == 2 else c for c in row) for row in scene.grid)
        draft = replace(scene, grid=grid, exits=())
        self.assertTrue(validate_scenario(draft).valid)
        self.assertFalse(validate_scenario(draft, for_run=True).valid)

    def test_speed_limit(self):
        scene = verification_scene()
        for speed in (-1.0, 2.1, 0.0):
            with self.subTest(speed=speed), self.assertRaises(ValidationError):
                initialize(replace(scene, agents=(replace(scene.agents[0], speed_m_s=speed),)))

    def test_unreachable_test_hook(self):
        scene = verification_scene()
        grid = [list(row) for row in scene.grid]
        grid[2][1] = 1
        scene = replace(scene, grid=tuple(map(tuple, grid)))
        with self.assertRaises(ValidationError):
            initialize(scene)
        result = run_headless(scene, allow_unreachable=True)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.metrics.remaining_count, 1)

    def test_timeout_null_metrics(self):
        result = run_headless(verification_scene(), SimulationConfig(max_steps=1))
        self.assertEqual(result.status, "timeout")
        self.assertIsNone(result.metrics.t95_s)
        self.assertIsNone(result.metrics.t100_s)

    def test_partial_t95(self):
        scene = generate_population(room(), 20, 3)
        agents = tuple(replace(a, reaction_steps=10000 if i == 19 else 0) for i, a in enumerate(scene.agents))
        result = run_headless(replace(scene, agents=agents), SimulationConfig(max_steps=1000))
        self.assertEqual(result.metrics.evacuated_count, 19)
        self.assertIsNotNone(result.metrics.t95_s)
        self.assertIsNone(result.metrics.t100_s)

    def test_repeat_and_permutation(self):
        scene = generate_population(room(), 100, 42)
        a = run_headless(scene)
        b = run_headless(replace(scene, agents=tuple(reversed(scene.agents)), exits=tuple(reversed(scene.exits))))
        self.assertEqual(a.logical_digest, b.logical_digest)
        self.assertEqual(a.input_hash, b.input_hash)
        self.assertEqual(a.metrics.evacuated_count + a.metrics.remaining_count, 100)

    def test_snapshot_and_input_are_immutable(self):
        engine = initialize(verification_scene())
        snapshot = engine.snapshot()
        with self.assertRaises(FrozenInstanceError):
            snapshot.step_index = 9
        engine.step()
        self.assertEqual(snapshot.step_index, 0)
        self.assertEqual(snapshot.active_positions[0].y, 3)

    def test_snapshot_frequency_does_not_change_result(self):
        scene = generate_population(room(), 30, 7)
        engine = initialize(scene)
        while not engine.finished:
            engine.snapshot()
            engine.snapshot()
            engine.step()
        self.assertEqual(engine.result().logical_digest, run_headless(scene).logical_digest)

    def test_cancel_preserves_partial(self):
        token = threading.Event()
        token.set()
        result = run_headless(verification_scene(), cancel_token=token)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.metrics.remaining_count, 1)
        self.assertEqual(result.step_index, 0)

    def test_result_requires_terminal_status(self):
        with self.assertRaises(RuntimeError):
            initialize(verification_scene()).result()

    def test_close_all_exits(self):
        scene = replace(verification_scene(), events=(ExitCloseEvent("close", "e1", 0),))
        result = run_headless(scene)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.event_log[0].actual_step, 0)

    def test_close_occupied_exit_is_deferred(self):
        scene = replace(verification_scene(), events=(ExitCloseEvent("close", "e1", 1),))
        # A second delayed person keeps the run alive after the first departure.
        scene = replace(scene, agents=(AgentInit("p1", 1, 1, 2.0), AgentInit("p2", 1, 3, 2.0, 100)))
        result = run_headless(scene)
        self.assertEqual(result.event_log[0].actual_step, 2)
        self.assertEqual(result.metrics.evacuated_count, 1)
        self.assertEqual(result.status, "trapped")

    def test_event_failure_preserves_occupant(self):
        scene = replace(verification_scene(), agents=(replace(verification_scene().agents[0], speed_m_s=0.05),), events=(ExitCloseEvent("close", "e1", 120),))
        result = run_headless(scene, SimulationConfig(max_steps=300))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.termination_reason, "invalid_event")
        self.assertEqual(result.metrics.remaining_count, 1)

    def test_slow_agent_not_false_stalled(self):
        scene = replace(verification_scene(), agents=(replace(verification_scene().agents[0], speed_m_s=0.01),))
        result = run_headless(scene, SimulationConfig(max_steps=1000))
        self.assertEqual(result.status, "completed")

    def test_long_reaction_not_false_stalled(self):
        scene = replace(verification_scene(), agents=(replace(verification_scene().agents[0], reaction_steps=300),))
        self.assertEqual(run_headless(scene).status, "completed")

    def test_controlled_zero_speed_timeout(self):
        scene = replace(verification_scene(), agents=(replace(verification_scene().agents[0], speed_m_s=0),))
        result = run_headless(scene, SimulationConfig(max_steps=150, allow_zero_speed=True))
        self.assertEqual(result.status, "timeout")

    def test_density_and_partial_flow_window(self):
        scene = replace(verification_scene(), agents=(AgentInit("p", 1, 1, 2.0),))
        result = run_headless(scene)
        self.assertEqual(result.flows[0].end_s, 0.5)
        self.assertEqual(dict(result.flows[0].exit_flows_per_s)["e1"], 2.0)
        self.assertIsNone(result.heatmap[0][0])
        self.assertLessEqual(result.metrics.max_local_density_per_m2, 4.0)

    def test_flow_boundary_is_counted_once(self):
        result = run_headless(verification_scene())
        self.assertEqual(len(result.flows), 1)
        self.assertEqual(dict(result.flows[0].exit_flows_per_s)["e1"], 1)

    def test_population_nested_and_capacity(self):
        scene = room()
        a = generate_population(scene, 100, 9)
        b = generate_population(scene, 200, 9)
        self.assertEqual(a.agents, b.agents[:100])
        with self.assertRaises(ValidationError):
            generate_population(verification_scene(), 4, 0)

    def test_other_exits_cannot_be_passages(self):
        scene = room()
        fields = build_distance_fields(scene)
        x, y = scene.exits[1].cells[0]
        self.assertEqual(fields["e1"][y, x], -1)
        self.assertEqual(fields["e2"][y, x], 0)

    def test_multicell_exit_no_duplicates(self):
        result = run_headless(generate_population(room(), 100, 2))
        self.assertEqual(result.status, "completed")
        self.assertEqual(len({e.agent_id for e in result.exit_events}), 100)

    def test_multicell_exit_queue_spreads_across_exit_cells(self):
        scene = room(8, 14, exit_count=1, exit_width=2)
        scene = replace(scene, agents=tuple(AgentInit(f"p{i:02d}", 4, i, 2.0) for i in range(1, 13)))
        engine = initialize(scene, SimulationConfig(dt_s=0.25, max_steps=100))
        used_cells = {}
        while not engine.finished:
            positions = {p.agent_id: (p.x, p.y) for p in engine.snapshot().active_positions}
            step = engine.step()
            for agent_id in step.evacuated_agent_ids:
                cell = positions[agent_id]
                used_cells[cell] = used_cells.get(cell, 0) + 1
        result = engine.result()
        self.assertEqual(result.status, "completed")
        self.assertGreaterEqual(used_cells.get((3, 0), 0), 4)
        self.assertGreaterEqual(used_cells.get((4, 0), 0), 4)
        self.assertLessEqual(result.metrics.t100_s, 4.0)

    def test_sidestep_does_not_oscillate_forever_in_two_wide_opposed_corridor(self):
        grid = ((1, 1, 1, 1, 1), (2, 0, 0, 0, 2), (1, 0, 0, 0, 1), (1, 1, 1, 1, 1))
        scene = Scenario(
            "opposed-2wide", "2-wide opposing corridor", 5, 4, grid,
            (Exit("left", ((0, 1),)), Exit("right", ((4, 1),))),
            (AgentInit("a", 1, 1, 2.0), AgentInit("b", 2, 1, 2.0)),
        )
        engine = initialize(scene, SimulationConfig(stall_config=StallConfig(0.5, 0.25)))
        engine._agents["a"].target = "right"
        engine._agents["b"].target = "left"
        while not engine.finished:
            engine.step()
        result = engine.result()
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.metrics.remaining_count, 2)

    def test_calibration_and_congestion_repeat(self):
        calibration = calibrate_service_rate(2)
        self.assertGreater(calibration.rate.rate_per_s, 0)
        self.assertEqual(calibration.rate.rate_per_s, calibration.departure_count / 20)
        scene = generate_population(auditorium(), 30, 3)
        config = config_for_strategy(scene, "B", 3, {2: calibration})
        self.assertEqual(run_headless(scene, config).logical_digest, run_headless(scene, config).logical_digest)

    def test_congestion_requires_matching_calibration(self):
        with self.assertRaises(ValidationError):
            initialize(verification_scene(), SimulationConfig(strategy="B"))

    def test_u_shaped_obstacle_hand_distances(self):
        scene = room(7, 7, exit_count=1, exit_width=1)
        grid = [list(row) for row in scene.grid]
        for x, y in ((2, 2), (2, 3), (2, 4), (3, 4), (4, 4), (4, 3), (4, 2)):
            grid[y][x] = 1
        scene = replace(scene, grid=tuple(map(tuple, grid)))
        field = build_distance_fields(scene)["e1"]
        self.assertEqual(field[3, 3], 3)
        self.assertEqual(field[5, 3], 9)

    def test_partial_unreachable_people_are_preserved(self):
        scene = room(7, 5, exit_count=1, exit_width=1)
        grid = [list(row) for row in scene.grid]
        grid[0][3], grid[0][1] = 1, 2
        for y in range(1, 4):
            grid[y][3] = 1
        scene = replace(
            scene, grid=tuple(map(tuple, grid)), exits=(Exit("e1", ((1, 0),)),),
            agents=(AgentInit("left", 1, 2, 2.0), AgentInit("right", 5, 2, 2.0)),
        )
        result = run_headless(scene, allow_unreachable=True)
        self.assertEqual(result.status, "trapped")
        self.assertEqual(result.metrics.evacuated_count, 1)
        self.assertEqual(result.final_snapshot.active_positions[0].agent_id, "right")

    def _opposed_corridor(self, events=()):
        grid = ((1, 1, 1, 1, 1), (1, 1, 1, 1, 1), (2, 0, 0, 0, 2), (1, 1, 1, 1, 1))
        scene = Scenario(
            "opposed", "Opposing targets", 5, 4, grid,
            (Exit("left", ((0, 2),)), Exit("right", ((4, 2),))),
            (AgentInit("a", 1, 2, 2.0), AgentInit("b", 2, 2, 2.0)), events=events,
        )
        engine = initialize(scene, SimulationConfig(stall_config=StallConfig(0.5, 0.25)))
        # Exercise reachable opposing assignments using genuine BFS fields.
        engine._agents["a"].target = "right"
        engine._agents["b"].target = "left"
        return engine

    def test_stalled_after_grace(self):
        engine = self._opposed_corridor()
        while not engine.finished:
            engine.step()
        self.assertEqual(engine.result().status, "stalled")
        self.assertEqual(engine.step_index, 3)
        self.assertEqual(engine.result().metrics.remaining_count, 2)

    def test_pending_event_defers_stall(self):
        engine = self._opposed_corridor((ExitCloseEvent("close", "right", 8),))
        while not engine.finished:
            engine.step()
        self.assertEqual(engine.result().status, "completed")
        self.assertEqual(engine.result().event_log[0].actual_step, 8)

    def test_density_hand_area(self):
        scene = replace(verification_scene(), agents=(AgentInit("p", 1, 1, 2.0),))
        engine = initialize(scene)
        self.assertAlmostEqual(engine.snapshot().density[1][1], 4 / 3)
        self.assertIsNone(engine.snapshot().density[1][0])

    def test_float_overflow_rejected(self):
        value = to_dict(verification_scene())
        value["cell_size_m"] = 10 ** 1000
        with self.assertRaises(ValidationError):
            scenario_from_dict(value)
        with self.assertRaises(ValidationError):
            initialize(replace(verification_scene(), cell_size_m=1e200))

    def test_nonintegral_flow_windows_conserve_counts(self):
        scene = replace(verification_scene(), agents=(AgentInit("p", 1, 3, 1.0),))
        result = run_headless(scene, SimulationConfig(dt_s=0.3))
        count = sum((flow.end_s - flow.start_s) * dict(flow.exit_flows_per_s)["e1"] for flow in result.flows)
        self.assertAlmostEqual(count, 1)

    def test_congestion_cooldown_and_permutation(self):
        from safeflow.application.scenarios import make_condition
        scene = make_condition({"condition_id": "biased", "layout": "auditorium", "population": 100, "distribution": "left"}, 5)
        calibration = calibrate_service_rate(2)
        config = config_for_strategy(scene, "B", 5, {2: calibration})
        a = run_headless(scene, config)
        b = run_headless(replace(scene, agents=tuple(reversed(scene.agents))), config)
        self.assertEqual(a.logical_digest, b.logical_digest)
        self.assertTrue(a.target_changes)
        last = {}
        for change in a.target_changes:
            self.assertEqual(change.step_index % 4, 0)
            self.assertGreater(change.step_index - last.get(change.agent_id, 0), 8)
            last[change.agent_id] = change.step_index

    def test_beta_zero_equals_static(self):
        scene = generate_population(auditorium(), 30, 5)
        calibration = calibrate_service_rate(2)
        config = config_for_strategy(scene, "B", 5, {2: calibration})
        config = replace(config, strategy_params=replace(config.strategy_params, beta=0))
        a = run_headless(scene, SimulationConfig(motion_seed=5))
        b = run_headless(scene, config)
        self.assertEqual(a.logical_digest, b.logical_digest)

    def test_failed_multi_event_step_leaves_exits_and_metrics_unmutated(self):
        from safeflow.storage.files import export_bundle, save_result, load_result
        grid = tuple(
            (1, 2, 1, 2, 1) if y == 0 else ((1, 1, 1, 1, 1) if y == 4 else (1, 0, 0, 0, 1))
            for y in range(5)
        )
        scene = Scenario(
            "multi-ev", "multi-ev", 5, 5, grid,
            (Exit("e1", ((1, 0),)), Exit("e2", ((3, 0),))),
            (AgentInit("a1", 1, 1, 1.0), AgentInit("a2", 3, 1, 1.0)),
            events=(ExitCloseEvent("ev1", "e1", 0), ExitCloseEvent("ev2", "e2", 0)),
        )
        engine = initialize(scene)
        engine._agents["a2"].x, engine._agents["a2"].y = 3, 0
        engine.step_index = 20
        step_result = engine.step()
        self.assertEqual(step_result.status, "error")
        self.assertEqual(step_result.termination_reason, "invalid_event")
        self.assertEqual(engine._open, {"e1", "e2"})
        result = engine.result()
        statuses = {record.event_id: record.status for record in result.event_log}
        self.assertEqual(statuses, {"ev1": "pending", "ev2": "failed"})

    def test_export_bundle_and_codec_reject_unsafe_run_id(self):
        import tempfile
        from safeflow.storage.codec import result_from_dict
        from safeflow.storage.files import export_bundle
        result = run_headless(verification_scene())
        bad = replace(result, run_id="/../../../outside",
                      final_snapshot=replace(result.final_snapshot, run_id="/../../../outside"))
        with self.assertRaises(ValidationError):
            result_from_dict(to_dict(bad))
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            export_bundle(td, bad)

    def test_generate_population_skips_unreachable_pockets(self):
        base = room(12, 10, exit_count=1)
        grid = [list(row) for row in base.grid]
        for x in range(5, 10):
            grid[4][x] = 1
            grid[8][x] = 1
        for y in range(4, 9):
            grid[y][5] = 1
            grid[y][9] = 1
        scene = replace(base, grid=tuple(map(tuple, grid)))
        populated = generate_population(scene, 5, 0)
        self.assertEqual(len(populated.agents), 5)

    def test_room_validates_small_and_tight_dimensions(self):
        for args in ((3, 5, 1, 1), (4, 4, 1, 1), (10, 10, 3, 2)):
            scene = room(args[0], args[1], exit_count=args[2], exit_width=args[3])
            self.assertTrue(validate_scenario(scene).valid)
        with self.assertRaises(ValueError):
            room(5, 5, exit_count=2, exit_width=2)


if __name__ == "__main__":
    unittest.main()
