"""Run provenance, comparisons and export for the continuous workbench."""
import csv
import errno
import hashlib
import io
import math
import re
import sys
from dataclasses import asdict, dataclass
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from ..continuous.codec import result_from_dict
from ..continuous.engine import input_payload
from ..continuous.models import ContinuousResult
from ..core.simulation import canonical_hash
from ..storage.codec import dumps, loads
from ..storage.files import atomic_text

POLICY_NAMES = {'nearest': 'A · 最近出口', 'B-v1': 'B-v1 · 均衡分配', 'B-v2': 'B-v2 · 动态拥堵'}
POLICY_TOOLTIPS = {
    'nearest': '始终前往路径最短的开放出口，仅在目标出口关闭或不可达时被动重选。',
    'B-v1': '初始按最短路分配，仿真中按各出口分配人数与通行率估算排队等待并周期均衡改道。',
    'B-v2': '初始按通行能力均衡分配，并分批结合排队预计完成时间、冷却期与窄道约束动态改道。',
}
POLICY_COLORS = {'nearest': '#245dc1', 'B-v1': '#784bb1', 'B-v2': '#b85413'}
RESEARCH_COLORS = {'capacity': '#126e67', 'capacity-safe': '#985025', 'C1': '#315491',
                   'C1-natural': '#854582', 'C2': '#176b42', 'C3': '#6a581c'}
TERMINAL_NAMES = {'completed': '全部离场', 'trapped': '无法到达出口', 'stalled': '停滞',
                  'timeout': '超时', 'cancelled': '已取消', 'error': '仿真异常'}
DIAGNOSTIC_TABLES = {
    'assignment_series': '出口分配', 'switch_events': '改道决策', 'agent_summary': '人员汇总',
    'exit_diagnostics': '出口记录', 'region_diagnostics': '区域记录',
}
DIAGNOSTIC_COLUMN_LABELS = {
    'step': '仿真步',
    'time_s': '时间（秒）',
    'phase': '采样阶段',
    'exit_id': '出口',
    'assigned': '分配人数',
    'unassigned': '未分配人数',
    'remaining': '场内剩余人数',
    'agent_id': '人员编号',
    'old_target': '原目标出口',
    'candidate': '候选出口',
    'current_cost_s': '原总代价（秒）',
    'candidate_cost_s': '候选总代价（秒）',
    'current_walk_s': '原步行用时（秒）',
    'candidate_walk_s': '候选步行用时（秒）',
    'current_weighted_wait_s': '原加权等待（秒）',
    'candidate_weighted_wait_s': '候选加权等待（秒）',
    'absolute_threshold_s': '绝对改善阈值（秒）',
    'relative_threshold_s': '相对改善阈值（秒）',
    'accepted': '是否改道',
    'reason': '判定依据',
    'initial_exit_id': '初始出口',
    'departed_exit_id': '离场出口',
    'distance_lower_bound_m': '最短理论距离（米）',
    'walked_distance_m': '实际步行距离（米）',
    'congestion_switches': '主动改道次数',
    'forced_reselections': '强制换路次数',
    'blocked_wait_s': '受阻等待（秒）',
    'near_count': '近门人数',
    'recently_blocked_count': '近期受阻人数',
    'departures_last_second': '近 1 秒离场人数',
    'open': '出口状态',
    'region': '统计区域',
    'population': '区域人数',
    'opposing_direction_pairs_within_2m': '2 米内对向冲突对',
    'area_m2': '可通行面积（m²）',
    'density_per_m2': '区域密度（人/m²）',
    'entries_since_sample': '周期内进入人数',
    'departures_since_sample': '周期内离开人数',
}
DIAGNOSTIC_VALUE_LABELS = {
    'phase': {
        'step_end': '步末采样',
        'terminal': '终态采样',
    },
    'accepted': {
        'True': '接受',
        'true': '接受',
        '1': '接受',
        'False': '拒绝',
        'false': '拒绝',
        '0': '拒绝',
    },
    'reason': {
        'threshold': '未达改善阈值',
        'cooldown': '处于冷却期',
        'switch_budget': '达到改道上限',
        'passage_commitment': '窄道锁定禁折返',
        'congestion': '拥堵改道',
        'closure': '出口关闭换路',
        'unreachable': '路径不可达',
        'initial': '初始分配',
    },
    'open': {
        'True': '开放',
        'true': '开放',
        '1': '开放',
        'False': '已关闭',
        'false': '已关闭',
        '0': '已关闭',
    },
    'region': {
        'whole_domain': '全场区域',
    },
}


@dataclass
class RunRecord:
    result: ContinuousResult
    source: str
    path: Path
    diagnostics: Path | None = None
    saving: bool = False
    save_error: str = ''
    diagnostics_error: str = ''
    trajectory: object = None
    recorded_run_id: str | None = None
    trace_checked: bool = False
    final_opened: tuple[str, ...] | None = None
    saved_copy: Path | None = None
    opened_path: Path | None = None
    trajectory_path: Path | None = None
    has_trajectory: bool = False
    replay_start_s: float | None = None
    replay_error: str = ''
    trajectory_error: str = ''


@dataclass(frozen=True)
class HistoryImport:
    result: ContinuousResult
    path: Path
    final_opened: tuple[str, ...]
    diagnostics: Path | None
    trajectory: object = None
    start_time_s: float | None = None
    replay_error: str = ''


COMPARISON_REPLAY_FILE = 'comparison.json'
COMPARISON_REPLAY_KIND = 'safeflow-continuous-comparison'


def asset_root():
    return Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[3]


def read_result(path):
    result = result_from_dict(loads(Path(path).read_text(encoding='utf-8-sig')))
    validate_run_id(result.run_id)
    return result


def read_local_trajectory(output, result):
    from demo_trajectory import load_trajectory, trajectory_key

    key = trajectory_key(result.scenario, result.config)
    for folder in (asset_root()/'scenarios/continuous/playback'/key, output/'cache'/key):
        trace = load_trajectory(folder, result.scenario, result.config)
        if trace and trace.result.logical_digest == result.logical_digest:
            trace.result = result
            return trace


def read_history_package(path, output, known_runs=(), *, progress=None):
    """Read and verify evidence before the Qt view adopts any of it."""
    from demo_trajectory import load_portable_trajectory

    path = Path(path).resolve()

    def read_run(result_path, result, label=''):
        validate_run_id(result.run_id)
        trace = bookmark = None
        replay_error = ''
        if progress:
            progress(label + '校验并读取回放轨迹')
        try:
            attached = load_portable_trajectory(result_path.parent, result)
        except ValueError as exc:
            replay_error = str(exc)
        else:
            if attached is not None:
                trace, bookmark = attached
            elif result.run_id not in known_runs:
                if progress:
                    progress(label + '查找本机匹配轨迹')
                trace = read_local_trajectory(output, result)
        if progress:
            progress(label + '校验诊断归属')
        diagnostics = None
        for directory in (result_path.parent/'diagnostics', result_path.parent/('diagnostics_'+result.run_id)):
            try:
                checked_diagnostics(directory, result)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            diagnostics = directory
            break
        return HistoryImport(result, result_path, final_open_exits(result), diagnostics, trace, bookmark, replay_error)

    data = loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or data.get('kind') != COMPARISON_REPLAY_KIND:
        return (read_run(path, result_from_dict(data)),), None
    run_ids, shared_time = data.get('run_ids'), data.get('time_s')
    if (data.get('schema_version') != 1 or not isinstance(run_ids, list) or len(run_ids) != 2
            or not all(isinstance(run_id, str) for run_id in run_ids)
            or type(shared_time) not in (float, int) or not math.isfinite(shared_time) or shared_time < 0):
        raise ValueError('对照回放包清单无效或版本不受支持')
    entries = []
    for index, run_id in enumerate(run_ids, 1):
        validate_run_id(run_id)
        result_path = path.parent/f'continuous_{run_id}_replay'/'result.json'
        result = read_result(result_path)
        if result.run_id != run_id:
            raise ValueError(f'对照包第 {index} 份结果与清单不匹配')
        entry = read_run(result_path, result, f'{index}/2 · ')
        if entry.start_time_s is None or entry.start_time_s != shared_time:
            raise ValueError(f'对照包第 {index} 份回放无效或保存时刻不一致 · {entry.replay_error or result_path}')
        entries.append(entry)
    issues = comparison_issues(tuple(entry.result for entry in entries))
    if issues:
        raise ValueError('无法打开对照回放包 · ' + '、'.join(issues))
    return tuple(entries), shared_time


def validate_run_id(run_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', run_id):
        raise ValueError('运行 ID 无法用于文件名')


def policy_name(policy):
    return POLICY_NAMES.get(policy, policy)


def policy_color(policy):
    return POLICY_COLORS.get(policy, RESEARCH_COLORS.get(policy, '#475569'))


def diagnostic_column_label(col):
    return DIAGNOSTIC_COLUMN_LABELS.get(col, col)


def diagnostic_cell_text(col, value):
    if value is None or value == '':
        return '—'
    text = str(value)
    mapping = DIAGNOSTIC_VALUE_LABELS.get(col)
    if mapping is None:
        return text
    return mapping.get(text, mapping.get(text.lower(), text))


def comparison_summary(results):
    if len(results) != 2:
        return ''
    a, b = results
    a_name, b_name = (policy_name(r.config.exit_policy).split(' · ')[0] for r in results)
    first, second = (r.metrics.t100_s for r in results)
    def time_label(value):
        return '未达到' if value is None else f'{value:.2f} 秒'
    summary = f'T100  {a_name} {time_label(first)}  ·  {b_name} {time_label(second)}'
    if first is None or second is None:
        return summary
    delta = round(second - first, 2)
    if delta:
        return f'{summary}  ·  {b_name} {"快" if delta < 0 else "慢"} {abs(delta):.2f} 秒'
    return summary + '  ·  两者用时相同'


def completion_text(evacuated, total):
    if evacuated == total and total:
        return '100%'
    percent = min(99.9, 100 * evacuated / max(1, total))
    return f'{percent:.1f}%'


def number(value):
    return '未达到' if value is None else f'{value:.2f}'


def comparison_issues(results):
    if len(results) != 2:
        return ['需要两份运行结果']
    a, b = results
    if a.run_id == b.run_id or a.logical_digest == b.logical_digest:
        return ['重复的运行结果']
    issues = []
    first, second = a.scenario, b.scenario
    for label, fields in (
        ('场景或几何', ('scenario_id', 'schema_version', 'source_grid_cell_size_m', 'width_m', 'height_m', 'walls', 'exits')),
        ('初始人群', ('agents',)),
        ('出口事件', ('events',)),
    ):
        if any(canonical_hash(getattr(first, f)) != canonical_hash(getattr(second, f)) for f in fields):
            issues.append(label)
    if (a.program_version != b.program_version or
            a.config.movement_rule_version != b.config.movement_rule_version or a.config.backend != b.config.backend or
            dict(a.dependency_versions) != dict(b.dependency_versions)):
        issues.append('模型版本或数值环境')
    ignored = {'movement_rule_version', 'backend', 'exit_policy', 'strategy_params'}
    changed = [key for key, value in asdict(a.config).items() if key not in ignored and value != getattr(b.config, key)]
    if changed:
        issues.append('非策略配置（' + '、'.join(changed) + '）')
    if a.config.exit_policy == b.config.exit_policy:
        issues.append('策略相同')
    if any(r.status in ('cancelled', 'error') for r in results):
        issues.append('含取消或异常中止的运行')
    return issues


def paired(results):
    return not comparison_issues(results)


def mobile_completion(result):
    mobile = {a.agent_id for a in result.scenario.agents if a.desired_speed_m_s > 0}
    if len(mobile) == result.metrics.initial_count:
        return None
    return sum(e.agent_id in mobile for e in result.exit_events), len(mobile)


def initial_difference(results):
    a, b = results
    if not a.initial_targets or not b.initial_targets:
        return None
    targets = dict(b.initial_targets)
    return sum(target != targets.get(person) for person, target in a.initial_targets)


def final_open_exits(result):
    if result.schema_version == '2.2':
        return result.final_snapshot.open_exit_ids
    events = {e.event_id: e for e in result.scenario.events}
    opened = {e.exit_id for e in result.scenario.exits}
    for record in sorted((r for r in result.event_log if r.actual_time_s is not None),
                         key=lambda r: (r.actual_time_s, r.requested_time_s, r.event_id)):
        event = events.get(record.event_id)
        if event is None:
            raise ValueError(f'历史事件缺少场景定义：{record.event_id}')
        if event.action == 'open':
            opened.add(event.exit_id)
        else:
            opened.discard(event.exit_id)
    return tuple(sorted(opened))


def write_diagnostics_manifest(directory, result):
    directory = Path(directory)
    files = {f'{name}.csv': hashlib.sha256((directory / f'{name}.csv').read_bytes()).hexdigest()
             for name in DIAGNOSTIC_TABLES}
    atomic_text(directory / 'manifest.json', dumps({
        'schema_version': 1, 'run_id': result.run_id, 'input_hash': result.input_hash,
        'logical_digest': result.logical_digest, 'files': files,
    }))


def checked_diagnostics(directory, result):
    """Return the exact validated bytes, so export never copies unchecked files."""
    directory = Path(directory)
    path = directory / 'manifest.json'
    try:
        manifest = path.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError('诊断目录缺少运行清单') from exc
    data = loads(manifest.decode('utf-8-sig'))
    if (not isinstance(data, dict) or data.get('schema_version') != 1 or
            any(data.get(key) != getattr(result, key) for key in ('run_id', 'input_hash', 'logical_digest'))):
        raise ValueError('诊断清单与所选运行不匹配')
    checksums = data.get('files')
    if not isinstance(checksums, dict) or set(checksums) != {f'{name}.csv' for name in DIAGNOSTIC_TABLES}:
        raise ValueError('诊断清单缺少必需的 CSV')
    checked = {'manifest.json': manifest}
    for name, checksum in checksums.items():
        file = directory / name
        if file.is_symlink() or not file.is_file():
            raise ValueError(f'诊断文件缺失或无效：{name}')
        payload = file.read_bytes()
        if hashlib.sha256(payload).hexdigest() != checksum:
            raise ValueError(f'诊断文件校验失败：{name}')
        checked[name] = payload
    return checked


def report_html(results, sources=None):
    if not results:
        raise ValueError('尚无结果')
    issues = comparison_issues(results) if len(results) > 1 else []
    if issues:
        raise ValueError('无法对照：' + '、'.join(issues))
    sources = sources or {}
    rows, lines, legends, provenance = [], [], [], []
    end = max(r.final_snapshot.time_s for r in results) or 1
    people = max(r.metrics.initial_count for r in results)
    for r in results:
        m = r.metrics
        policy = policy_name(r.config.exit_policy)
        source = sources.get(r.run_id, '结果文件')
        mobile = mobile_completion(r)
        values = (r.scenario.name, policy, source, TERMINAL_NAMES[r.status],
                  f'{m.evacuated_count} / {m.initial_count} · {completion_text(m.evacuated_count, m.initial_count)}',
                  f'{mobile[0]} / {mobile[1]}' if mobile else '—', m.remaining_count, number(m.t95_s),
                  number(m.t100_s), number(m.mean_blocked_wait_s), number(m.mean_congestion_switches),
                  sum(a.forced_reselections for a in r.agent_summaries) if r.agent_summaries else '—')
        rows.append('<tr>' + ''.join('<td>' + escape(str(v)) + '</td>' for v in values) + '</tr>')
        points = ' '.join(f'{56+p.time_s/end*760:.2f},{240-p.evacuated_count/people*200:.2f}' for p in r.series)
        color = policy_color(r.config.exit_policy)
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" points="{points}"/>')
        legends.append(f'<span style="color:{color}">━ {escape(policy)}</span>')
        provenance.append('<details><summary>' + escape(policy) + ' · 运行详情</summary><pre>' + escape(dumps({
            'run_id': r.run_id, 'scenario': r.scenario.name, 'source': source, 'config': r.config,
            'input_hash': r.input_hash, 'logical_digest': r.logical_digest, 'source_hash': r.source_hash,
            'dependencies': r.dependency_versions, 'events': r.event_log, 'metrics': m,
            'initial_targets': r.initial_targets})) + '</pre></details>')
    ticks = []
    for count in sorted({round(people * i / 4) for i in range(5)}):
        y = 240 - count / people * 200
        ticks.append(f'<path d="M56 {y}H816" stroke="#d6e1ef"/><text x="50" y="{y+4}" text-anchor="end">{count}</text>')
    for i in range(5):
        x = 56 + i * 190
        ticks.append(f'<text x="{x}" y="260" text-anchor="middle">{end*i/4:.2f}</text>')
    label = '同输入，可比较。该对照记录单次配对。' if len(results) == 2 else '单次运行'
    difference = initial_difference(results) if len(results) == 2 else None
    attribution = f'<p>初始目标不同 {difference} 人。主动改道与出口失效后的强制换路分别统计。</p>' if difference is not None else ''
    title = escape(results[0].scenario.name)
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{title} · SafeFlow 报告</title>
<style>body{{font:15px/1.65 "Microsoft YaHei",sans-serif;max-width:1260px;margin:30px auto;padding:20px;color:#17243b}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ccd6e4;padding:8px}}th{{background:#edf2fa}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6fa;padding:16px}}svg{{width:100%;max-width:950px}}
.legend{{display:flex;gap:24px}}summary{{cursor:pointer}}</style>
<h1>{title} · 疏散结果</h1><p>{label}</p>
<table><tr><th>场景</th><th>策略</th><th>来源</th><th>终态</th><th>全员完成率</th><th>可移动人员</th><th>剩余</th>
<th>T95 秒</th><th>T100 秒</th><th>平均等待 秒</th><th>平均主动改道</th><th>强制换路</th></tr>{''.join(rows)}</table>
{attribution}<h2>累计离场曲线</h2><div class="legend">{''.join(legends)}</div>
<svg role="img" aria-label="累计离场人数随时间变化" viewBox="0 0 860 295">{''.join(ticks)}
<path d="M56 40V240H816" fill="none" stroke="#53657e"/>{''.join(lines)}
<text x="56" y="22">离场人数</text><text x="436" y="285" text-anchor="middle">仿真时间（秒）</text></svg>
<h2>结果证据</h2>{''.join(provenance)}
<p>策略收益可能同时来自初始分配和在线改道。连续模型以米为单位，尚未使用真实人群数据标定。</p></html>'''


def export_result(parent, result, diagnostics=None, *, source='结果文件', recorded_run_id=None, result_only=False,
                  trajectory=None, start_time_s=None, progress=None):
    validate_run_id(result.run_id)
    if result_only and (diagnostics is not None or trajectory is not None):
        raise ValueError('仅结果包不包含诊断或回放轨迹')
    if progress:
        progress('校验诊断并写入结果')
    evidence = checked_diagnostics(diagnostics, result) if diagnostics else {}
    parent = Path(parent)
    suffix = '_result_only' if result_only else '_replay' if trajectory is not None else ''
    root = parent / ('continuous_' + result.run_id + suffix)
    if root.exists():
        raise FileExistsError('同一结果包已存在，请选择其他目录')
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.safeflow-export-', dir=parent) as temporary:
        staging = Path(temporary) / 'bundle'
        staging.mkdir()
        for name, value in [('result.json', result), ('scenario.json', result.scenario), ('config.json', result.config),
                            ('metrics.json', result.metrics), ('event_log.json', result.event_log)]:
            atomic_text(staging / name, dumps(value))
        series = io.StringIO(newline='')
        writer = csv.writer(series)
        writer.writerow(['time_s', 'evacuated', 'remaining'])
        writer.writerows((p.time_s, p.evacuated_count, p.remaining_count) for p in result.series)
        atomic_text(staging / 'series.csv', series.getvalue())
        atomic_text(staging / 'report.html', report_html([result], {result.run_id: source}))
        if evidence:
            directory = staging / 'diagnostics'
            directory.mkdir()
            for name, payload in evidence.items():
                (directory / name).write_bytes(payload)
        replay = None
        if trajectory is not None:
            if progress:
                progress('压缩并校验回放轨迹')
            replay = trajectory.write_portable(staging, result, trajectory.duration if start_time_s is None else start_time_s)
        manifest = {
            'schema_version': result.schema_version, 'run_id': result.run_id, 'input_hash': result.input_hash,
            'source_hash': result.source_hash, 'logical_digest': result.logical_digest, 'source': source,
            'recorded_run_id': recorded_run_id, 'result_only': result_only, 'full_diagnostics_included': bool(evidence),
            'files': sorted(p.relative_to(staging).as_posix() for p in staging.rglob('*') if p.is_file()),
        }
        if replay is not None:
            manifest['replay'] = replay
        atomic_text(staging / 'manifest.json', dumps(manifest))
        staging.rename(root)
    return root


def comparison_end_time(results):
    return min(result.step_index * result.config.dt_s for result in results)


def export_comparison_replay(parent, runs, time_s, *, progress=None):
    """Publish both standalone results and a shared cursor in one directory."""
    results = tuple(result for result, _ in runs)
    issues = comparison_issues(results)
    if issues:
        raise ValueError('无法导出对照回放 · ' + '、'.join(issues))
    if not 0 <= time_s <= comparison_end_time(results):
        raise ValueError('请将时间轴移至两份轨迹都覆盖的时刻')
    run_ids = [result.run_id for result in results]
    for run_id in run_ids:
        validate_run_id(run_id)
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    # Both full IDs remain in the manifest. Keep nested bundle paths short
    # enough for Windows environments with the traditional path limit.
    pair_id = canonical_hash(sorted(run_ids))[:16]
    name = f'comparison_{pair_id}_{time_s:.2f}s'
    with TemporaryDirectory(prefix='.safeflow-compare-', dir=parent) as temporary:
        staging = Path(temporary)/'bundle'
        for index, (result, options) in enumerate(runs, 1):
            if options['trajectory'] is None:
                raise ValueError('两份结果均需有可用的轨迹')

            def report_stage(stage):
                if progress:
                    progress(f'{index}/2 · {stage}')

            export_result(staging, result, **options, start_time_s=time_s, progress=report_stage)
        manifest = {'kind': COMPARISON_REPLAY_KIND, 'schema_version': 1, 'run_ids': run_ids, 'time_s': time_s}
        atomic_text(staging/COMPARISON_REPLAY_FILE, dumps(manifest))
        index = 1
        while True:
            root = parent/(name if index == 1 else f'{name}_{index}')
            if not root.exists():
                try:
                    staging.rename(root)
                except OSError as exc:
                    if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                        raise
                else:
                    return root
            index += 1
