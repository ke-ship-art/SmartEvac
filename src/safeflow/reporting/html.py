"""Self-contained, escaped HTML with vector charts and model provenance."""
from html import escape
from ..core.simulation import canonical_hash
from ..storage.codec import dumps

STATUS = {'completed': '完成', 'timeout': '超时', 'stalled': '停滞',
          'trapped': '不可达', 'cancelled': '已取消', 'error': '错误'}


def number(value):
    return '未达到' if value is None else f'{value:.2f}'


def paired_compatible(results):
    return len(results) == 2 and canonical_hash(results[0].scenario) == canonical_hash(results[1].scenario) and canonical_hash(
        {**vars_config(results[0]), 'strategy': '', 'strategy_params': {}}
    ) == canonical_hash({**vars_config(results[1]), 'strategy': '', 'strategy_params': {}}) and {r.config.strategy for r in results} == {'A', 'B'}


def vars_config(result):
    from ..storage.models import to_dict
    return to_dict(result.config)


def render_report(results):
    if not results:
        raise ValueError('没有可导出的结果')
    colors = ['#2463eb', '#da6a17']
    rows, curves, details = [], [], []
    max_t = max(r.final_snapshot.time_s for r in results) or 1
    max_n = max(len(r.scenario.agents) for r in results) or 1
    for i, r in enumerate(results):
        m, c = r.metrics, r.config
        rows.append('<tr>' + ''.join(f'<td>{escape(str(v))}</td>' for v in [
            c.strategy, STATUS.get(r.status, r.status), m.initial_count, m.evacuated_count,
            m.remaining_count, f'{m.completion_rate:.1%}', number(m.t95_s), number(m.t100_s),
            number(m.mean_blocked_wait_s), number(m.max_local_density_per_m2)]) + '</tr>')
        points = ' '.join(f'{50+p.time_s/max_t*780:.2f},{260-p.evacuated_count/max_n*220:.2f}' for p in r.series)
        curves.append(f'<polyline fill="none" stroke="{colors[i % 2]}" stroke-width="2" points="{points}"/><text x="{65+i*180}" y="25" fill="{colors[i % 2]}">策略 {escape(c.strategy)}</text>')
        details.append(f'<h2>策略 {escape(c.strategy)} 运行依据</h2><pre>{escape(str({"run_id":r.run_id,"scenario":r.scenario.name,"dt_s":c.dt_s,"max_steps":c.max_steps,"motion_seed":c.motion_seed,"rule":c.movement_rule_version,"program":r.program_version,"input_hash":r.input_hash,"logical_digest":r.logical_digest,"reason":r.termination_reason}))}</pre><details><summary>完整配置和指标</summary><pre>{escape(dumps({"config":c,"metrics":m,"events":r.event_log}))}</pre></details>')
    comparison = ('两次运行使用同一场景、初始人员表和非策略运动配置。单次配对不能代替重复实验。'
                  if paired_compatible(results) else '本报告展示独立运行结果；未确认满足 A/B 配对条件，不作策略优劣判断。')
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>SafeFlow 疏散仿真报告</title>
<style>body{{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1100px;margin:48px auto;padding:0 24px;color:#17243b}}h1,h2{{color:#17243b}}table{{border-collapse:collapse;width:100%}}td,th{{padding:9px;border:1px solid #d8e0eb;text-align:center}}th{{background:#edf2fa}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6fa;padding:16px}}svg{{width:100%;height:auto}}.note{{padding:16px;background:#fff6dd}}@media print{{details{{display:block}}}}</style>
<h1>SafeFlow 疏散仿真报告</h1><p>{escape(comparison)}</p>
<p class="note">用于教学演示与算法比较。二维单格占用、四邻域、保守同步移动；不允许进入步初已占用的格子。未作现实人群标定，不用于消防合规或建筑安全认证。未达到的时间指标不以超时上限替代。</p>
<table><tr><th>策略</th><th>终态</th><th>初始人数</th><th>已离场</th><th>剩余</th><th>完成率</th><th>T95 秒</th><th>T100 秒</th><th>平均等待 秒</th><th>最大局部密度 人/m²</th></tr>{''.join(rows)}</table>
<h2>累计离场曲线</h2><svg viewBox="0 0 880 310" role="img" aria-label="累计离场人数随仿真时间的变化"><path d="M50 40V260H840" fill="none" stroke="#8795ab"/>{''.join(curves)}<text x="50" y="285">0 秒</text><text x="720" y="285">{max_t:.2f} 秒</text><text x="5" y="45">{max_n} 人</text></svg>
{''.join(details)}<h2>指标口径</h2><p>T95 为 ceil(0.95×初始人数) 离场的最早时刻；T100 仅在全部离场时有值。密度采用引擎配置的局部窗口和采样间隔。流量为时间窗口内离场人数除以窗口秒数。完成率与剩余人数须先于时间指标解释。</p></html>'''
