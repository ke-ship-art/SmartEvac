# SmartEvac 成员 A 引擎交付

以下为 0.7.0 独立引擎的历史交付记录。文中的演示和自检入口位于对应的旧版便携包。本项目的桌面版从 [R6.2 Release](https://github.com/ke-ship-art/SmartEvac/releases/tag/desktop-r6.2) 下载，解压后双击 `SafeFlow.exe`。

## 使用交付包

运行包与完整研究原始数据在仓库的版本附件中。下载 `SmartEvacEngine-Windows-x64.zip` 后，按以下步骤启动。源码检出后需要单独复核历史研究原始数据时，将 [0.6.0 的 raw-results.zip](https://github.com/ke-ship-art/SmartEvac/releases/download/engine-v0.6.0-continuous-v3/raw-results.zip) 保存到项目的 `experiments/engine-optimization/raw-results.zip`。[continuous-v3 版本附件](https://github.com/ke-ship-art/SmartEvac/releases/tag/engine-v0.7.0-continuous-v3)

1. 在资源管理器找到 `SmartEvacEngine-Windows-x64.zip`，右键点击“全部解压缩”，选择保存文件夹，再点击“提取”。
2. 打开解压后的 `SmartEvacEngine` 文件夹，双击 `启动演示.cmd`。动态窗口以“流畅回放”载入 200 人教室场景，点击“开始 / 继续”观察人物移动。
3. 使用“暂停”“单步”“重置”和播放速度下拉框控制演示。切换场景、策略或模式会重置为初始状态。回放结束后，窗口显示原始结果的终止状态、T95 和 T100，结果保存至 `experiments/output/dynamic-demo/result.json`。关闭窗口会停止后台准备，实时计算模式会保存已推进运行的取消结果。
4. 双击 `自检引擎.cmd`，等待五个核对样例结束。窗口显示“交付包与源码的逻辑结果一致”即为通过，记录保存在 `experiments/output/package-verification/report.json`。检查同时核对交付文件摘要，以及 C++ 运行库是否从包内加载。
5. 如需执行全部压力核对，在解压后的文件夹空白处右键，点击“在终端中打开”，输入以下完整命令并回车。

   ```powershell
   .\runtime\python.exe scripts/verify_package.py --full
   ```

便携包面向 Windows x64，使用项目目录中的 Python 3.14.5、Tkinter 运行组件和五个锁定计算依赖。简易动态演示调用公开引擎接口。成员 B 基于这些接口接入正式桌面版的编辑、诊断视图、报告和分发。

### 播放模式

“流畅回放”使用真实引擎每个逻辑步的位置、速度、出口状态、离场计数及密度记录。显示在相邻真实时间步之间插值，倍速作用于播放时钟。内置十个场景的两种策略已准备缓存，200 人案例的 75.08 秒仿真可在约 7.5 秒内以 10 倍播放。

“实时计算”直接调用引擎逐步推进，倍速为调度目标，达到算力上限后推进速度受计算耗时约束。该模式可用于观察新参数的实时计算过程。

缓存按引擎源码、完整输入和依赖版本核对，数据文件另校验 SHA-256。匹配缓存缺失时，独立进程先准备真实轨迹，窗口显示准备进度，支持暂停和关闭取消。回放重置移动播放游标，导出的结果保留原始仿真运行编号。实时模式重置创建新引擎。

引擎版本更新后，可在解压目录空白处右键，点击“在终端中打开”，输入以下命令提前准备全部内置缓存。已通过校验的缓存会复用。

```powershell
.\runtime\python.exe scripts/prepare_demo_playback.py --workers 4
```

### 继续使用控制台

1. 在解压后的 `SmartEvacEngine` 文件夹空白处右键，点击“在终端中打开”。
2. 输入以下完整命令并回车。控制台每 5 秒仿真时间输出一次人数，按 Ctrl+C 保存取消结果。

   ```powershell
   .\启动演示.cmd --console
   ```

控制台结果保存在 `experiments/output/continuous-demo/result.json`。

## 运行其他场景

1. 在解压后的 `SmartEvacEngine` 文件夹空白处右键，点击“在终端中打开”。
2. 输入以下命令运行单人样例，核对 `completed`、200 步和 4 秒离场时间。

   ```powershell
   .\runtime\python.exe -m safeflow continuous scenarios/continuous/single-person.json --output experiments/output/manual/single.json
   ```

3. 输入以下命令运行教室场景并导出独立诊断表。

   ```powershell
   .\runtime\python.exe -m safeflow continuous scenarios/continuous/classroom-200.json --output experiments/output/manual/classroom.json --diagnostics experiments/output/manual/classroom-diagnostics
   ```

4. 指定策略时，在上述命令后添加 `--config` 和配置文件路径。与冻结研究对应的策略配置在实验原始包中的各次 `result.config` 字段，包含完整服务率来源。修改速度、身体半径或运动参数后应重新标定。初始化校验器检查模型版本、后端、步长、跟随与避让参数、速度、半径和出口宽度。标定签名包含导航更新间隔 `tactical_interval_s`，运行时自动检查匹配。历史结果可导入，旧标定配置执行前需要重新标定。

## 连续接口

快速联调可使用 `scenarios/continuous/interface-check`。其中六人样例同时提供 A/B2 配置、一步快照、完整结果、五类诊断 CSV 和预期摘要。A 的 T100 为 8.16 秒，B2 为 7.22 秒。便携运行通过正式命令行入口复现了 B2 的完整逻辑摘要。

```python
from safeflow.continuous import initialize_continuous, run_continuous_headless
from safeflow.continuous.diagnostics import Diagnostics

diagnostics = Diagnostics()
engine = initialize_continuous(scenario, config, diagnostics=diagnostics)
while not engine.finished:
    engine.step()
    immutable_snapshot = engine.snapshot()
result = engine.result()
diagnostics.write("diagnostics", result)
```

单个引擎由同一个计算线程依次调用。暂停期间停止调用 `step`，倍速改变调用频率，单步调用一次。重置创建新引擎，用 `run_id` 和 `step_index` 丢弃过期快照。快照和结果为不可变数据类，位置与速度使用米和米/秒。`run_continuous_headless` 可接收 `threading.Event` 取消令牌。

旧版便携包中的简易动态演示使用工作线程进行实时计算，回放模式由独立进程准备轨迹、工作线程推进播放时钟，主线程绘制快照。当前 R6.2 桌面版的使用方法见[桌面指南](desktop-guide.md)。

运行中的出口显示在计算线程每步结束后复制 `tuple(sorted(engine.open_ids))`，事件显示复制 `tuple(engine.event_log[key] for key in sorted(engine.event_log))`。这些副本连同快照发送给界面，采用实际生效时间刷新关闭状态。`EventRecord` 为冻结数据类。

场景协议为 2.1，当前快照和结果为 2.2；场景 2.0、结果 2.0/2.1 保留兼容读取。结果记录源代码摘要、输入摘要、逻辑摘要、依赖版本、初始目标、实际出口、每次改道、被迫重选、人员行走距离和阻塞时间。连续 2.0 的历史结果可校验导入，格网协议 1.0 保持独立入口。

## 策略与机制

| exit_policy | 初始分配 | 在线评估 |
| --- | --- | --- |
| nearest | 最近可达出口 | 出口失效时强制重选，重开后重新比较最近可达出口 |
| capacity | 到达时间与标定服务率联合分配 | 出口开关生效后受约束重分配 |
| capacity-safe | 容量分配，狭窄位置保留最近目标 | 出口开关生效后受约束重分配 |
| B-v1 | 最近出口 | 同步评估，分配人数除以服务率 |
| C1 | 与 B-v1 相同 | 对齐首次门槛的错峰评估 |
| C1-natural | 与 B-v1 相同 | 自然错峰，可较早首次评估 |
| C2 | 与 B-v1 相同 | 同步评估，近区最近受阻人员代理 |
| C3 | 与 B-v1 相同 | 对齐门槛错峰与近区受阻代理 |
| B-v2 | 安全容量分配 | 到达预测、错峰、迟滞、冷却、狭窄处方向约束、改道预算及关闭后容量重分配 |

这些是连续模型中的策略修订。历史 B-v1 的精确再现采用保留的格网引擎和 C0 对照。研究脚本验证 C0 的完整逻辑摘要与旧 B-v1 相同。

默认参数采用 1 秒评估周期、4 组、2 秒冷却、3 米近区和 2 秒受阻窗口。对齐错峰的共同首次门槛为严格冷却后的首个周期，默认 3 秒。C1-natural 单独保留提前首切效应。所有同一时刻的提议读取相同人员与目标快照，再统一应用。B-v2 默认每人最多两次主动改道，拒绝的请求同样写入诊断，出口失效重选单独计数。

所有策略支持逐人不同速度、半径和反应延迟。带标定的策略匹配可移动人群的速度/半径组成；静止人员保留为障碍物且不进入离场队列。混合服务率来自同组成的独立饱和队列，不能误用单一人群标定。[完整功能约定](population-events/implementation.md)。容量分配及 B-v2 到达预测为剩余反应时间加当前几何路径的自由行走时间，服务率来自独立饱和队列。研究中的参数与真实人群预测精度需要现场数据进一步验证。

关闭事件的变更以同一批次的最终目标记录。`unreachable` 计入被迫重选，`congestion` 计入周期主动改道；`event_capacity` 表示原目标仍可达的事件容量调整，由 `result.target_changes` 单独汇总，不占周期改道预算。近出口、出口占用区域、狭窄位置和近期周期改道的目标受到保护。事件调整会更新周期冷却。出口重开后重新计算路线和容量，nearest 的事件重选记为 event_nearest。快照含 open_exit_ids；事件日志含 exit_id、action、superseded_by，状态可为 applied/noop/pending/failed/superseded。

## 诊断交接

| 文件 | 内容 |
| --- | --- |
| assignment_series.csv | 步号、时间、采样阶段、出口分配、未分配和剩余人数 |
| switch_events.csv | 旧目标、候选、几何时间、加权等待、迟滞阈值、接受与拒绝原因 |
| agent_summary.csv | 初始目标、实际出口、距离下界、行走距离、主动改道和被迫重选 |
| exit_diagnostics.csv | 开放状态、分配人数、3 米内人数、2 秒内受阻人数和最近 1 秒流量 |
| region_diagnostics.csv | 近距离对向意向对数，以及指定矩形区域的自由面积、密度和采样间成员进出 |

诊断属于独立观察输出，开关通过逻辑摘要一致性测试。`distance_lower_bound_m` 为忽略障碍的身体完全离场直线距离下界，路径效率分析需要另行计算最短可行路径。对向意向计数采用 2 米内相向目标方向，可作为归因线索。区域进出量按采样间成员差计算，可能漏掉两次采样之间完成的穿越。C2/C3 观察近区已分配且近期受阻的人员，须结合全分配与流量解释。

## 验收与研究边界

### 后续迭代的验证范围

日常修改先运行相关自动测试和少量固定种子的场景。运动规则变更复核自由速度、扫掠碰撞、反应延迟、出口事件、原滞留样本和 100／200／300 人压力场景。策略修改先执行机制对照和开发集筛选，参数冻结后再执行完整独立验证。展示与调度修改复核暂停、单步、重置和显示频率下的逻辑一致性。

运行结果按完整输入与源码摘要校验复用。中断尝试单独保留，恢复时补齐缺失和被取消的运行。运动规则或影响结果的代码改变时，采用新版本和新输出目录，保留旧实验。正式验证集按预先冻结的研究规则使用。

后续发布前先保存可运行包和冻结源码快照，再从独立运行目录执行正式研究。下一版在单独工作目录开发，按改动范围执行回归。每版分别保存源码摘要、标定记录、种子、配置和结果索引，便于比较版本与安排计算预算。

Windows 批量实验可通过 `experiments/run_engine_campaign.py` 启动。该启动器对短暂文件占用引起的原子替换失败进行重试，写入的内容保持一致。启动器摘要另存于 `runtime-launcher-*.json`，与冻结运动源码和研究脚本分别核验。

测试摘要、当前压力结果和策略研究的逐项结论随交付包提供。运动规则、源码与便携运行的一致性分别留有记录。策略推荐由冻结门槛自动计算，未通过的候选保留为实验性策略。

本轮由同一台 Windows 电脑的自动脚本完成计算。成员 B 的桌面联调、图表复核、另一台 Windows 电脑运行和打包响应仍需联合验收。

机制诊断的首个开发种子采集完整诊断表。H1 对 B-v2 保存全量接受和拒绝决策，以及个人汇总，区域采样表留空，以控制观察开销。单出口等价复用另有标记，其主动评估日志为空。恢复时保留被取消的原始尝试与诊断，完整结果按原输入重新核验。

D2 的 A/B-v1 参考结果可由 `experiments/precompute_development.py` 与参数扫描并行准备。相同输入与源码的结果经校验后进入共享缓存，辅助运行另列来源，统计分母按唯一条件与种子计算。

`experiments/precompute_review.py` 可使用空闲进程提前执行 E5-300 的开发复核，候选由已完成参数扫描的相同筛选规则取得。该任务使用 D2 种子，保留独立运行索引并写入相同缓存。辅助任务的源码摘要、配对输入与结果均在最终收集中核对。

<!-- release-status -->
## 本轮交付状态

0.7.0-continuous 已补齐混合人群和出口重开、重复事件。240 项测试及 31 个子用例通过，十四组旧场景逐步轨迹与 0.6.2 一致，新增三类演示场景各准备两种策略轨迹。接口样例与便携自检参考同步更新。

36 次工程冒烟对照没有显示容量策略普遍更快，部分条件退化；nearest 保持默认，B-v2 保持试验标记。原始运行及未完成样本完整保留，详细数值见 population-events/comparison.md。历史 H1 不延伸到本次新功能。

沿用 0.6.2 原生同步，不重复声明新的性能收益。本次并行准备轨迹的耗时不作为正式性能测量。复杂几何、多路线、实测标定、另一台电脑和成员 B 的正式桌面联调仍需后续推进。
