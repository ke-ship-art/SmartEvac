"""Playback speed follows wall time while the numerical results stay fixed."""

from dataclasses import replace
from pathlib import Path
import queue
import sys
import time

import numpy as np
import pytest
pytest.importorskip("jupedsim")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from demo_support import load_inputs
from demo_playback import PlaybackClock, PlaybackWorker
from demo_trajectory import generate_trajectory, load_portable_trajectory, load_trajectory, trajectory_key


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
    pytest.fail("The desktop playback worker did not produce the expected frame")


@pytest.mark.parametrize("speed", (.5, 1., 2., 5., 10.))
def test_playback_clock_follows_requested_speed(speed):
    clock = PlaybackClock(100., .02, now=10.)
    clock.set_speed(speed, now=10.)
    clock.set_running(True, now=10.)
    assert clock.update(now=14.) == pytest.approx(4. * speed)


def test_playback_speed_change_pause_step_and_finish_are_continuous():
    clock = PlaybackClock(20., .02, now=10.)
    clock.set_running(True, now=10.)
    clock.set_speed(10., now=12.)
    assert clock.time_s == 2.
    clock.set_running(False, now=13.)
    assert clock.update(now=100.) == 12.
    clock.step()
    assert clock.time_s == pytest.approx(12.02)
    clock.set_running(True, now=100.)
    assert clock.update(now=200.) == 20.


@pytest.fixture
def recorded(tmp_path):
    scenario, config = load_inputs(ROOT / "scenarios/continuous/interface-check/scenario.json",
                                   ROOT / "scenarios/continuous/demo-config.json", "B-v2")
    scenario = replace(scenario, scenario_id="playback-test")
    folder = tmp_path / trajectory_key(scenario, config)
    trace = generate_trajectory(scenario, config, folder)
    return scenario, config, folder, trace


def test_trace_interpolates_actual_step_positions_and_preserves_result(recorded):
    scenario, config, folder, trace = recorded
    loaded = load_trajectory(folder, scenario, config)
    assert loaded is not None
    index = 3
    snapshot, _ = loaded.snapshot((index + .5) * config.dt_s)
    for column, position in enumerate(snapshot.active_positions):
        expected = np.mean(loaded.arrays["positions"][[index, index + 1], column], axis=0)
        assert (position.x_m, position.y_m) == pytest.approx(expected, abs=1e-12)
    final, _ = loaded.snapshot(loaded.duration + 100.)
    assert final == trace.result.final_snapshot
    assert loaded.result.logical_digest == trace.result.logical_digest


def test_cache_reuses_reordered_inputs_and_rejects_changed_inputs(recorded):
    scenario, config, folder, _ = recorded
    reordered = replace(scenario, agents=tuple(reversed(scenario.agents)), exits=tuple(reversed(scenario.exits)))
    assert trajectory_key(reordered, config) == trajectory_key(scenario, config)
    assert load_trajectory(folder, reordered, config) is not None
    assert load_trajectory(folder, scenario, replace(config, max_steps=100)) is None
    array_file = next(folder.glob("*.npz"))
    array_file.write_bytes(array_file.read_bytes() + b"corrupted")
    assert load_trajectory(folder, scenario, config) is None


def test_preparation_process_can_close_while_waiting_for_play(tmp_path):
    scenario_path = ROOT / "scenarios/continuous/interface-check/scenario.json"
    config_path = ROOT / "scenarios/continuous/demo-config.json"
    worker = PlaybackWorker(tmp_path / "result.json", cache_root=tmp_path / "cache")
    worker.start()
    try:
        # A distinct scenario identity avoids the packaged preset cache.
        from safeflow.storage.codec import dumps
        scenario, config = load_inputs(scenario_path, config_path, "B-v2")
        scene = tmp_path / "scenario.json"
        scene.write_text(dumps(replace(scenario, scenario_id="prepare-close-test")), encoding="utf-8")
        worker.submit(1, "reset", (scene, config_path, "B-v2"))
        frame = wait_frame(worker, lambda f: f.preparing and f.snapshot is not None)
        assert frame.snapshot.step_index == 0
    finally:
        worker.submit(1, "close")
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert worker.process is None


def test_cold_preparation_finishes_and_replays_the_actual_result(tmp_path):
    from safeflow.continuous import run_continuous_headless
    from safeflow.storage.codec import dumps
    scenario, config = load_inputs(ROOT / "scenarios/continuous/interface-check/scenario.json",
                                   ROOT / "scenarios/continuous/demo-config.json", "B-v2")
    scenario = replace(scenario, scenario_id="prepare-complete-test")
    expected = run_continuous_headless(scenario, config)
    scene = tmp_path / "scene.json"
    scene.write_text(dumps(scenario), encoding="utf-8")
    worker = PlaybackWorker(tmp_path / "result.json", cache_root=tmp_path / "cache")
    worker.start()
    try:
        worker.submit(1, "reset", (scene, ROOT / "scenarios/continuous/demo-config.json", "B-v2"))
        wait_frame(worker, lambda frame: frame.preparing and frame.snapshot is not None)
        worker.submit(1, "speed", 100.)
        worker.submit(1, "play")
        final = wait_frame(worker, lambda frame: frame.result is not None)
        assert final.result.logical_digest == expected.logical_digest
        assert load_trajectory(tmp_path / "cache" / trajectory_key(scenario, config), scenario, config) is not None
    finally:
        worker.submit(1, "close")
        worker.join(timeout=5)
        assert not worker.is_alive()


def test_cold_preparation_publishes_actual_moving_snapshots(tmp_path):
    from safeflow.storage.codec import dumps
    scene,config=load_inputs(ROOT/'scenarios/continuous/interface-check/scenario.json',
                             ROOT/'scenarios/continuous/demo-config.json','nearest')
    scene=replace(scene,scenario_id='preview-cold-test')
    config=replace(config,dt_s=.001)
    scene_path=tmp_path/'scene.json';scene_path.write_text(dumps(scene),encoding='utf8')
    config_path=tmp_path/'config.json';config_path.write_text(dumps(config),encoding='utf8')
    worker=PlaybackWorker(tmp_path/'result.json',cache_root=tmp_path/'cache');worker.start()
    try:
        worker.submit(1,'reset',(scene_path,config_path,'nearest'))
        first=wait_frame(worker,lambda f:f.preparing and f.snapshot is not None)
        worker.submit(1,'play')
        moving=wait_frame(worker,lambda f:f.preparing and f.snapshot is not None and f.snapshot.time_s>0)
        assert moving.snapshot.step_index>0
        assert moving.snapshot.time_s==moving.calculated_time_s
        assert moving.snapshot.active_positions!=first.snapshot.active_positions
    finally:
        worker.submit(1,'close');worker.join(timeout=5)
        assert not worker.is_alive()


def test_cache_keeps_original_result_provenance_across_presentation_changes(recorded,monkeypatch):
    import demo_trajectory
    scene,config,folder,trace=recorded
    monkeypatch.setattr(demo_trajectory,'implementation_hash',lambda:'presentation-only-change')
    loaded=load_trajectory(folder,scene,config)
    assert loaded is not None
    assert loaded.result.source_hash==trace.result.source_hash
    assert loaded.result.logical_digest==trace.result.logical_digest
    monkeypatch.setattr(demo_trajectory,'trajectory_engine_hash',lambda:'different-engine')
    assert load_trajectory(folder,scene,config) is None


def test_portable_trajectory_rejects_wrong_run_and_corruption(recorded,tmp_path,monkeypatch):
    import hashlib
    from safeflow.ui.continuous_services import export_result
    from safeflow.storage.codec import dumps,loads
    import demo_trajectory

    _,_,_,trace=recorded
    result=trace.result
    bundle=export_result(tmp_path,result,trajectory=trace,start_time_s=1.02)
    monkeypatch.setattr(demo_trajectory,'trajectory_key',lambda *_:pytest.fail('回放交接不应依赖本机缓存'))
    loaded,start=load_portable_trajectory(bundle,result)
    assert start==1.02 and loaded.snapshot(start)==trace.snapshot(start)

    with pytest.raises(ValueError,match='所选运行不匹配'):
        load_portable_trajectory(bundle,replace(result,run_id='different-run'))
    archive=bundle/'replay.npz'
    with archive.open('ab') as stream:
        stream.write(b'changed')
    with pytest.raises(ValueError,match='校验值不匹配'):
        load_portable_trajectory(bundle,result)
    arrays={**trace.arrays,'targets':trace.arrays['targets'][:,1:]}
    np.savez_compressed(archive,**arrays)
    manifest=bundle/'manifest.json'
    data=loads(manifest.read_text(encoding='utf-8'))
    data['replay']['arrays_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
    manifest.write_text(dumps(data),encoding='utf-8')
    with pytest.raises(ValueError,match='数组形状'):
        load_portable_trajectory(bundle,result)
