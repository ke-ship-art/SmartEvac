# 连续空间引擎交接说明

实现版本为 0.7.0-continuous。运动模型标识 continuous-v3，场景协议 2.1（兼容 2.0），当前快照和结果协议 2.2，计算后端 JuPedSim 1.4.2 CollisionFreeSpeedModelV2。策略修订由 exit_policy 单独记录。

continuous-v2 增加了可复现的局部退让行为。历史 continuous-v1 的验证记录、失败样本及源代码归档位于 experiments/continuous-v1。

## 空间与运动

人员位置、速度、身体半径、墙体和出口采用米制浮点数。默认身体半径为 0.2 米，时间步长为 0.02 秒。墙体是轴对齐矩形，地图边界为矩形。旧场景的格子用于输入几何转换，密度矩阵用于统计显示。

坐标原点位于地图左上角，x 向右增加，y 向下增加。密度矩阵按 density[y][x] 读取。

自由行走速度由每个人的 desired_speed_m_s 给定，拥挤时由后端根据间距和 time_gap_s 调整。CFSM-v2 是一阶速度模型，方向由目标、邻居和墙体避让共同决定。模型来源及参数含义见官方说明与论文。[JuPedSim 模型说明](https://www.jupedsim.org/stable/pedestrian_models/index.html)、[模型论文](https://arxiv.org/abs/1512.05597)

| 默认参数 | 数值 |
| --- | --- |
| dt_s | 0.02 秒 |
| time_gap_s | 1 秒 |
| tactical_interval_s | 0.2 秒 |
| neighbor_repulsion_strength | 8 |
| neighbor_repulsion_range_m | 0.1 米 |
| wall_repulsion_strength | 1 |
| wall_repulsion_range_m | 0.02 米 |
| max_steps | 30000 步，600 秒 |

这些参数是工程默认值。墙体避让强度根据通道试验调整，实际速度—密度关系、出口服务率和参数分布需要独立标定。

## 导航与接触约束

场景转换、身体可通行区域、出口选择、导航、接触检查和指标由本项目实现。连续避让提议使用 JuPedSim。

导航将可通行区域按身体半径收缩，依次尝试 0.1 米、0.045 米和数值量级的附加留距。每个连通区域建立可见性图，逐段检查路径位于收缩区域内。出口宽度内取中点及两侧安全点，缓存到这些点的路径代价，并按代价选择最近可达出口。转弯时沿路径进行前视，包含线段内部的可见位置。源位置接近导航边界时，先寻找能够安全到达的投影点。

后端提议之后执行确定性接触约束。接触法向速度投影保留切向运动，人员的整步扫掠圆与墙体、其他扫掠圆分别检查。速度修正始终受每人的期望速度约束，反应时间内的位移上限为零。数值间隙为 1 微米，迭代未收敛时冻结涉及的接触人员，并重新检查邻近人员。

接触改变后由原生同步接口直接更新受约束位置，保留人员、几何与旅程，方向归零沿用 continuous-v3 旧语义。出口几何变化重新建立相应实例，逻辑时间由 ContinuousEngine 推进。contact_corrections 记录约束投影、缩步和安全回退的操作次数。该字段用于判断本项目约束对原生模型的影响，原始结果同时保留实际位移与最终速度。标定时需评估整个组合运动实现。

默认出口策略为 nearest。连续模型已增加容量分配、B-v1、C1—C3 对照和 B-v2 候选，其他策略需要显式参数和匹配的独立队列服务率标定。策略机制、版本及验证状态见[引擎交付说明](engine-delivery.md)。

### 局部退让规则

v1 的入口滞留样本中，人员持续移动，但到出口的路径代价长期没有改善。v2 跟踪每人的最佳剩余路径代价，在局部有空余空间时安排短暂退让。

- 进展阈值为 0.1 米与期望速度乘 2 秒中的较小值，兼顾低速人员。
- 连续 8—9.8 秒没有达到上述改善量时检查退让条件，人员 id 决定可复现的错峰时间和左右偏好。
- 最近其他身体的间隙至少为自身半径的 0.5 倍时，检查后退、斜后退和侧向候选位置。
- 候选距离为 0.4 米与身体直径中的较大值，端点与墙体、其他身体分别校验，整个移动继续接受扫掠碰撞约束与速度上限检查。
- 候选目标到达或临时目标到期后恢复出口路径。基础时限为 2 秒，低速人员按移动距离与速度延长时限。
- 反应时间内、零期望速度、紧密接触和无安全候选位置的人员继续使用对应的等待规则。出口事件更新时清除过期临时目标。

metrics.navigation_yields 记录退让目标的启动次数。这些属于本项目的导航行为假设，随 continuous-v2 冻结，实测标定需覆盖退让发生频率及其对疏散时间的影响。

## 数据与接口

```python
from safeflow.continuous import (
    ContinuousConfig,
    from_grid_scenario,
    initialize_continuous,
    run_continuous_headless,
)

scene_m = from_grid_scenario(grid_scenario, radius_m=0.2, source_dt_s=0.25)
engine = initialize_continuous(scene_m, ContinuousConfig())
engine.step()
snapshot = engine.snapshot()
```

| 对象或调用 | 约定 |
| --- | --- |
| ContinuousScenario | schema_version=2.1、width_m、height_m、walls、exits、agents、events |
| Rectangle | left_m、top_m、right_m、bottom_m |
| AgentInit | agent_id、x_m、y_m、desired_speed_m_s、radius_m、reaction_time_s |
| Exit | exit_id、side、start_m、end_m、depth_m。side 为 top、bottom、left 或 right |
| ExitEvent / CloseEvent | event_id、exit_id、requested_time_s、action（close/open，默认 close） |
| initialize_continuous | 复制、校验和排序输入，创建引擎 |
| step | 推进一个逻辑步，返回步号、状态与终止原因 |
| snapshot | 不可变的米制位置、实际速度、半径、目标出口、计数和密度 |
| cancel / result | 在步边界取消，生成保留剩余位置的完整结果 |
| run_continuous_headless | 复用同一引擎，可传入 threading.Event 取消令牌 |

from_grid_scenario 按单元中心 `(x+0.5)×格宽` 转换人员位置，按原格宽转换墙体和出口，保留建筑物理尺寸。reaction_steps 与 requested_step 按 source_dt_s 转换成秒。CLI 处理旧场景时可用 --source-dt 指定原时间步长，默认 0.25 秒。

人员完全穿过出口外边界后记录离场。关闭事件在步开始处理，圆形身体与出口区域相交时延后，超过延后时限则保存 error/invalid_event。支持重开、重复请求和撤销延迟关闭；全部关闭但存在后续重开时继续等待。混合人群服务率及事件顺序的完整约定见[0.7.0 功能说明](population-events/implementation.md)。人数守恒在每步检查。

终态包括 completed、trapped、stalled、timeout、cancelled 和 error。未达到 T95 或 T100 时，相应指标为 null。密度统计仅计入中心位于建筑内的人员，窗口面积采用实际可通行面积。默认每秒采样一次 1.5×1.5 米窗口，显示格宽为 0.5 米，热力图采用采样值的时间加权平均。

连续结果由 safeflow.continuous.codec 导入，核验输入哈希、逻辑摘要、终态与人数，并兼容读取 continuous-v1、continuous-v2 的历史结果。当前运行入口要求显式使用 continuous-v3，旧版重跑可使用归档中的对应源代码。协议 1.0 的结果由 safeflow.storage.codec 导入。连续运动具有确定性，重复性验收针对相同平台与锁定依赖，输入人员按 id 排序。

## continuous-v3 墙角接触修正

V2 参数开发在种子 10024 发现两个最近出口基线各剩 1 人，位置位于数值安全间隙边缘。原扫掠判定受浮点舍入影响，会拒绝合法的离墙位移。V3 在接触投影中保留当前实际间距作为扫掠下界，并用终点间距检查避免间距逐步缩小。两个墙角单人样例均在 1.9 秒内离场，新增回归覆盖两侧、三种步长及 1000 次切向位移。

策略开发的 V2 原始结果、未完成基线和取消尝试保存在 `experiments/continuous-v2-development`，当前压力记录位于 `experiments/continuous-release`。

## 成员 B 接入

1. 在计算工作线程读取 scenarios/continuous/single-person.json 和 config.json，调用 initialize_continuous 完成类型与几何校验。scenario_from_dict 负责 JSON 类型与版本检查。
2. 按 x_m、y_m 与画布的“像素/米”比例绘制人员中心，按 radius_m 绘制圆形身体。
3. 每个引擎由一个工作线程持有，在该线程依次执行 step、snapshot 和 cancel，将生成的不可变快照发送给界面。暂停时停止调用 step，倍速通过调度频率控制。重置时创建新引擎，并按 run_id 丢弃旧消息。run_continuous_headless 可用 threading.Event 接收跨线程取消请求。
4. 场景协议为 2.1，当前快照和结果协议为 2.2。Snapshot.open_exit_ids 可直接用于绘制开放出口；事件日志包含 action 与 superseded_by。展示结果实际记录的 movement_rule_version、exit_policy 和 backend，当前运行版本为 continuous-v3。导出结果时保留 dependency_versions、完整输入、source_hash、contact_corrections、navigation_yields 和策略记录。旧协议 2.0 结果仍可导入。
5. 读取同目录的 snapshot.json、result.json 与 expected.json，核对坐标、离场时间、空值及计数。
6. 读取 invalid-duplicate-agent.json，调用初始化校验器并显示错误。
7. 对连续模型单独进行服务率与策略实验，并联合验证桌面调度和打包响应。

## 安装与运行

1. 在资源管理器打开项目文件夹，在空白处右键，点击“在终端中打开”。
2. 项目环境已建立时，执行以下完整命令安装锁定的无界面计算依赖。

   ```powershell
   .\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-continuous.lock
   ```

3. 输入以下命令运行连续单人样例。终端应显示 completed、200 步、T95 与 T100 都为 4 秒。

   ```powershell
   .\.venv\Scripts\python.exe -m safeflow continuous scenarios/continuous/single-person.json --output experiments/output/continuous-single.json
   ```

4. 输入以下命令运行 200 人教室场景。终端会输出疏散指标，完整结果保存到 `experiments/output/continuous-demo/result.json`。

   ```powershell
   .\.venv\Scripts\python.exe -m safeflow continuous scenarios/continuous/classroom-200.json --config scenarios/continuous/demo-config.json --output experiments/output/continuous-demo/result.json
   ```

JuPedSim 发行版的元数据另声明 PySide6 与 VTK 可视化依赖。本计算环境使用锁定的无界面依赖集合，pip check 会列出这两个可视化包的缺项。完整桌面分发的依赖由成员 B 统一整合。

## 验证与复现

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/verify_continuous.py
.\.venv\Scripts\python.exe experiments/collect_continuous_evidence.py experiments/output/continuous-v3 --output experiments/continuous-release
```

验证脚本保存每个场景的完整原始结果、配置、冻结人员表、源代码摘要、平台与耗时，生成 verification.json。覆盖五档自由速度、原滞留三人回归、100/200/300 人、教室、0.5 米瓶颈的 3 个种子、关闭事件、墙角回归和百人重复及人员顺序检查。当前 V3 汇总记录位于 experiments/continuous-release/verification.json，逐次结果位于同目录的 raw-results.zip。历史 V2 运动基线位于 experiments/continuous。失败与未完成样本同样保留。

收集脚本逐份校验输入哈希与逻辑摘要，根据离场记录重算完成率、T95 和 T100，并核对汇总。压缩包同时包含对应源代码、锁定依赖、测试和输入样例。

### continuous-v2 历史运动基线压力记录

以下为 continuous-v2 在 Windows 11、Python 3.14.5 下的无界面运行记录。仿真时间与实际计算耗时分别记录。

| 场景 | 终态 | 剩余人数 | T100，秒 | 计算耗时，秒 | 退让启动次数 |
| --- | --- | --- | --- | --- | --- |
| 原滞留三人回归 | completed | 0 | 22.10 | 0.45 | 2 |
| 报告厅 100 人，种子 0 | completed | 0 | 42.32 | 15.36 | 2 |
| 报告厅 200 人，种子 0 | completed | 0 | 78.20 | 55.58 | 16 |
| 报告厅 300 人，种子 0 | completed | 0 | 106.84 | 114.14 | 27 |
| 教室 200 人，种子 0 | completed | 0 | 76.00 | 86.73 | 12 |
| 0.5 米瓶颈 100 人，种子 0 | completed | 0 | 228.90 | 70.44 | 130 |
| 出口关闭 100 人，种子 0 | completed | 0 | 74.92 | 22.10 | 5 |
| 报告厅 100 人，种子 1 | completed | 0 | 40.00 | 11.08 | 2 |
| 报告厅 100 人，种子 2 | completed | 0 | 44.86 | 11.11 | 1 |
| 0.5 米瓶颈 100 人，种子 1 | completed | 0 | 219.88 | 66.14 | 119 |
| 0.5 米瓶颈 100 人，种子 2 | completed | 0 | 244.16 | 90.00 | 169 |

11 个压力与回归场景全部完成，verification.json 的 complete 为 true。0.5 米瓶颈采用 0.2 米身体半径、600 秒上限和原冻结人员表，三个种子均全部离场。原滞留三人的独立回归场景在 22.10 秒内全部离场。

百人重复运行并反转人员表顺序后，逻辑摘要一致。五档自由速度 0.6、1.0、1.3、1.5、2.0 米/秒的实测误差小于 1e-8。界面调度响应和完整桌面打包由成员 B 联合验证。

历史 continuous-v1 在种子 0 的窄通道场景运行到 600 秒后仍剩余 3 人，T95 为 205.48 秒，T100 为 null。对应失败样本、校验记录与源代码保存在 experiments/continuous-v1，供版本对照。

自动测试另覆盖斜向运动、身体与墙体间距、扫掠冲突、共同切向运动、零速度、四边单格出口转换、反应延迟、取消、超时、关闭延后、门框角部占用判定、密度窗口和 JSON 校验。

最大支持半径的完整离场、实际跨越出口的流量归属也有回归测试。连续运动基线包含三人互让的四种朝向、三种步长、人员表排列、低速自由行走、紧密接触和临时目标在关闭事件中的清理。当前测试总数和策略验收见引擎交付记录。

空间和时间细化提高了运动表示能力。实测标定完成后才能评估模型对真实人群的预测精度。[NIST 模型验证说明](https://nvlpubs.nist.gov/nistpubs/TechnicalNotes/NIST.TN.1822.pdf)

## 第三方来源

JuPedSim 1.4.2 的相关源文件标识为 LGPL-3.0-or-later，发行时应保留第三方来源与许可证。依赖版本见 requirements-continuous.lock。[JuPedSim 源码](https://github.com/PedestrianDynamics/jupedsim)、[官方发行包](https://pypi.org/project/jupedsim/1.4.2/)

## 0.5.1 实现修订

运行期守恒、穿墙与重叠检查在优化模式下继续执行。服务率签名包含导航更新间隔，旧结果可读取，当前运行要求完整匹配的标定。原始 H1 评价组合策略，补充在线增量分析与实现验证见 strategy-v2/decision-log.md。

## 0.6.0 首批决策修订

初始容量分配和 B-v2 在线排队包含剩余反应时间，几何近区判断继续使用纯路线距离。关闭生效后对容量策略执行受约束重评估，目标变化分别记录 unreachable、event_capacity 和 congestion。当前工程验收、实测性能与研究边界见 first-batch/decision-log.md。

## 0.6.1 性能修订

静态导航信息与完全相同坐标的查询采用缓存，直达路径通过下界检验后减少可见性查询。接触修正重建复用参数与连通区域归属，原生人员重建仍保留。十四组逐步轨迹与 0.6.0 一致。实测性能和边界见 second-batch/decision-log.md。

## 0.6.2 原生同步接入

Windows x64 正常运行采用项目内 JuPedSim 同步构建，原生摘要列入实现身份和结果依赖。原始源码、补丁、构建入口与许可证随包保留。生命周期、接口与同机性能见 native-release/decision-log.md。
