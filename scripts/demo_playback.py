"""Wall-clock playback with isolated, cancellable preparation of real traces."""

import multiprocessing
from dataclasses import replace
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import time
import uuid

from demo_support import DemoWorker, Frame, ROOT, load_inputs
from demo_trajectory import load_trajectory, prepare_process, trajectory_key
from safeflow.storage.files import atomic_text
from safeflow.storage.codec import dumps


class PlaybackClock:
    def __init__(self, duration, dt_s, now=None):
        self.duration = duration
        self.dt_s = dt_s
        self.time_s = 0.
        self.speed = 1.
        self.running = False
        self.anchor = time.monotonic() if now is None else now

    def update(self, now=None):
        now = time.monotonic() if now is None else now
        if self.running:
            self.time_s = min(self.duration, self.time_s + max(0., now - self.anchor) * self.speed)
        self.anchor = now
        return self.time_s

    def set_running(self, running, now=None):
        self.update(now)
        self.running = running

    def set_speed(self, speed, now=None):
        self.update(now)
        self.speed = speed

    def step(self):
        self.set_running(False)
        self.time_s = min(self.duration, self.time_s + self.dt_s)

    def seek(self, time_s):
        self.set_running(False)
        self.time_s = min(self.duration, max(0., time_s))


class PlaybackWorker(DemoWorker):
    def __init__(self, output, cache_root=None):
        super().__init__(output, "evacuation-playback")
        self.cache_root = Path(cache_root) if cache_root else ROOT / "experiments/output/demo-playback"
        self.trace = None
        self.clock = None
        self.scenario = None
        self.config = None
        self.initial = None
        self.open_exits = ()
        self.calculated_time = 0.
        self.event_log = ()
        self.process = None
        self.connection = None
        self.stop_event = None
        self.allow_event = None
        self.folder = None
        self.fallback = None
        self.save_attempted = False
        self.save_error = ""

    def set_trace(self, trace):
        # The cached numerical evidence keeps its digest. Each playback gets
        # its own session id and final snapshot so it can be selected separately.
        run_id = uuid.uuid4().hex
        self.recorded_run_id = trace.result.run_id
        trace.result = replace(trace.result, run_id=run_id,
                               final_snapshot=replace(trace.result.final_snapshot, run_id=run_id))
        self.trace = trace
        self.clock = PlaybackClock(trace.duration, self.config.dt_s)
        self.clock.set_speed(self.speed)

    def publish(self, error=""):
        snapshot, result = self.initial, None
        opened = self.open_exits
        if self.trace is not None:
            snapshot, opened = self.trace.snapshot(self.clock.update())
            if self.clock.time_s >= self.clock.duration:
                self.playing = False
                self.clock.set_running(False)
                result = self.trace.result
        saving = bool(result and not self.save_attempted and not error)
        frame = Frame(
            generation=self.generation, scenario=self.scenario, snapshot=snapshot, open_exits=opened,
            playing=self.playing, result=result, error=error,
            movement_version=self.config.movement_rule_version if self.config else "",
            dt_s=self.config.dt_s if self.config else 0., preparing=self.trace is None and self.config is not None,
            calculated_time_s=self.calculated_time,
            event_log=self.trace.result.event_log if self.trace else self.event_log,
            duration_s=self.trace.duration if self.trace else None,
            saving=saving, save_error=self.save_error,
            series=self.trace.result.series if self.trace else (),
        )
        self.send_frame(frame)
        if saving:
            self.save_attempted = True
            try:
                atomic_text(self.output, dumps(result))
            except OSError as exc:
                self.save_error = str(exc)
            self.send_frame(replace(frame, saving=False, save_error=self.save_error))

    def stop_preparation(self):
        if self.process is not None:
            self.stop_event.set()
            self.allow_event.set()
            self.process.join(timeout=1.)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=2.)
            self.connection.close()
            self.process = None
            self.connection = None
        if self.fallback is not None:
            self.fallback.cleanup()
            self.fallback = None

    def reset(self, generation, payload):
        self.stop_preparation()
        self.generation = generation
        self.playing = False
        self.trace, self.clock, self.initial = None, None, None
        self.scenario, self.config = None, None
        self.calculated_time = 0.
        self.event_log = ()
        self.save_attempted = False
        self.save_error = ""
        self.scenario, self.config = load_inputs(*payload)
        key = trajectory_key(self.scenario, self.config)
        self.folder = self.cache_root / key
        for folder in (ROOT / "scenarios/continuous/playback" / key, self.folder):
            trace = load_trajectory(folder, self.scenario, self.config)
            if trace is not None:
                self.set_trace(trace)
                break
        if self.trace is None:
            self.fallback = TemporaryDirectory(prefix="safeflow-trajectory-")
            context = multiprocessing.get_context("spawn")
            self.stop_event = context.Event()
            self.allow_event = context.Event()
            self.connection, child_connection = context.Pipe(duplex=False)
            self.process = context.Process(target=prepare_process,
                                           args=(self.scenario, self.config, self.folder,
                                                 self.stop_event, self.allow_event, child_connection,
                                                 Path(self.fallback.name)))
            self.process.start()
            child_connection.close()
        self.publish()

    def receive_progress(self):
        if self.connection is None:
            return
        while self.connection.poll():
            message = self.connection.recv()
            if message["kind"] == "initial":
                self.initial = message["snapshot"]
                self.open_exits = message["open_exits"]
            elif message["kind"] == "progress":
                self.calculated_time = message["time_s"]
                self.event_log = message.get("event_log", ())
                # Cold runs show genuine engine frames while the trace is built.
                # The completed trace is then available for subsequent replays.
                if "snapshot" in message:
                    self.initial = message["snapshot"]
                    self.open_exits = message["open_exits"]
            elif message["kind"] == "ready":
                trace = load_trajectory(message.get("folder", self.folder), self.scenario, self.config)
                if trace is None:
                    raise ValueError("生成的轨迹未通过完整性检查")
                was_playing = self.playing
                self.set_trace(trace)
                if self.calculated_time > 0:
                    self.clock.time_s = self.trace.duration
                self.clock.set_running(was_playing)
                self.process.join(timeout=1.)
                self.connection.close()
                self.connection = None
                self.process = None
                break
            elif message["kind"] == "error":
                raise RuntimeError(message["message"])
            self.publish()

    def run(self):
        try:
            while True:
                # Windows timer quantization (15.6 ms ticks) can round a 15 ms
                # queue wait up to ~31 ms (~31 FPS). Polling at 8 ms keeps the
                # latest verified snapshot ahead of the 16 ms Qt display clock.
                timeout = .008 if self.playing or self.process is not None else None
                try:
                    generation, action, payload = self.commands.get(timeout=timeout)
                except queue.Empty:
                    action = None
                if action == "close":
                    return
                try:
                    if action == "reset":
                        self.reset(generation, payload)
                    elif action is not None and generation == self.generation:
                        if action == "speed":
                            self.speed = float(payload)
                            if self.clock is not None:
                                self.clock.set_speed(self.speed)
                        elif self.config is not None:
                            self.playing = action == "play"
                            if self.clock is not None:
                                self.clock.set_running(self.playing)
                                if action == "step":
                                    self.clock.step()
                                elif action == "seek":
                                    self.clock.seek(float(payload))
                            elif self.playing:
                                self.allow_event.set()
                            else:
                                self.allow_event.clear()
                        self.publish()
                    self.receive_progress()
                    if self.trace is not None and self.playing:
                        self.publish()
                except Exception as error:
                    self.playing = False
                    if self.clock is not None:
                        self.clock.set_running(False)
                    self.stop_preparation()
                    self.publish(str(error) or f"{type(error).__name__}：轨迹计算进程提前结束，请重新开始")
        finally:
            self.stop_preparation()
