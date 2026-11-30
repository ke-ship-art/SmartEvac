"""Continuous-only desktop services; never reinterpret grid results as metres."""
import csv
import io
import sys
from pathlib import Path
from html import escape
from dataclasses import asdict, replace
from ..storage.codec import loads, dumps
from ..storage.files import atomic_text
from ..continuous.codec import result_from_dict
from ..core.simulation import canonical_hash


def asset_root():
    return Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[3]


def read_result(path):
    return result_from_dict(loads(Path(path).read_text(encoding='utf-8-sig')))


def paired(results):
    return len(results)==2 and canonical_hash(results[0].scenario)==canonical_hash(results[1].scenario) and canonical_hash(
        replace(results[0].config,exit_policy='nearest',strategy_params=None))==canonical_hash(
        replace(results[1].config,exit_policy='nearest',strategy_params=None))


def report_html(results):
    if not results: raise ValueError('尚无结果')
    def fmt(x): return '未达到' if x is None else f'{x:.2f}'
    rows=[]; lines=[]; provenance=[]
    end=max(r.final_snapshot.time_s for r in results) or 1
    people=max(r.metrics.initial_count for r in results) or 1
    for index,r in enumerate(results):
        m=r.metrics
        values=[r.config.movement_rule_version,r.config.exit_policy,r.status,f'{m.completion_rate:.1%}',m.remaining_count,
                fmt(m.t95_s),fmt(m.t100_s),fmt(m.mean_blocked_wait_s),fmt(m.mean_congestion_switches)]
        rows.append('<tr>'+''.join('<td>'+escape(str(v))+'</td>' for v in values)+'</tr>')
        points=' '.join(f'{45+p.time_s/end*760:.2f},{240-p.evacuated_count/people*200:.2f}' for p in r.series)
        color=['#2463eb','#da6a17'][index%2]
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{points}"/>')
        provenance.append('<h2>'+escape(r.config.exit_policy)+'</h2><pre>'+escape(dumps({
            'run_id':r.run_id,'config':r.config,'input_hash':r.input_hash,'logical_digest':r.logical_digest,
            'source_hash':r.source_hash,'dependencies':r.dependency_versions,'events':r.event_log,
            'metrics':m,'initial_targets':r.initial_targets}))+'</pre>')
    label='同场景及相同非策略配置的结果对照，单次运行不能代表统计显著性。' if paired(results) else '独立运行展示，未确认满足配对条件。'
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>SafeFlow 连续模型报告</title>
<style>body{{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1200px;margin:40px auto;padding:20px;color:#17243b}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ccd6e4;padding:9px}}th{{background:#edf2fa}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6fa;padding:16px}}svg{{width:100%}}</style>
<h1>SafeFlow 连续模型报告</h1><p>{label}</p><p>米制连续空间与 CFSM-v2 组合模型。策略收益可能同时来自初始分配和在线改道，不能解释为仅错峰的收益。与格网结果不能直接合并比较。未作实测人群标定，不用于建筑安全认证。</p>
<table><tr><th>模型</th><th>策略</th><th>终态</th><th>完成率</th><th>剩余</th><th>T95 秒</th><th>T100 秒</th><th>等待 秒</th><th>平均主动改道</th></tr>{''.join(rows)}</table>
<h2>累计离场曲线</h2><svg viewBox="0 0 860 290"><path d="M45 40V240H820" fill="none" stroke="#53657e"/>{''.join(lines)}<text x="45" y="270">0 秒</text><text x="710" y="270">{end:.2f} 秒</text></svg>
{''.join(provenance)}<h2>诊断限制</h2><p>距离下界忽略障碍，不等于最短可行路径。区域进出由采样成员差计算，可能漏计采样间穿越。原始诊断中的接受与拒绝决策均应保留；仅有结果文件时不伪造缺失决策日志。</p></html>'''


def export_result(parent,result,diagnostics=None):
    import shutil
    root=Path(parent)/('continuous_'+result.run_id)
    if root.exists(): raise FileExistsError('同一结果已存在，请选择另一目录')
    root.mkdir(parents=True)
    for name,value in [('result.json',result),('scenario.json',result.scenario),('config.json',result.config),('metrics.json',result.metrics)]:
        atomic_text(root/name,dumps(value))
    s=io.StringIO(newline=''); w=csv.writer(s); w.writerow(['time_s','evacuated','remaining'])
    w.writerows((p.time_s,p.evacuated_count,p.remaining_count) for p in result.series)
    atomic_text(root/'series.csv',s.getvalue())
    atomic_text(root/'report.html',report_html([result]))
    if diagnostics and Path(diagnostics).is_dir():
        shutil.copytree(diagnostics,root/'diagnostics')
    atomic_text(root/'manifest.json',dumps({'schema_version':result.schema_version,'run_id':result.run_id,
        'input_hash':result.input_hash,'source_hash':result.source_hash,'logical_digest':result.logical_digest,
        'full_diagnostics_included':bool(diagnostics),'files':sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file())}))
    return root
