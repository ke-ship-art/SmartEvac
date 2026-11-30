"""One Qt worker owns the engine; commands are handled between small batches."""
from dataclasses import replace
from time import monotonic
from threading import Event
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from .. import initialize
from .calibration import calibrate_service_rate, config_for_strategy


def prepare_config(scene, config, evidence=None):
    if config.strategy != 'B':
        return config
    speeds = {a.speed_m_s for a in scene.agents}
    if len(speeds) != 1:
        raise ValueError('拥堵策略桌面标定仅支持统一正速度，请重新生成人员')
    calibrations = {w: calibrate_service_rate(w, speed_m_s=next(iter(speeds)),
                    cell_size_m=scene.cell_size_m, dt_s=config.dt_s)
                    for w in {len(e.cells) for e in scene.exits}}
    if evidence is not None:
        evidence.update({str(w): value for w, value in calibrations.items()})
    calibrated = config_for_strategy(scene, 'B', config.motion_seed, calibrations,
                                     dt_s=config.dt_s, max_steps=config.max_steps)
    return replace(config, strategy_params=replace(config.strategy_params,
                    service_rates=calibrated.strategy_params.service_rates))


class SimulationWorker(QObject):
    snapshot = Signal(object)
    state = Signal(str)
    finished = Signal(object)
    comparison = Signal(object)
    failed = Signal(str)
    calibrated = Signal(object)
    phase = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.engine = None
        self.timer = None
        self.playing = False
        self.speed = 1.0
        self.cancel_event = Event()
        self.comparing = False
        self.comparison_results = []

    @Slot(object, object, bool)
    def start_run(self, scene, config, play):
        try:
            self.comparing = False
            evidence = {}
            prepared = prepare_config(scene, config, evidence)
            self.calibrated.emit(evidence)
            self._start_engine(scene, prepared, play)
        except Exception as exc:
            self.failed.emit(str(exc))

    def _start_engine(self, scene, config, play):
        self.engine = initialize(scene, config)
        if self.timer is None:
            self.timer = QTimer(self)
            self.timer.setInterval(16)
            self.timer.timeout.connect(self.tick)
        self.phase.emit(config.strategy, self.engine.run_id)
        self.snapshot.emit(self.engine.snapshot())
        self.set_playing(play)

    @Slot(bool)
    def set_playing(self, playing):
        if self.engine is None or self.engine.finished:
            return
        self.playing = playing
        self.anchor_time = monotonic()
        self.anchor_step = self.engine.step_index
        self.timer.start() if playing else self.timer.stop()
        self.state.emit('RUNNING' if playing else 'PAUSED')

    @Slot(float)
    def set_speed(self, speed):
        self.speed = speed
        if self.engine is not None and not self.engine.finished:
            self.anchor_time, self.anchor_step = monotonic(), self.engine.step_index

    def publish(self):
        self.snapshot.emit(self.engine.snapshot())
        if self.engine.finished:
            self.timer.stop()
            play_next = self.playing
            self.playing = False
            result = self.engine.result()
            if self.comparing:
                self.comparison_results.append(result)
                if len(self.comparison_results) == 1 and not self.cancel_event.is_set() and result.status != 'cancelled':
                    self._start_engine(self.comparison_scene, self.comparison_config, play_next)
                else:
                    self.comparing = False
                    self.comparison.emit(tuple(self.comparison_results))
            else:
                self.finished.emit(result)

    @Slot()
    def tick(self):
        try:
            deadline = monotonic() + .012
            target = self.anchor_step + int((monotonic()-self.anchor_time)*self.speed/self.engine.config.dt_s)
            while self.engine.step_index < target and not self.engine.finished and monotonic() < deadline:
                self.engine.step()
            self.publish()
        except Exception as exc:
            self.timer.stop()
            self.failed.emit(str(exc))

    @Slot()
    def single_step(self):
        if self.engine is not None and not self.engine.finished:
            try:
                self.engine.step()
                self.publish()
            except Exception as exc:
                self.failed.emit(str(exc))

    @Slot()
    def cancel(self):
        if self.engine is not None and not self.engine.finished:
            self.engine.cancel()
            self.publish()

    @Slot(object, object)
    def compare(self, scene, config):
        try:
            evidence = {}
            prepared = prepare_config(scene, replace(config, strategy='B'), evidence)
            self.calibrated.emit(evidence)
            if self.cancel_event.is_set():
                self.comparison.emit(())
                return
            self.comparing = True
            self.comparison_results = []
            self.comparison_scene = scene
            self.comparison_config = prepared
            self._start_engine(scene, replace(prepared, strategy='A'), True)
        except Exception as exc:
            self.comparing = False
            self.failed.emit(str(exc))
