# 历史 README 快照（R6.2 上传整理前）

本页保留历史交付上下文。当前运行方式以仓库根目录 README 为准。

# SmartEvac

## R6.2：流畅回放与独立实时计算

默认流畅回放，随包提供全部 30 个预设/策略组合的真实轨迹；实时计算改在独立进程中执行。优化人员画布、统计和曲线刷新，减少 B 策略大场景的卡顿。[性能修复与验证说明](../member-b-delivery-r62.md)。

## R6.1：场景与策略组合修复

补齐单人场景的独立服务率标定，修复该场景切到 B-v1/B-v2 时无法启动。无缓存策略在首次计算轨迹时也显示实际人员推进。[本轮修复与组合核验](../member-b-delivery-r61.md)。

## R6：切换场景后运行与新版内核

2026-11-30 接入远端 `6f0e895` 的 0.7.0 连续内核。默认最近出口与实时计算，切换场景后点击开始即可观察移动；取消、结束或出错后可以再次开始。新增混合人群、静止障碍和出口关闭/重开预设，B-v2 明确标为试验性。[本轮修复与使用说明](../member-b-delivery-r6.md)。

## 全景疏散工作台 R5

默认入口 `desktop.py` 和 Windows 版 `SafeFlow.exe` 现打开 R5 工作台。它在同一窗口展示连续动画、实时人数和出口状态、结果曲线及诊断。预设选择后地图立即更新；运行时说明文字保持深色。工作台支持反应延迟和出口关闭演示，并可用同一份初始人员表依次运行 A 与 B-v2。

下载的 Windows 包请完整解压后双击 `SafeFlow.exe`。建议先选「教室 · 200 人」和「流畅回放」，点击「开始 / 继续」；再切换出口关闭演示观察出口颜色、分配和离场人数。开发者可在已有虚拟环境中运行 `.\.venv\Scripts\python.exe desktop.py`。版本来源、复现方式和交付边界见[成员 B 的 R5 交付说明](../member-b-delivery-r5.md)。

## 连续工作台 R4

此前 R4 接入远端 33ffa8d 的 continuous-v3 引擎，提供米制动画、真实轨迹回放、实时计算、诊断图表、历史结果及报告。`desktop.py --legacy` 或工作台的“格网编辑器”保留旧 R3 编辑流程。

源码安装在现有桌面环境中补充：

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-continuous.lock
.\.venv\Scripts\python.exe desktop.py
```

[更新评审及 R4 使用说明](../update-review-and-member-b-r4.md)。新引擎属于独立模型升级，不能与旧格网结果直接合并归因。首次缺少匹配轨迹缓存时，需等待真实计算；倍速仅作用于播放。H1 研究结论属于上游冻结版本，本地桌面验证单独记录。
A multi-agent crowd evacuation simulation and intelligent decision-support system.

## 成员 B 桌面交付

新增场景编辑器、实时动画、暂停/单步/重置/取消、密度热力图、累计离场曲线、同初始化 A/B 对比、历史结果读取、完整结果包和离线 HTML 报告。桌面版直接调用成员 A 的引擎，不改变运动规则及冻结数据协议。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-desktop.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe desktop.py
```

要求 Python >=3.12；桌面验证使用 Python 3.12.14。也可安装可选依赖 `.[desktop]`。仅使用核心时无需 Qt。完整操作和打包步骤见 [桌面版使用说明](../desktop-guide.md)。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
powershell -ExecutionPolicy Bypass -File packaging/build.ps1
```

构建后完整解压 `dist/SafeFlow-Windows-x64.zip`，运行其中的 SafeFlow.exe；保留同目录的 _internal 文件夹。独立电脑验收状态见 [人员 B 交付记录](../member-b-delivery.md)。

## 成员 A 核心交付

提供 Qt 独立仿真引擎、冻结数据协议、静态与拥堵策略、出口关闭事件、指标、配对实验和验证场景。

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
   .\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
   ```

4. 执行测试，确认输出 passed。

   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```

5. 执行单人验证场景。终端应显示 completed、step 对应的完成时间为 1 秒，完整结果保存在指定的 JSON 文件中。

   ```powershell
   .\.venv\Scripts\safeflow.exe run scenarios/single-person.json --output experiments/output/manual/single-person.json
   ```

6. 执行教室 200 人场景。终端显示终止状态、指标和逻辑摘要，结果文件可交给成员 B 的展示模块读取。

   ```powershell
   .\.venv\Scripts\safeflow.exe run scenarios/classroom-200.json --output experiments/output/manual/classroom-A.json
   ```

### 运行实验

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

- [接口契约](../interfaces.md)
- [模型规则](../model.md)
- [验证与交接记录](../verification.md)
- [正式实验分析](../experiment-analysis.md)
- [实验矩阵](../../experiments/matrix.json)
- [单人可核对样例](../../scenarios/expected.json)

成员 B 接入时先读取接口契约，调用同一个引擎完成桌面控制，再消费 RunResult 中的曲线、密度和指标。
