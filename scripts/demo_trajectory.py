"""Verified full-step trajectories used by the smooth demonstration player."""

import bisect
from dataclasses import replace
import hashlib
import importlib.metadata
import math
from pathlib import Path
import platform
from tempfile import SpooledTemporaryFile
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


PORTABLE_FILENAME = "replay.npz"
RESULT_KEYS = ("run_id", "input_hash", "logical_digest")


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

    def write_portable(self, folder, result, start_time_s):
        if any(getattr(self.result, field) != getattr(result, field) for field in RESULT_KEYS):
            raise ValueError("回放轨迹与所选运行不匹配")
        validate_replay_time(start_time_s, self.duration)
        path = folder / PORTABLE_FILENAME
        np.savez_compressed(path, **self.arrays)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return {"schema_version": 1, "arrays_sha256": digest, "start_time_s": start_time_s}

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


def validate_replay_time(time_s, duration):
    if not isinstance(time_s, (float, int)) or isinstance(time_s, bool) or not 0 <= time_s <= duration:
        raise ValueError("回看时间超出轨迹范围")


def read_portable_arrays(stream, result):
    steps = result.step_index + 1
    if steps != len(result.series) or not math.isclose(result.final_snapshot.time_s,
                                                       result.step_index * result.config.dt_s):
        raise ValueError("轨迹帧数或终止时刻与结果不一致")
    scenario = result.scenario
    people, exits = len(scenario.agents), len(scenario.exits)
    cell = result.config.density_cell_size_m
    layouts = {
        "positions": ((steps, people, 2), "f", (8,)),
        "velocities": ((steps, people, 2), "f", (8,)),
        "targets": ((steps, people), "i", (1,)),
        "exit_counts": ((steps, exits), "i", (2,)),
        "open_exits": ((steps, exits), "b", (1,)),
        "density_steps": ((None,), "i", (4, 8)),
        "densities": ((None, math.ceil(scenario.height_m / cell), math.ceil(scenario.width_m / cell)), "f", (8,)),
    }
    arrays = {}
    with zipfile.ZipFile(stream) as archive:
        names = archive.namelist()
        if len(names) != len(layouts) or set(names) != {name + ".npy" for name in layouts}:
            raise ValueError("轨迹数组清单不完整")
        for name, (expected, kind, item_sizes) in layouts.items():
            member = archive.getinfo(name + ".npy")
            with archive.open(member) as array:
                version = np.lib.format.read_magic(array)
                headers = {(1, 0): np.lib.format.read_array_header_1_0,
                           (2, 0): np.lib.format.read_array_header_2_0}
                if version not in headers:
                    raise ValueError("轨迹数组版本不受支持")
                shape, _, dtype = headers[version](array)
                if (len(shape) != len(expected) or
                        any(actual != size for actual, size in zip(shape, expected) if size is not None) or
                        dtype.kind != kind or dtype.itemsize not in item_sizes or
                        member.file_size - array.tell() != math.prod(shape) * dtype.itemsize):
                    raise ValueError(f"轨迹数组形状、类型或长度无效 · {name}")
                if name == "density_steps" and not 0 < shape[0] <= steps + 1:
                    # An event can update the density more than once at the
                    # final step, where the last snapshot replaces that frame.
                    raise ValueError("轨迹密度帧数无效")
                if name == "densities" and shape[0] != len(arrays["density_steps"]):
                    raise ValueError("轨迹密度帧数无效")
                array.seek(0)
                arrays[name] = np.lib.format.read_array(array, allow_pickle=False)

    density_steps = arrays["density_steps"]
    targets = arrays["targets"]
    counts = arrays["exit_counts"]
    positions = arrays["positions"]
    velocities = arrays["velocities"]
    active = np.isfinite(positions[..., 0])
    evacuated = counts.sum(axis=1)
    if (density_steps[0] != 0 or density_steps[-1] > result.step_index or np.any(np.diff(density_steps) < 0) or
            np.any(targets < -2) or np.any(targets >= exits) or
            np.any(counts < 0) or np.any(counts > people) or
            np.any(np.isfinite(positions[..., 1]) != active) or
            np.any(np.isfinite(velocities) != active[..., None]) or
            np.any(active.sum(axis=1) + evacuated != people) or
            not np.array_equal(evacuated, [point.evacuated_count for point in result.series])):
        raise ValueError("轨迹帧的时间、分配或人数记录无效")
    final = result.final_snapshot
    opened = {e.exit_id for e, state in zip(scenario.exits, arrays["open_exits"][-1]) if state}
    if (dict(zip((e.exit_id for e in scenario.exits), counts[-1])) != dict(final.exit_counts) or
            result.schema_version == "2.2" and opened != set(final.open_exit_ids)):
        raise ValueError("轨迹终态与结果快照不一致")
    return arrays


def load_portable_trajectory(folder, result):
    """Read supplied evidence without executing the solver or using its cache."""
    folder = Path(folder)
    manifest = folder / "manifest.json"
    path = folder / PORTABLE_FILENAME
    try:
        if not manifest.is_file() and not path.exists():
            return None
        metadata = loads(manifest.read_text(encoding="utf-8-sig"))
        replay = metadata.get("replay") if isinstance(metadata, dict) else None
        if replay is None and not path.exists():
            return None
        if not isinstance(replay, dict) or replay.get("schema_version") != 1:
            raise ValueError("回放轨迹清单缺失或版本不受支持")
        if any(metadata.get(field) != getattr(result, field) for field in RESULT_KEYS):
            raise ValueError("回放轨迹与所选运行不匹配")
        validate_replay_time(replay.get("start_time_s"), result.step_index * result.config.dt_s)
        with path.open("rb") as source, SpooledTemporaryFile(max_size=8 * 1024 * 1024) as checked:
            digest = hashlib.sha256()
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                checked.write(chunk)
            if digest.hexdigest() != replay.get("arrays_sha256"):
                raise ValueError("回放轨迹文件校验值不匹配")
            checked.seek(0)
            arrays = read_portable_arrays(checked, result)
        return Trajectory(result, arrays), replay["start_time_s"]
    except (OSError, EOFError, RuntimeError, TypeError, OverflowError, zipfile.BadZipFile) as exc:
        raise ValueError(f"无法读取回放轨迹 · {exc}") from exc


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


def generate_trajectory(scenario, config, folder, stop=None, allow=None, notify=None, *, fallback=None):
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
                    "snapshot": snapshot, "open_exits": tuple(sorted(engine.open_ids)),
                    "event_log": tuple(engine.event_log.values())})
            last_notice = time.monotonic()
    result = engine.result()
    arrays = {"positions": np.asarray(positions), "velocities": np.asarray(velocities),
              "targets": np.asarray(targets), "exit_counts": np.asarray(counts),
              "open_exits": np.asarray(opened), "density_steps": np.asarray(density_steps),
              "densities": np.asarray(densities)}
    try:
        write_trajectory(folder, scenario, config, result, arrays)
    except OSError:
        if fallback is None:
            raise
        write_trajectory(fallback, scenario, config, result, arrays)
        folder = fallback
    if notify:
        notify({"kind": "ready", "folder": str(folder)})
    return Trajectory(result, arrays)


def write_trajectory(folder, scenario, config, result, arrays):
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


def prepare_process(scenario, config, folder, stop, allow, connection, fallback=None):
    try:
        trace = generate_trajectory(scenario, config, folder, stop, allow, connection.send, fallback=fallback)
        if trace is None:
            connection.send({"kind": "cancelled"})
    except Exception as error:
        connection.send({"kind": "error", "message": str(error)})
    finally:
        connection.close()
