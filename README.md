# SmartEvac
A multi-agent crowd evacuation simulation and intelligent decision-support system.

## 成员 A 核心交付

提供 Qt 独立仿真引擎、冻结数据协议、静态与拥堵策略、出口关闭事件、指标、配对实验和验证场景。

当前实现为 0.6.1-continuous，运动规则为 continuous-v3。第二批减少重复寻路及人员重建的准备开销，保留首批反应时间与关闭后分流修订。193 项测试及 31 个参数子用例通过，十四组逐步轨迹与 0.6.0 一致。B-v2 继续标为修订试验。[第二批交接与实测性能](docs/second-batch/decision-log.md)

### 双击运行引擎示例

1. 在项目文件夹找到 `启动演示.cmd`，双击打开动态演示窗口。默认载入 continuous-v3 的 200 人教室场景。
2. 默认使用“流畅回放”，点击“开始 / 继续”观察真实引擎轨迹。使用“暂停”“单步”“重置”和播放速度下拉框控制演示，窗口显示仿真时间、疏散计数、T95 和 T100。
3. 在场景下拉框选择 3／6／100／200／300 人样例或两种 8 人新场景，在策略下拉框选择最近出口或 B-v2。切换场景或策略会重置为初始状态。
4. 回放结束后，原始引擎结果保存在 `experiments/output/dynamic-demo/result.json`。模式下拉框可切换到“实时计算”。关闭窗口会停止后台准备，实时计算模式会保存已推进运行的取消结果。

内置七个场景的两种策略均附带逐步轨迹缓存。流畅回放按时钟控制倍速，在相邻真实时间步之间插值显示。更换引擎、输入或依赖版本后会校验缓存，缺少匹配缓存时先生成轨迹，再播放。200 人教室场景的模型疏散时间约 75 秒，10 倍回放约需 7.5 秒。实时计算的速度取决于引擎吞吐。

脚本优先调用交付包中的 `runtime/python.exe`，其次调用项目 `.venv`。动态演示由 `scripts/demo_viewer.py` 使用公开引擎接口计算，控制台入口为 `启动演示.cmd --console`。源码目录首次安装按下面的环境步骤操作。

连续模型使用 JuPedSim 1.4.2 CFSM-v2，支持最近出口、容量初始分配、错峰、局部拥堵对照和 B-v2 候选。continuous-v3 包含确定性局部退让，退让、改道和强制重选分别记录。推荐策略与验收结果见[引擎交付说明](docs/engine-delivery.md)，模型与成员 B 的接口约定见[连续模型说明](docs/continuous-model.md)。

Windows x64 便携交付包包含 Python 3.14.5 运行时和锁定计算依赖，解压后可双击 `启动演示.cmd`。`自检引擎.cmd` 核对便携运行结果与源码参考结果。完整源码、实验原始数据、第三方许可证和对应源码一同交付。

便携运行包 `SmartEvacEngine-Windows-x64.zip` 及 SHA-256 校验文件位于当前版本附件。独立的完整历史研究原始数据沿用 [0.6.0 的 raw-results.zip](https://github.com/ke-ship-art/SmartEvac/releases/download/engine-v0.6.0-continuous-v3/raw-results.zip)。下载运行包后，右键点击“全部解压缩”，打开 `SmartEvacEngine` 文件夹，双击 `启动演示.cmd`。[下载 continuous-v3 交付版本](https://github.com/ke-ship-art/SmartEvac/releases/tag/engine-v0.6.1-continuous-v3)

源码仓库包含引擎、测试、实验索引和内置演示轨迹。复核完整策略研究时，将版本附件中的 `raw-results.zip` 保存到 `experiments/engine-optimization/raw-results.zip`。该压缩包超过 GitHub 单文件限制，通过版本附件分发。

在项目终端执行以下命令安装连续模型的无界面依赖集合。

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-continuous.lock
```

协议 1.0 的 A/B 配对引擎示例可通过 `python scripts/demo.py --model grid` 运行。

### 在 Windows 上安装和验证

1. 在资源管理器打开本项目文件夹，在空白处右键，点击“在终端中打开”。
2. 输入以下命令并回车，确认 Python 版本。开发验证使用 Python 3.14.5。

   ```powershell
   python --version
   ```

3. 依次执行以下完整命令，建立项目环境、安装锁定依赖和命令行入口。成功时会显示 Successfully installed。

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
   .\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-continuous.lock
   .\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
   ```

4. 执行测试，确认输出 passed。

   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```

5. 执行连续单人验证场景。终端应显示 completed、200 步和 4 秒离场时间，完整结果保存在指定的 JSON 文件中。

   ```powershell
   .\.venv\Scripts\python.exe -m safeflow continuous scenarios/continuous/single-person.json --output experiments/output/manual/single-person.json
   ```

6. 执行教室 200 人场景。终端显示终止状态、指标和逻辑摘要，结果文件可交给成员 B 的展示模块读取。

   ```powershell
   .\.venv\Scripts\python.exe -m safeflow continuous scenarios/continuous/classroom-200.json --output experiments/output/manual/classroom-A.json
   ```

### 历史格网实验复现

以下命令复现 conservative-v1 的历史实验。当前 continuous-v3 的研究配置、验证状态和运行方式见连续引擎交付说明及优化分析。[当前交付说明](docs/engine-delivery.md)、[连续引擎实验分析](docs/engine-optimization-analysis.md)

1. 在同一终端执行开发种子实验，完成 14 个条件、两策略、3 个开发种子的 84 次运行。

   ```powershell
   .\.venv\Scripts\safeflow.exe experiment --development --output experiments/output/my-development
   ```

2. 执行正式实验，完成 20 个正式种子的 560 次运行。每对实验使用同一份冻结人员表。

   ```powershell
   .\.venv\Scripts\safeflow.exe experiment --output experiments/output/my-formal
   ```

3. 如需停止，按一次 Ctrl+C，等待当前逻辑步结束和结果保存。恢复时输入原命令并加上 `--resume`。程序核对矩阵、源代码摘要和已有原始结果后继续缺失运行。

   ```powershell
   .\.venv\Scripts\safeflow.exe experiment --output experiments/output/my-formal --resume
   ```

4. 在输出文件夹打开 `summary.csv` 查看各策略统计，打开 `paired_summary.csv` 查看配对差值和排除数量。`runs` 包含逐次完整原始结果，`inputs` 包含冻结人员表，`calibrations` 包含服务率测量依据。

### 对接材料

- [当前引擎交付说明](docs/engine-delivery.md)
- [历史格网接口契约](docs/interfaces.md)
- [历史格网模型规则](docs/model.md)
- [连续空间模型与接入说明](docs/continuous-model.md)
- [验证与交接记录](docs/verification.md)
- [正式实验分析](docs/experiment-analysis.md)
- [实验矩阵](experiments/matrix.json)
- [单人可核对样例](scenarios/expected.json)

成员 B 接入时先读取当前引擎交付说明，调用同一个引擎完成桌面控制，再读取结果中的曲线、密度和指标。
