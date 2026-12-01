# SmartEvac / SafeFlow

人群疏散仿真与策略演示工作台。当前桌面版本 **R6.2**，连续内核 **0.7.0**，面向 Windows x64。

提供米制场景动画、人数与出口状态、离场曲线、A/B 策略对照、诊断视图、历史结果和离线 HTML 报告。默认“流畅回放”，保留“实时计算”和旧版格网编辑器。

![R6.2 报告厅 300 人，B-v1 真实轨迹回放](docs/images/r62-auditorium-b1.png)

## R6.2 的变化

- 随仓库提供 10 个预设 × A/B-v1/B-v2 共 30 组完整真实轨迹，大场景演示无需临时计算整段过程。
- 实时计算使用独立进程；人员画布、统计和曲线分别更新，减少界面阻塞。
- 修复场景与策略切换，以及单人场景 B 策略的标定配置；支持混合人群、静止障碍与出口关闭/重开。
- 提供暂停、单步、取消、同输入对照和完整结果导出。

## 直接使用 Windows 版

1. 在 [GitHub Release](https://github.com/ke-ship-art/SmartEvac/releases/tag/desktop-r6.2) 下载 `SafeFlow-R6.2-Windows-x64.zip`。
2. 在资源管理器中右键点击压缩包，选择“全部解压缩”，然后点击“提取”。
3. 打开解压后的 `SafeFlow` 文件夹，双击 `SafeFlow.exe`。请保留旁边的 `_internal` 文件夹，使用者无需安装 Python。

选择场景、策略和“流畅回放”，点击“开始 / 继续”。需要现场重算或采集完整诊断时选择“实时计算”；数值推进速度仍取决于计算量与机器性能。

## 从源码运行

已验证环境为 **Windows x64、Python 3.12.14**。在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-desktop.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe desktop.py
```

桌面锁定文件已包含 Qt、连续计算、测试和打包所需依赖。预计算缓存严格匹配输入、内核、Python 与依赖版本；环境不同可能触发重新计算，不应改写摘要来强行复用。

### 源码工作台的关门演示

1. 在窗口右上方打开“更多”，选择“关门 A / B 演示”。小屏也可直接点击同名按钮。软件会依次回放同一场景的 A 和 B-v2。
2. 在地图下方的时间轴找到左门关闭的标记。将鼠标移到标记上查看门名和时刻，点击标记跳到关闭后的第一帧，右键可选“事件前”或“事件后”。如果对照还在进行中，点击“继续”完成两轮回放。
3. 对照完成后，地图下方显示两种策略的 T100 和用时差。小屏可直接用上方的策略下拉框在同一时刻切换 A 或 B-v2，也可在右侧视图下拉框中选“结果”查看曲线，再选“地图”返回。宽屏可在“结果表”标签页切换对照组或策略。点击地图旁的“终态”可查看所选策略的最后一帧。
4. 打开“导出”菜单，选“导出结果包”，选择目录并确认，保存所选运行的 JSON、CSV 和 HTML。运行文件正在保存时，可选“导出结果包（仅结果）”，这份包会保存为独立目录。要保存当前对照组的 HTML，选“导出对照报告”。

### 交接回放

1. 在地图上定位到要交接的时刻，再打开“导出”菜单，选“导出结果包（带回放轨迹）”。选择目标目录并确认。要交接 A/B 对照，请切换策略后各导出一份。
2. 发送或复制整个带 `_replay` 后缀的结果包目录。接收方在“更多”中选“打开历史结果”，进入该目录并打开 `result.json`。轨迹校验通过后，地图从导出时的时刻打开，就能拖动时间轴或跳转到出口事件。
3. 要复核 A/B 差值，请接着打开另一种策略的 `result.json`。输入一致时，工作台会建立对照组。选择要回看的策略，再打开“曲线”，上方会显示两种策略的 T100 和用时差。

查看历史结果时，可点击“返回当前运行”，或点击“用此场景新建仿真”准备一次新运行。更改正在运行或已暂停的任务设置后，点击“按新设置运行”才会采用新设置。进行中的现场重算被取消后，部分结果会出现在“最近运行”。如果关闭时还有未保存的结果，点击“另存”并选择目录可保存这些结果，也可选择“留在工作台”继续处理。

仅运行连续内核可安装 requirements-continuous.lock；普通格网内核使用 requirements-core.lock。新旧模型的空间单位与结果协议不同，不能混合比较。

## 验证

```powershell
# 分进程运行核心、连续桌面和旧格网桌面的测试
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_continuous_desktop.py --ignore=tests/test_desktop.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_continuous_desktop.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_desktop.py

# 实际窗口：10 场景 × 3 策略 × 2 模式
.\.venv\Scripts\python.exe desktop.py --check-matrix experiments/output/strategy-matrix

# 逐一采样 30 组完整回放的更新率
.\.venv\Scripts\python.exe desktop.py --profile-playback experiments/output/playback-performance
```

队友的开发机记录包含 313 项测试、31 项子测试和 60 组合启动/切换核验。Windows Qt 离屏采样约 30～41 FPS，中位数约 32 FPS。

## 重建轨迹与打包

```powershell
# 校验已有缓存，按需实际计算缺失组合，最多 3 个计算进程
.\.venv\Scripts\python.exe scripts/prepare_r62_playback.py

# 生成 dist/SafeFlow 和 Windows 压缩包
powershell -ExecutionPolicy Bypass -File packaging/build.ps1

# 重新制作带校验清单的 GitHub 上传包
.\.venv\Scripts\python.exe packaging/build_github_upload.py
```

完整原生库、库清单、构建补丁和第三方来源保留在 src/safeflow/continuous/native/ 与 third-party/。不要只复制部分运行资源。

## 目录

| 目录 | 内容 |
| --- | --- |
| src/safeflow/continuous | 连续模型、策略、诊断与原生适配 |
| src/safeflow/ui | Qt 工作台与格网编辑器 |
| scripts | 回放、独立实时计算、标定及演示核验 |
| scenarios | 场景、标定、历史样例和完整回放 |
| tests | 核心、协议、原生库和桌面测试 |
| packaging | Windows 构建与 GitHub 上传包工具 |
| experiments | 已保留的实验脚本、历史结果与回归基线 |
| docs | 当前说明、性能证据、历史交付与截图 |
| third-party | 第三方源码、补丁与许可 |

## 使用边界与资料

默认推荐最近出口 A；B-v1/B-v2 标为试验性策略。回放保留真实的停滞、超时和剩余人员，不能据单次对照宣布一般性优势。项目用于教学、仿真和算法研究；未完成实测人群标定，不用于建筑安全认证。

- [桌面操作说明](docs/desktop-guide.md)
- [R6.2 性能修复与验证](docs/member-b-delivery-r62.md)
- [验证数据](docs/desktop-r62-verification.json)
- [GitHub 上传与 Release 指南](docs/github-upload-guide.md)
- [Release 说明](docs/release-notes-r62.md)
- [第三方来源与许可](third-party/README.md)
- [历史 README](docs/archive/README-before-github-r62.md)

当前上传整理保留已有研究记录；部分历史报告依赖独立的上游实验附件，不能把它们当作本版本重新执行的证据。

成员 A 的 0.7.0 独立引擎及简易演示见[历史交付说明](docs/engine-delivery.md)和[对应发布附件](https://github.com/ke-ship-art/SmartEvac/releases/tag/engine-v0.7.0-continuous-v3)。仓库保留回归样例、原始实验和验收记录。R6.2 的 Windows 运行包附带当前桌面预设与 30 份回放。
