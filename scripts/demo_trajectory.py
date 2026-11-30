"""Verified full-step trajectories used by the smooth demonstration player."""

import bisect
from dataclasses import replace
import hashlib
import importlib.metadata
from pathlib import Path
import platform
import time
import uuid
import zipfile

import numpy as np
from demo_support import ROOT
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import initialize_continuous
from safeflow.continuous.codec import result_from_dict
from safeflow.continuous.engine import input_payload
from safeflow.continuous.native_backend import build_dependency
from safeflow.continuous.models import ContinuousConfig, ContinuousScenario, Position, Snapshot
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import decode, dumps, loads
from safeflow.storage.models import to_dict


def normalized_payload(scenario, config):
    scenario = decode(to_dict(scenario), ContinuousScenario)
    config = decode(to_dict(config), ContinuousConfig)
    scenario = replace(scenario, agents=tuple(sorted(scenario.agents, key=lambda agent: agent.agent_id)),
                       exits=tuple(sorted(scenario.exits, key=lambda exit_: exit_.exit_id)),
                       events=tuple(sorted(scenario.events, key=lambda event: (event.requested_time_s, event.event_id))))
    return input_payload(scenario, config)


def trajectory_engine_hash():
    # Presentation changes do not alter physical trajectories. Keep the full
    # original result/source digest intact and independently bind its engine.
    import safeflow.application.experiment as experiment
    root = Path(experiment.__file__).resolve().parents[1]
    digest = hashlib.sha256()
    paths = [p for p in root.rglob('*.py') if 'ui' not in p.relative_to(root).parts]
    paths += list(root.glob('continuous/native/library.json'))
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode('utf8')+b'\0')
        digest.update(path.read_bytes())
    return digest.hexdigest()


def trajectory_key(scenario, config):
    return canonical_hash({"engine_hash": trajectory_engine_hash(), "input": normalized_payload(scenario, config)})


class Trajectory:
    def __init__(self, result, arrays):
        self.result = result
        self.arrays = arrays
        self.agents = tuple(sorted(result.scenario.agents, key=lambda agent: agent.agent_id))
        self.exits = tuple(exit_.exit_id for exit_ in result.scenario.exits)
        self.duration = result.step_index * result.config.dt_s
        self.density_index = -1
        self.density = ()

    def snapshot(self, time_s):
        time_s = min(self.duration, max(0., time_s))
        if time_s >= self.duration:
            return self.result.final_snapshot, tuple(self.exits[index] for index in range(len(self.exits))
                                                      if self.arrays["open_exits"][-1, index])
        index = min(int(time_s / self.result.config.dt_s + 1e-8), self.result.step_index)
        following = min(index + 1, self.result.step_index)
        fraction = max(0., min(1., time_s / self.result.config.dt_s - index))
        points = self.arrays["positions"][index].copy()
        next_points = self.arrays["positions"][following]
        valid = np.isfinite(points[:, 0])
        interpolated = valid & np.isfinite(next_points[:, 0])
        points[interpolated] += (next_points[interpolated] - points[interpolated]) * fraction
        velocities = self.arrays["velocities"][index]
        targets = self.arrays["targets"][index]
        positions = tuple(Position(agent.agent_id, float(points[column, 0]), float(points[column, 1]),
                                   float(velocities[column, 0]), float(velocities[column, 1]), agent.radius_m,
                                   self.exits[targets[column]] if targets[column] >= 0 else None)
                          for column, agent in enumerate(self.agents) if valid[column])
        density_index = bisect.bisect_right(self.arrays["density_steps"], index) - 1
        if density_index != self.density_index:
            self.density_index = density_index
            self.density = tuple(tuple(None if np.isnan(value) else float(value) for value in row)
                                 for row in self.arrays["densities"][density_index])
        counts = tuple((exit_id, int(self.arrays["exit_counts"][index, column]))
                       for column, exit_id in enumerate(self.exits))
        snapshot = Snapshot(self.result.run_id, index, time_s, positions,
                            len(self.agents) - len(positions), counts, "running", self.density,
                            self.result.config.density_cell_size_m)
        open_exits = tuple(exit_id for column, exit_id in enumerate(self.exits)
                           if self.arrays["open_exits"][index, column])
        snapshot = replace(snapshot, open_exit_ids=open_exits)
        return snapshot, open_exits


def load_trajectory(folder, scenario, config):
    folder = Path(folder)
    manifest = folder / "manifest.json"
    if not manifest.exists():
        return None
    try:
        data = loads(manifest.read_text(encoding="utf-8"))
        if (data["schema_version"] != 2 or data.get('engine_hash') != trajectory_engine_hash()
                or data["key"] != trajectory_key(scenario, config)):
            return None
        filename = data["arrays"]
        if Path(filename).name != filename:
            return None
        path = folder / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != data["arrays_sha256"]:
            return None
        result = result_from_dict(data["result"])
        if result.input_hash != canonical_hash(normalized_payload(scenario, config)):
            return None
        versions = {"python": platform.python_version(),
                    **{name: importlib.metadata.version(name) for name in ("numpy", "jupedsim", "shapely")}}
        versions.update((build_dependency(),))
        if dict(result.dependency_versions) != versions:
            return None
        with np.load(path, allow_pickle=False) as archive:
            arrays = {name: archive[name] for name in archive.files}
        expected = (result.step_index + 1, len(result.scenario.agents), 2)
        if arrays["positions"].shape != expected or arrays["velocities"].shape != expected:
            return None
        if (arrays["targets"].shape != expected[:2]
                or arrays["exit_counts"].shape != (expected[0], len(result.scenario.exits))
                or arrays["open_exits"].shape != arrays["exit_counts"].shape
                or arrays["density_steps"].ndim != 1 or not len(arrays["density_steps"])
                or arrays["density_steps"][0] != 0
                or np.any(np.diff(arrays["density_steps"]) < 0)
                or arrays["density_steps"][-1] > result.step_index
                or len(arrays["densities"]) != len(arrays["density_steps"])):
            return None
        return Trajectory(result, arrays)
    except (OSError, ValueError, KeyError, TypeError, EOFError, RuntimeError, zipfile.BadZipFile):
        return None


def generate_trajectory(scenario, config, folder, stop=None, allow=None, notify=None):
    engine = initialize_continuous(scenario, config)
    agents = tuple(sorted(engine.scenario.agents, key=lambda agent: agent.agent_id))
    columns = {agent.agent_id: column for column, agent in enumerate(agents)}
    exits = tuple(exit_.exit_id for exit_ in engine.scenario.exits)
    exit_columns = {exit_id: column for column, exit_id in enumerate(exits)}
    positions, velocities, targets, counts, opened = [], [], [], [], []
    density_steps, densities = [], []
    last_density = None
    last_notice = 0.

    def record(snapshot):
        nonlocal last_density
        points = np.full((len(agents), 2), np.nan)
        speeds = np.full_like(points, np.nan)
        destinations = np.full(len(agents), -2, dtype=np.int8)
        for agent in snapshot.active_positions:
            column = columns[agent.agent_id]
            points[column] = (agent.x_m, agent.y_m)
            speeds[column] = (agent.vx_m_s, agent.vy_m_s)
            destinations[column] = exit_columns.get(agent.target_exit_id, -1)
        values = (points, speeds, destinations,
                  np.array([dict(snapshot.exit_counts)[exit_id] for exit_id in exits], dtype=np.int16),
                  np.array([exit_id in engine.open_ids for exit_id in exits], dtype=bool))
        for rows, value in zip((positions, velocities, targets, counts, opened), values):
            if snapshot.step_index == len(rows):
                rows.append(value)
            else:
                rows[snapshot.step_index] = value
        if snapshot.density != last_density:
            density_steps.append(snapshot.step_index)
            densities.append(np.asarray(snapshot.density, dtype=float))
            last_density = snapshot.density

    initial = engine.snapshot()
    record(initial)
    if notify:
        notify({"kind": "initial", "snapshot": initial, "open_exits": tuple(engine.open_ids)})
    while not engine.finished:
        if stop is not None and stop.is_set():
            engine.cancel()
            return None
        if allow is not None and not allow.wait(.05):
            continue
        engine.step()
        snapshot = engine.snapshot()
        record(snapshot)
        if notify and time.monotonic() - last_notice >= .1:
            notify({"kind": "progress", "time_s": snapshot.time_s,
                    "snapshot": snapshot, "open_exits": tuple(sorted(engine.open_ids))})
            last_notice = time.monotonic()
    result = engine.result()
    if result.status == "error":
        raise RuntimeError(result.termination_reason)
    arrays = {"positions": np.asarray(positions), "velocities": np.asarray(velocities),
              "targets": np.asarray(targets), "exit_counts": np.asarray(counts),
              "open_exits": np.asarray(opened), "density_steps": np.asarray(density_steps),
              "densities": np.asarray(densities)}
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    filename = uuid.uuid4().hex + ".npz"
    temporary = folder / (filename + ".tmp")
    path = folder / filename
    try:
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, **arrays)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    atomic_write(folder / "manifest.json", dumps({
        "schema_version": 2, "engine_hash": trajectory_engine_hash(),
        "key": trajectory_key(scenario, config), "result": result,
        "arrays": filename, "arrays_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }))
    return Trajectory(result, arrays)


def prepare_process(scenario, config, folder, stop, allow, connection):
    try:
        trace = generate_trajectory(scenario, config, folder, stop, allow, connection.send)
        connection.send({"kind": "ready" if trace is not None else "cancelled"})
    except Exception as error:
        connection.send({"kind": "error", "message": str(error)})
    finally:
        connection.close()
