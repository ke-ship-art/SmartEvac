import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from safeflow.application.calibration import calibrate_service_rate, config_for_strategy
from safeflow.application.experiment import FrozenExperimentInput, ExperimentRun, atomic_write, run_matrix, run_paired_experiment, summarize_runs
from safeflow.application.scenarios import room, verification_scene
from safeflow.core.generation import generate_population
from safeflow.core.simulation import run_headless
from safeflow.storage.codec import dumps, loads
from safeflow.storage.models import SimulationConfig


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        (root / ".cache").mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=root / ".cache")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_atomic_failure_preserves_old_file(self):
        from unittest.mock import patch
        path = self.root / "result.json"
        atomic_write(path, "old")
        with patch("safeflow.application.experiment.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                atomic_write(path, "new")
        self.assertEqual(path.read_text(), "old")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_paired_input_identical(self):
        scene = generate_population(room(), 30, 3)
        calibration = calibrate_service_rate(2)
        configs = tuple(config_for_strategy(scene, strategy, 3, {2: calibration}) for strategy in ("A", "B"))
        result = run_paired_experiment((FrozenExperimentInput("test", 3, scene, configs),))
        self.assertEqual(len(result.runs), 2)
        self.assertEqual(result.runs[0].result.scenario, result.runs[1].result.scenario)

    def test_paired_different_motion_parameters_rejected(self):
        scene = verification_scene()
        configs = (SimulationConfig(motion_seed=0), SimulationConfig(strategy="B", motion_seed=0, max_steps=9))
        with self.assertRaises(ValueError):
            run_paired_experiment((FrozenExperimentInput("test", 0, scene, configs),))

    def test_incomplete_samples_not_fabricated(self):
        scene = verification_scene()
        complete = run_headless(scene)
        timeout = run_headless(scene, SimulationConfig(max_steps=1))
        runs = (ExperimentRun("x", 0, "A", complete), ExperimentRun("x", 0, "B", timeout))
        raw, summary, differences = summarize_runs(runs)
        self.assertEqual(summary[1]["t100_s_n"], 0)
        self.assertIsNone(summary[1]["t100_s_mean"])
        self.assertIsNone(differences[0]["t100_s_A_minus_B"])
        self.assertEqual(raw[1]["remaining_count"], 1)

    def test_cancelled_excluded_from_summary(self):
        token = threading.Event()
        token.set()
        result = run_headless(verification_scene(), cancel_token=token)
        _, summary, _ = summarize_runs((ExperimentRun("x", 0, "A", result),))
        self.assertEqual(summary[0]["excluded_count"], 1)
        self.assertEqual(summary[0]["eligible_count"], 0)

    def test_matrix_resume_and_mutation_rejected(self):
        matrix = {"schema_version": "1.0", "dt_s": 0.25, "max_steps": 400, "formal_seeds": [0], "development_seeds": [10000], "conditions": [{"condition_id": "tiny", "layout": "auditorium", "population": 4}]}
        path = self.root / "matrix.json"
        path.write_text(dumps(matrix), encoding="utf-8")
        output = self.root / "output"
        first = run_matrix(path, output)
        self.assertEqual(first["saved_runs"], 2)
        before = (output / "runs" / "tiny-0-A.json").read_bytes()
        resumed = run_matrix(path, output, resume=True)
        self.assertEqual(resumed["saved_runs"], 2)
        self.assertEqual(before, (output / "runs" / "tiny-0-A.json").read_bytes())
        matrix["max_steps"] = 401
        path.write_text(dumps(matrix), encoding="utf-8")
        with self.assertRaises(ValueError):
            run_matrix(path, output, resume=True)

    def test_corrupt_checkpoint_rejected(self):
        matrix = {"schema_version": "1.0", "dt_s": 0.25, "max_steps": 400, "formal_seeds": [0], "development_seeds": [10000], "conditions": [{"condition_id": "tiny", "layout": "auditorium", "population": 4}]}
        path = self.root / "matrix.json"
        path.write_text(dumps(matrix), encoding="utf-8")
        output = self.root / "output"
        run_matrix(path, output)
        checkpoint = output / "runs" / "tiny-0-A.json"
        value = loads(checkpoint.read_text(encoding="utf-8"))
        value["metrics"]["t100_s"] = 999
        checkpoint.write_text(dumps(value), encoding="utf-8")
        with self.assertRaises(ValueError):
            run_matrix(path, output, resume=True)

    def test_concurrent_output_is_locked(self):
        from safeflow.application.experiment import _output_lock
        output = self.root / "output"
        output.mkdir()
        with _output_lock(output):
            with self.assertRaises(RuntimeError):
                run_matrix(self.root / "unused.json", output, resume=True)

    def test_cancel_after_first_strategy_then_resume(self):
        matrix = {
            "schema_version": "1.0", "dt_s": 0.25, "max_steps": 400,
            "formal_seeds": [0], "development_seeds": [10000],
            "conditions": [{"condition_id": "tiny", "layout": "auditorium", "population": 4}],
        }
        path = self.root / "matrix.json"
        path.write_text(dumps(matrix), encoding="utf-8")
        output = self.root / "output"
        token = threading.Event()
        cancelled = run_matrix(path, output, cancel_token=token, progress=lambda run: token.set())
        self.assertTrue(cancelled["cancelled"])
        self.assertEqual(cancelled["saved_runs"], 1)
        self.assertFalse(cancelled["complete"])
        before = (output / "runs" / "tiny-0-A.json").read_bytes()
        resumed = run_matrix(path, output, resume=True)
        self.assertTrue(resumed["complete"])
        self.assertEqual(resumed["saved_runs"], 2)
        self.assertEqual(before, (output / "runs" / "tiny-0-A.json").read_bytes())

    def test_matrix_handles_empty_conditions_bom_and_failed_events(self):
        from safeflow.storage.models import EventRecord
        matrix = {"schema_version": "1.0", "dt_s": 0.25, "max_steps": 10,
                  "formal_seeds": [0], "development_seeds": [1], "conditions": []}
        path = self.root / "matrix-bom.json"
        path.write_text(dumps(matrix), encoding="utf-8-sig")
        manifest = run_matrix(path, self.root / "out-empty", development=True)
        self.assertEqual(manifest["expected_runs"], 0)
        self.assertTrue(manifest["complete"])

        base = run_headless(verification_scene())
        failed = replace(base, status="error", event_log=(EventRecord("ev1", "e1", 0, None, "failed"),))
        cancelled = replace(base, status="cancelled", event_log=(EventRecord("ev1", "e1", 0, None, "pending"),))
        _, _, diffs = summarize_runs([ExperimentRun("c1", 0, "A", failed), ExperimentRun("c1", 0, "B", cancelled)])
        self.assertFalse(diffs[0]["same_actual_event_steps"])


if __name__ == "__main__":
    unittest.main()
