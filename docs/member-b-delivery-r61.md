# R6.1：场景与策略组合修复

本轮内核仍为 0.7.0。上轮只核验了十个场景的默认最近出口策略，不能据此宣称所有策略组合都可运行。

确认的问题：单人预设为 2 米出口、1.3 米/秒期望速度，默认服务率来自 1 米出口及 1 米/秒人群。B-v1/B-v2 因缺少匹配标定而拒绝启动。本轮用同一连续引擎独立运行饱和排队标定，实测服务率 2.9 人/秒。原始记录在 `scenarios/continuous/calibration-single-person.json`，专用配置在 `single-person.config.json`，保留输入和完整标定结果，未借用或伪造服务率。

另一个问题是首次切换到无缓存策略时，回放必须等待整条轨迹计算，人员长时间停在初始位置。现在计算进程持续返回实际快照和出口状态；首次生成轨迹时能观察真实推进、暂停和继续，完成后显示该次结果，后续运行使用完整轨迹回放。首次计算速度取决于计算量，倍速不会加速实际计算。

本轮专项核验命令：

```powershell
.\.venv\Scripts\python.exe desktop.py --check-matrix experiments/output/strategy-matrix
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_continuous_desktop.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_continuous_desktop.py
```

需要重建单人场景的标定证据时，可运行 `.\.venv\Scripts\python.exe scripts/calibrate_single_demo.py`。正常启动不重复标定，直接读取随包提供的专用配置。

`--check-matrix` 在实际窗口内逐一选择 10 个场景、3 个策略、2 种模式，共 60 个组合。每个组合必须以选中的策略推进至少 0.4 仿真秒并暂停；不以自动回退至最近出口作为通过。此项验证启动与切换，不代表所有组合的整场疏散效果都已验收。

R6.1 Windows 包完整解压后运行 SafeFlow.exe。界面保留 R6 工作台名称；使用新的 R6.1 分发包。旧版 R6、R5 压缩包保留。当前改动未推送 GitHub，独立电脑验收仍待完成。

源码版和 Windows 可执行程序均已完成上述 60 组合核验并正常退出，每项实际策略与所选策略一致。机器记录及四幅完整窗口截图随包保存在“策略切换验证”目录，`desktop-r61-verification.json` 同时记录测试结果与脚本摘要。

测试验收按上面两组独立进程执行。此前把全部图形测试与核心测试放在一个进程时，功能断言执行完后在 Qt 对象释放阶段崩溃，因此不宣称该次整进程运行通过。测试清理已改用 PySide 提供的 shutdown 接口；分组退出状态与 XML 均单独记录。实际桌面专项核验不调用这套测试清理，源码和 Windows 包均正常退出。

最终分组结果：其他测试 290 项通过、31 项子测试通过；连续桌面组 20 项通过。两组均正常退出，共 310 项测试。源码和 Windows 的最终组合检查仅切换下拉框后开始，不额外点击重置。
