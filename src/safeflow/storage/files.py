"""Transactional desktop file services. Parsing never changes the open scene."""
import csv
import io
import os
import re
import tempfile
from pathlib import Path

from .codec import dumps, loads, scenario_from_dict, result_from_dict
from .validation import validate_scenario


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix='.safeflow-', dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def load_scenario(path):
    scene = scenario_from_dict(loads(Path(path).read_text(encoding='utf-8-sig')))
    validate_scenario(scene).require_valid()
    return scene


def save_scenario(path, scene):
    validate_scenario(scene).require_valid()
    atomic_text(path, dumps(scene))


def load_result(path):
    return result_from_dict(loads(Path(path).read_text(encoding='utf-8-sig')))


def save_result(path, result):
    atomic_text(path, dumps(result))


def export_bundle(folder, result, calibrations=None):
    """A new run subdirectory avoids overwriting unrelated user files."""
    from ..reporting.html import render_report
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', result.run_id):
        raise ValueError('运行 ID 无法用于目录名')
    base = Path(folder).resolve()
    root = (base / ('run_' + result.run_id)).resolve()
    if not root.is_relative_to(base) or root == base:
        raise ValueError('运行结果包路径越界')
    if root.exists():
        raise FileExistsError('该运行结果包已存在，请选择其他目录')
    root.mkdir(parents=True)
    # Manifest is written last, so incomplete exports have no completion marker.
    for name, value in [('result.json', result), ('scenario.json', result.scenario),
                        ('config.json', result.config), ('metrics.json', result.metrics),
                        ('event_log.json', result.event_log)]:
        atomic_text(root / name, dumps(value))
    text = io.StringIO(newline='')
    writer = csv.writer(text)
    exits = [e.exit_id for e in result.scenario.exits]
    writer.writerow(['step', 'time_s', 'evacuated', 'remaining', *exits])
    for p in result.series:
        counts = dict(p.exit_counts)
        writer.writerow([p.step_index, p.time_s, p.evacuated_count, p.remaining_count,
                         *(counts.get(e, 0) for e in exits)])
    atomic_text(root / 'series.csv', text.getvalue())
    text = io.StringIO(newline='')
    writer = csv.writer(text)
    writer.writerow(['agent_id', 'exit_id', 'step', 'time_s'])
    writer.writerows((e.agent_id, e.exit_id, e.step_index, e.time_s) for e in result.exit_events)
    atomic_text(root / 'exit_events.csv', text.getvalue())
    atomic_text(root / 'report.html', render_report([result]))
    if calibrations:
        atomic_text(root / 'calibrations.json', dumps(calibrations))
    atomic_text(root / 'manifest.json', dumps({
        'schema_version': '1.0', 'run_id': result.run_id, 'status': result.status,
        'input_hash': result.input_hash, 'logical_digest': result.logical_digest,
        'files': sorted(p.name for p in root.iterdir()) + ['manifest.json'],
    }))
    return root
