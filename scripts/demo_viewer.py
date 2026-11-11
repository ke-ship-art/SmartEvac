"""Small Tk animation shell around the public continuous-engine interface."""

import argparse
import os
from pathlib import Path
import queue
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
for variable, directory in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
    bundled = ROOT / "runtime/tcl" / directory
    if bundled.exists():
        os.environ[variable] = str(bundled)

import tkinter as tk
from tkinter import ttk

from safeflow.application.experiment import atomic_write
from safeflow.continuous import initialize_continuous
from safeflow.storage.codec import dumps
from demo_support import DemoWorker, Frame, load_inputs
from demo_playback import PlaybackWorker

SCENARIOS = {
    "教室 · 200 人": "classroom-200.json",
    "报告厅 · 300 人": "auditorium-300.json",
    "窄通道 · 100 人": "bottleneck-100.json",
    "原滞留回归 · 3 人": "narrow-three-regression.json",
    "快速联调 · 6 人": "interface-check/scenario.json",
    "三出口关闭 · 8 人": "three-exit-closure.json",
    "反应延迟 · 8 人": "reaction-delay-8.json",
    "混合速度与体型 · 12 人": "mixed-population-12.json",
    "出口反复开关 · 12 人": "exit-cycles-12.json",
    "含静止人员 · 13 人": "mixed-stationary-13.json",
}
POLICIES = {"容量分流 B-v2（修订试验）": "B-v2", "最近出口 A": "nearest"}
COLORS = ("#2563eb", "#d97706", "#059669", "#9333ea")


class SimulationWorker(DemoWorker):
    def __init__(self, output):
        super().__init__(output, "evacuation-demo")
        self.engine = None
        self.next_step = 0.0
        self.last_frame = 0.0

    def publish(self, error=""):
        frame = Frame(self.generation, error=error)
        if self.engine is not None:
            frame = Frame(self.generation, self.engine.scenario, self.engine.snapshot(),
                          tuple(sorted(self.engine.open_ids)), self.playing,
                          self.engine.result() if self.engine.finished else None, error,
                          self.engine.config.movement_rule_version, self.engine.config.dt_s)
        self.send_frame(frame)
        self.last_frame = time.monotonic()

    def save(self):
        atomic_write(self.output, dumps(self.engine.result()))

    def advance(self):
        self.engine.step()
        if self.engine.finished:
            self.playing = False
            self.save()
        if not self.playing or time.monotonic() - self.last_frame >= 1 / 30:
            self.publish()

    def run(self):
        while True:
            timeout = max(0., self.next_step - time.monotonic()) if self.playing else None
            try:
                generation, action, payload = self.commands.get(timeout=timeout)
            except queue.Empty:
                try:
                    self.advance()
                    self.next_step = max(self.next_step + self.engine.config.dt_s / self.speed,
                                         time.monotonic())
                except Exception as error:
                    self.playing = False
                    self.publish(str(error))
                continue
            if action == "close":
                try:
                    if self.engine is not None and not self.engine.finished:
                        self.engine.cancel()
                        if self.engine.step_index:
                            self.save()
                except Exception as error:
                    self.publish(str(error))
                return
            try:
                if action == "reset":
                    if self.engine is not None and not self.engine.finished:
                        self.engine.cancel()
                    self.engine = None
                    self.playing = False
                    self.generation = generation
                    scenario, config = load_inputs(*payload)
                    self.engine = initialize_continuous(scenario, config)
                elif generation != self.generation:
                    continue
                elif action == "speed":
                    self.speed = float(payload)
                elif self.engine is not None and not self.engine.finished:
                    self.playing = action == "play"
                    if action == "step":
                        self.advance()
                self.next_step = time.monotonic()
                self.publish()
            except Exception as error:
                self.playing = False
                self.publish(str(error))


class DemoWindow:
    def __init__(self, root, scenario_path, config_path, output, live=False):
        self.root = root
        self.config_path = config_path
        self.custom_scenario = scenario_path
        self.output = output
        self.worker = SimulationWorker(output) if live else PlaybackWorker(output)
        self.retiring_workers = []
        self.generation = 0
        self.frame = None
        self.closing = False
        self.map_key = None
        self.agent_items = {}
        root.title("SmartEvac · 简易动态演示")
        root.geometry("1100x790")
        root.minsize(820, 600)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("TLabel", font=("Microsoft YaHei UI", 10))
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(10, 5))
        controls = ttk.Frame(root, padding=(14, 12))
        controls.pack(fill="x")
        selected = next((label for label, filename in SCENARIOS.items()
                         if scenario_path is not None and scenario_path.resolve()
                         == (ROOT / "scenarios/continuous" / filename).resolve()),
                        "自定义场景" if scenario_path else next(iter(SCENARIOS)))
        self.scenario_var = tk.StringVar(value=selected)
        self.policy_var = tk.StringVar(value=next(iter(POLICIES)))
        self.speed_var = tk.StringVar(value="1×")
        self.mode_var = tk.StringVar(value="实时计算" if live else "流畅回放")
        for label, variable, choices, callback, width in (
            ("场景", self.scenario_var, tuple(SCENARIOS), self.select_scenario, 22),
            ("策略", self.policy_var, tuple(POLICIES), self.reset, 22),
            ("模式", self.mode_var, ("流畅回放", "实时计算"), self.reset, 10),
            ("播放速度", self.speed_var, ("0.5×", "1×", "2×", "5×", "10×"), self.change_speed, 7),
        ):
            ttk.Label(controls, text=label).pack(side="left", padx=(0, 6))
            selector = ttk.Combobox(controls, textvariable=variable, values=choices, state="readonly", width=width)
            selector.pack(side="left", padx=(0, 14))
            selector.bind("<<ComboboxSelected>>", callback)
        buttons = ttk.Frame(root, padding=(14, 0, 14, 10))
        buttons.pack(fill="x")
        self.play_button = ttk.Button(buttons, text="开始 / 继续", command=lambda: self.command("play"))
        self.pause_button = ttk.Button(buttons, text="暂停", command=lambda: self.command("pause"))
        self.step_button = ttk.Button(buttons, text="单步", command=lambda: self.command("step"))
        self.reset_button = ttk.Button(buttons, text="重置", command=self.reset)
        for button in (self.play_button, self.pause_button, self.step_button, self.reset_button):
            button.pack(side="left", padx=(0, 8))
        self.status_var = tk.StringVar(value="正在载入场景")
        ttk.Label(buttons, textvariable=self.status_var).pack(side="left", padx=12)
        self.metrics_var = tk.StringVar()
        ttk.Label(root, textvariable=self.metrics_var, padding=(16, 0, 16, 10)).pack(anchor="w")
        self.canvas = tk.Canvas(root, background="#f1f5f9", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=14)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.note_var = tk.StringVar(value="圆点表示实际身体大小，颜色表示目标出口，灰色表示静止人员。仿真时间与电脑计算用时不同。")
        ttk.Label(root, textvariable=self.note_var, wraplength=1040, padding=14).pack(anchor="w")
        self.worker.start()
        self.reset()
        root.after(15, self.poll)

    def command(self, action):
        self.worker.submit(self.generation, action)

    def change_speed(self, event=None):
        self.worker.submit(self.generation, "speed", float(self.speed_var.get().rstrip("×")))

    def select_scenario(self, event=None):
        self.custom_scenario = None
        self.reset()

    def reset(self, event=None):
        scenario = self.custom_scenario or ROOT / "scenarios/continuous" / SCENARIOS[self.scenario_var.get()]
        self.generation += 1
        worker_type = SimulationWorker if self.mode_var.get() == "实时计算" else PlaybackWorker
        if type(self.worker) is not worker_type:
            self.worker.submit(self.generation, "close")
            self.retiring_workers.append(self.worker)
            self.worker = worker_type(self.output)
            self.worker.start()
        self.frame = None
        self.map_key = None
        self.canvas.delete("all")
        self.agent_items.clear()
        self.status_var.set("正在载入场景")
        self.metrics_var.set("")
        self.worker.submit(self.generation, "reset", (scenario, self.config_path, POLICIES[self.policy_var.get()]))
        self.change_speed()

    def poll(self):
        self.retiring_workers = [worker for worker in self.retiring_workers if worker.is_alive()]
        changed = False
        try:
            while True:
                frame = self.worker.frames.get_nowait()
                if frame.generation == self.generation:
                    self.frame = frame
                    changed = True
        except queue.Empty:
            pass
        if self.closing:
            if not self.worker.is_alive() and not self.retiring_workers:
                self.root.destroy()
                return
        elif changed:
            self.update_view()
        self.root.after(15, self.poll)

    def update_view(self):
        frame = self.frame
        if frame.error:
            self.status_var.set("载入或运行失败")
            self.note_var.set(frame.error)
            for button in (self.play_button, self.pause_button, self.step_button):
                button.configure(state="disabled")
            return
        preparing = frame.preparing
        self.play_button.configure(state="disabled" if frame.result or frame.playing else "normal")
        self.pause_button.configure(state="normal" if frame.playing else "disabled")
        self.step_button.configure(state="disabled" if frame.result or frame.playing or preparing else "normal")
        if preparing:
            self.status_var.set("正在生成轨迹" if frame.playing else "点击开始准备轨迹")
            self.note_var.set(f"首次按真实引擎生成轨迹，已计算 {frame.calculated_time_s:.2f}s。"
                              "准备完成后按所选倍速播放，支持暂停准备和关闭取消。")
        snapshot = frame.snapshot
        if snapshot is None:
            return
        labels = {"completed": "全部离场", "timeout": "已超时", "trapped": "存在不可达人员",
                  "stalled": "已停滞", "cancelled": "已取消", "error": "引擎错误"}
        if not preparing:
            self.status_var.set(labels.get(snapshot.status, "运行中" if frame.playing else "已暂停"))
        metrics = frame.result.metrics if frame.result is not None else None
        t95 = f"{metrics.t95_s:.2f}s" if metrics and metrics.t95_s is not None else "—"
        t100 = f"{metrics.t100_s:.2f}s" if metrics and metrics.t100_s is not None else "—"
        self.metrics_var.set(f"仿真时间  {snapshot.time_s:.2f}s     已离场  {snapshot.evacuated_count}"
                             f"     剩余  {len(snapshot.active_positions)}     T95  {t95}     T100  {t100}"
                             f"     {self.mode_var.get()} / {frame.movement_version} / 步长 {frame.dt_s:g}s")
        if frame.result is not None:
            self.note_var.set(f"结果已保存到 {self.worker.output}")
        elif not preparing and self.mode_var.get() == "实时计算":
            self.note_var.set("圆点表示实际身体大小，颜色表示目标出口。倍速受本机计算速度限制。")
        elif not preparing:
            self.note_var.set("回放由当前引擎的逐步轨迹生成，显示在相邻真实时间步之间连续插值。倍速控制播放时钟。")
        self.draw()

    def draw(self):
        if self.frame is None or self.frame.snapshot is None:
            return
        scenario, snapshot = self.frame.scenario, self.frame.snapshot
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        scale = min(max(1, width - 80) / scenario.width_m, max(1, height - 80) / scenario.height_m)
        offset_x = (width - scenario.width_m * scale) / 2
        offset_y = (height - scenario.height_m * scale) / 2
        key = (self.generation, width, height, self.frame.open_exits)
        palette = {exit_.exit_id: COLORS[index % len(COLORS)] for index, exit_ in enumerate(scenario.exits)}
        if key != self.map_key:
            self.canvas.delete("all")
            self.agent_items.clear()
            self.map_key = key
            self.canvas.create_rectangle(offset_x, offset_y, offset_x + scenario.width_m * scale,
                                         offset_y + scenario.height_m * scale, fill="white", outline="#334155", width=2)
            for wall in scenario.walls:
                self.canvas.create_rectangle(offset_x + wall.left_m * scale, offset_y + wall.top_m * scale,
                                             offset_x + wall.right_m * scale, offset_y + wall.bottom_m * scale,
                                             fill="#64748b", outline="")
            for exit_ in scenario.exits:
                if exit_.side in ("top", "bottom"):
                    y = offset_y + (0 if exit_.side == "top" else scenario.height_m * scale)
                    x1, x2 = offset_x + exit_.start_m * scale, offset_x + exit_.end_m * scale
                    coordinates = (x1, y, x2, y)
                    label = ((x1 + x2) / 2, y + (-16 if exit_.side == "top" else 16))
                else:
                    x = offset_x + (0 if exit_.side == "left" else scenario.width_m * scale)
                    y1, y2 = offset_y + exit_.start_m * scale, offset_y + exit_.end_m * scale
                    coordinates = (x, y1, x, y2)
                    label = (x + (-22 if exit_.side == "left" else 22), (y1 + y2) / 2)
                color = palette[exit_.exit_id] if exit_.exit_id in self.frame.open_exits else "#dc2626"
                self.canvas.create_line(*coordinates, fill=color, width=6)
                self.canvas.create_text(*label, text=exit_.exit_id, fill=color, font=("Microsoft YaHei UI", 9))
        active_ids = {position.agent_id for position in snapshot.active_positions}
        stationary_ids = {agent.agent_id for agent in scenario.agents if agent.desired_speed_m_s == 0}
        for agent_id in set(self.agent_items) - active_ids:
            self.canvas.delete(self.agent_items.pop(agent_id))
        for position in snapshot.active_positions:
            x = offset_x + position.x_m * scale
            y = offset_y + position.y_m * scale
            radius = position.radius_m * scale
            color = "#64748b" if position.agent_id in stationary_ids else palette.get(position.target_exit_id, "#94a3b8")
            if position.agent_id not in self.agent_items:
                self.agent_items[position.agent_id] = self.canvas.create_oval(0, 0, 0, 0, outline="white", width=1)
            item = self.agent_items[position.agent_id]
            self.canvas.coords(item, x - radius, y - radius, x + radius, y + radius)
            self.canvas.itemconfigure(item, fill=color)

    def close(self):
        if not self.closing:
            self.closing = True
            self.status_var.set("正在停止并保存结果")
            self.worker.submit(self.generation, "close")
            for worker in self.retiring_workers:
                worker.submit(self.generation, "close")


def main():
    parser = argparse.ArgumentParser(description="SmartEvac 简易动态演示")
    parser.add_argument("--scenario", type=Path)
    parser.add_argument("--config", type=Path, default=ROOT / "scenarios/continuous/demo-config.json")
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/output/dynamic-demo/result.json")
    parser.add_argument("--live", action="store_true", help="直接使用实时计算模式")
    args = parser.parse_args()
    root = tk.Tk()
    app = DemoWindow(root, args.scenario, args.config, args.output, live=args.live)
    try:
        root.mainloop()
    finally:
        for worker in [app.worker, *app.retiring_workers]:
            worker.submit(app.generation, "close")
            worker.join(timeout=3)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
