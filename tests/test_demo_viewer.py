"""The demo shell preserves the engine's result under interactive scheduling."""

from pathlib import Path
import queue
import sys
import time

import pytest
pytest.importorskip("jupedsim")
pytest.importorskip("tkinter")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from demo_viewer import SimulationWorker, load_inputs
from safeflow.continuous import run_continuous_headless

SCENARIO = ROOT / "scenarios/continuous/interface-check/scenario.json"
CONFIG = ROOT / "scenarios/continuous/demo-config.json"


def wait_frame(worker, predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            frame = worker.frames.get(timeout=max(.001, deadline - time.monotonic()))
        except queue.Empty:
            break
        if predicate(frame):
            assert not frame.error, frame.error
            return frame
    pytest.fail("Demo worker did not produce the expected frame")


@pytest.mark.parametrize("policy", ("nearest", "B-v2"))
def test_demo_pause_step_reset_and_speed_preserve_results(tmp_path, policy):
    scenario, config = load_inputs(SCENARIO, CONFIG, policy)
    expected = run_continuous_headless(scenario, config)
    worker = SimulationWorker(tmp_path / "result.json")
    worker.start()
    try:
        worker.submit(1, "reset", (SCENARIO, CONFIG, policy))
        wait_frame(worker, lambda f: f.generation == 1 and f.snapshot.step_index == 0)
        worker.submit(1, "step")
        wait_frame(worker, lambda f: f.snapshot.step_index == 1 and not f.playing)
        worker.submit(1, "play")
        wait_frame(worker, lambda f: f.playing)
        worker.submit(1, "pause")
        paused = wait_frame(worker, lambda f: not f.playing)
        time.sleep(.05)
        worker.submit(1, "pause")
        checked = wait_frame(worker, lambda f: not f.playing)
        assert checked.snapshot.step_index == paused.snapshot.step_index
        worker.submit(1, "speed", 100.)
        worker.submit(1, "play")
        finished = wait_frame(worker, lambda f: f.result is not None)
        assert finished.result.logical_digest == expected.logical_digest
        worker.submit(2, "reset", (SCENARIO, CONFIG, policy))
        wait_frame(worker, lambda f: f.generation == 2 and f.snapshot.step_index == 0)
        worker.submit(1, "play")
        worker.submit(2, "pause")
        reset = wait_frame(worker, lambda f: f.generation == 2 and not f.playing)
        assert reset.snapshot.step_index == 0
        assert len(reset.snapshot.active_positions) == len(scenario.agents)
    finally:
        worker.submit(2, "close")
        worker.join(timeout=5)
        assert not worker.is_alive()
