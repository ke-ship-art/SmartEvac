# 成员 A 与成员 B 接口契约

连续引擎的米制接口、策略修订、诊断 CSV 和 2.1 结果交接见[当前引擎交付说明](engine-delivery.md)。下文记录格网协议 1.0 的兼容接口。

协议版本 1.0，运动规则 conservative-v1，程序版本 0.1.0。

## 数据交接

公共类型定义在 `safeflow.storage.models`，均为 frozen dataclass。数组使用 tuple，快照不持有引擎内的可变数组。JSON 使用 UTF-8，数值必须有限，重复字段、未知字段和未知协议版本会被拒绝。

| 对象 | 字段与约定 |
| --- | --- |
| Scenario | schema_version、scenario_id、name、width、height、cell_size_m、grid、exits、agents、events、generation_seed |
| grid | 行优先二维数组，grid[y][x]，FREE=0、WALL=1、EXIT=2 |
| Exit | exit_id 字符串、cells 坐标对数组，每对顺序为 x、y |
| AgentInit | agent_id 字符串、x、y、speed_m_s、reaction_steps |
| ExitCloseEvent | event_id、exit_id、requested_step，步号从 0 开始 |
| SimulationConfig | dt_s、max_steps、strategy、motion_seed、strategy_params、metrics_config、stall_config、movement_rule_version、allow_zero_speed |
| Snapshot | run_id、step_index、time_s、active_positions、target_exit_ids、evacuated_count、exit_counts、status、density |
| ActivePosition | agent_id、x、y |
| RunResult | 冻结输入、版本、输入哈希、逻辑摘要、终止原因、指标、series、flows、exit_events、event_log、target_changes、final_snapshot、heatmap、output_files |

`target_exit_ids` 是人员 id 与目标出口 id 的二元对数组，目标暂不可达时为 null。`exit_counts` 是出口 id 与累计离场人数的二元对数组。Python 调用方可使用 `dict(snapshot.exit_counts)` 转换。

`density` 与 `heatmap` 均按 grid[y][x] 排列，单位为人/m²。墙体等无效中心位置为 null。`series` 每个逻辑步记录时间、累计离场人数、剩余人数及分出口累计人数。`flows` 按配置窗口保存分出口平均流量。

完整 JSON 样例在 `scenarios`。`invalid-duplicate-agent.json` 用于校验错误呈现，`expected.json` 提供可独立核对的预期。

`scenarios/paired` 提供同一份 200 人人员表、config-A.json、config-B.json、两份真实结果及双格出口标定。它们来自正式实验 E1-two-exits 的种子 0，可直接用于成员 B 的策略选择和比较页联调。

## 调用入口

```python
from pathlib import Path
from safeflow import initialize, validate_scenario
from safeflow.storage.codec import loads, scenario_from_dict

scenario = scenario_from_dict(
    loads(Path("scenarios/single-person.json").read_text(encoding="utf-8"))
)
report = validate_scenario(scenario, for_run=True)
report.require_valid()
engine = initialize(scenario)
engine.step()
snapshot = engine.snapshot()
```

| 接口 | 行为 |
| --- | --- |
| validate_scenario(scenario, for_run=False) | 返回 ValidationReport，默认检查结构、几何和引用；for_run=True 增加人口、出口及初始可达性要求 |
| validate_config(scenario, config) | 检查速度上限、策略参数、采样配置和服务率标定匹配关系 |
| build_distance_fields(scenario, open_exit_ids=None) | 每个开放出口一张只读 NumPy BFS 距离矩阵，不可达值为 -1 |
| generate_population(scenario, count, seed, ...) | 返回包含冻结人员表的新场景，同一生成区域与种子的较小人口是较大人口的前缀 |
| initialize(scenario, config=None) | 校验、复制并规范化输入，返回新 Engine |
| engine.step() | 推进一个逻辑步，返回 StepResult；终止后重复调用保持终态 |
| engine.snapshot() | 返回当前不可变显示数据，多次读取不推进仿真 |
| engine.cancel() | 在步边界结束并保留部分结果 |
| engine.result() | 终止后返回 RunResult，运行中调用抛出 RuntimeError |
| run_headless(scenario, config=None, cancel_token=None) | 使用同一引擎连续运行，cancel_token 支持 threading.Event 的 is_set() |
| run_paired_experiment(frozen_inputs, strategies, seed_list, ...) | 输入 FrozenExperimentInput 序列，输出 ExperimentResult；每个输入携带人员表、种子与两策略配置 |

校验报告的 `valid` 表示是否通过，`issues` 中每项包含 path、code、message。`require_valid()` 抛出的 ValidationError 也保留同一份 report，方便界面定位字段。

`safeflow.storage.codec` 提供 `scenario_from_dict`、`config_from_dict`、`result_from_dict`、`loads`、`dumps`。成员 B 的文件服务在全部解析、校验成功后替换当前场景，保存时先写临时文件再原子替换。

## 桌面运行控制

1. 点击运行时，用当前场景和配置调用 `initialize`，保存新 `run_id`，进入应用的 RUNNING 状态。
2. worker 每批执行有限次 `step`，让出事件循环，再发送最新 `snapshot`。GUI 丢弃 run_id 不匹配或步号更旧的消息。
3. 暂停时停止调度 `step`，确认后台到达步边界后进入 PAUSED。单步时只调用一次 `step`。
4. 倍速通过调度频率和每批步数控制，逻辑 dt_s 保持输入配置值。
5. 重置时用启动前保存的同一场景与配置重新 `initialize`，新运行获得新 run_id。
6. 取消或关闭窗口时在步边界调用 `cancel`，读取 `result`，再让线程正常退出。

引擎状态包括 running、completed、trapped、stalled、timeout、cancelled、error。应用的 EDITING、READY、PAUSED 由成员 B 的控制器管理。completed 映射 COMPLETED，cancelled 映射 CANCELLED，其余终态进入结果展示并呈现具体原因。

## 结果和实验交接

`scenarios/result.json` 可独立读取，包含场景、配置、曲线、指标、热力图及最终人员位置。成员 B 可据此开发历史结果展示及 HTML 报告，再组织计划中的结果包。`output_files` 留给文件服务填入保存后的相对文件索引。

批量实验的完整原始 RunResult 分别保存在 `experiments/output/<批次>/runs`。同目录还包含冻结输入、服务率标定、manifest.json、runs.csv、summary.csv、paired_differences.csv 和 paired_summary.csv。取消、错误和未达到时间指标的样本都有明确统计口径。

共享字段变更由提出者更新协议版本、样例与测试，另一成员复核后合入。成员 B 负责主分支集成，我们在 feat/core-engine 分支提供核心实现。
