# SmartEvac
A multi-agent crowd evacuation simulation and intelligent decision-support system.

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

- [接口契约](docs/interfaces.md)
- [模型规则](docs/model.md)
- [验证与交接记录](docs/verification.md)
- [正式实验分析](docs/experiment-analysis.md)
- [实验矩阵](experiments/matrix.json)
- [单人可核对样例](scenarios/expected.json)

成员 B 接入时先读取接口契约，调用同一个引擎完成桌面控制，再消费 RunResult 中的曲线、密度和指标。
