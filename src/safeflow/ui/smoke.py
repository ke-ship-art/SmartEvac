"""Exercise source or frozen desktop through the real event loop."""
import json
import platform
from pathlib import Path
from PySide6.QtCore import QTimer, qVersion, QObject, Slot
from PySide6.QtWidgets import QApplication
from .main_window import MainWindow
from ..storage.files import export_bundle, atomic_text
from ..reporting.html import render_report, paired_compatible


def main(folder):
    output = Path(folder)
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.thread.finished.connect(app.quit)
    window.show()
    done = False
    motions = {}
    preset_checks = []

    class MotionAudit(QObject):
        @Slot(object)
        def observe(self, snapshot):
            positions = tuple((a.agent_id,a.x,a.y) for a in snapshot.active_positions)
            frames = motions.setdefault(snapshot.run_id, set())
            frames.add(positions)
            if len(frames) == 5:
                window.grab().save(str(output/f'moving-{len(motions)}.png'))

    audit = MotionAudit(window)
    window.worker.snapshot.connect(audit.observe)

    def finish():
        nonlocal done
        if done: return
        done = True
        try:
            assert len(window.results) == 2 and paired_compatible(window.results)
            assert len(motions) == 2 and all(len(frames)>4 for frames in motions.values())
            for result in window.results:
                assert result.status == 'completed'
                export_bundle(output, result, window.calibrations)
            atomic_text(output/'comparison.html', render_report(window.results))
            window.heat.setChecked(True)
            window.grab().save(str(output/'results.png'))
            atomic_text(output/'smoke.json', json.dumps({
                'passed': True, 'python':platform.python_version(), 'qt':qVersion(),
                'strategies':[r.config.strategy for r in window.results],
                'remaining':[r.metrics.remaining_count for r in window.results],
                'digests':[r.logical_digest for r in window.results],
                'distinct_position_frames':[len(frames) for frames in motions.values()],
                'preset_checks': preset_checks,
            }, indent=2))
        except Exception as exc:
            atomic_text(output/'smoke.json', json.dumps({'passed':False,'error':str(exc)}))
        window.dirty = False
        window.close()

    def begin():
        layouts = set()
        for index,expected in [(1,'auditorium'),(2,'bottleneck-1'),(3,'room'),(0,'classroom')]:
            window.presets.setCurrentIndex(index)
            assert window.scene_data.scenario_id == expected
            assert window.view.map_item.scene_data == window.scene_data
            layouts.add(window.scene_data.grid)
            preset_checks.append(expected)
            window.grab().save(str(output/f'preset-{expected}.png'))
        assert len(layouts) == 4
        window.grab().save(str(output/'editor.png'))
        window.speed.setCurrentText('30×')  # Bounded automated check.
        window.compare()

    window.worker.comparison.connect(lambda _:QTimer.singleShot(100, window, finish))
    window.worker.failed.connect(lambda _:QTimer.singleShot(0, window, finish))
    QTimer.singleShot(100, window, begin)
    QTimer.singleShot(30000, window, finish)
    app.exec()
    return 0 if json.loads((output/'smoke.json').read_text())['passed'] else 1
