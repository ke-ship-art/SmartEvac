# SmartEvac / SafeFlow

人群疏散仿真与策略演示工作台。包含 **0.7.0 连续空间工作台（R6.2）** 与 **`conservative-v1` 离散格网编辑器**，面向 Windows x64。

提供米制与格网双引擎仿真、动态出口门牌与密度热力图、离场曲线、A / B-v2 策略对照、诊断视图（出口分配与人员改道直方图）、历史结果交接回放及离线 HTML 报告。默认启动连续空间「预计算回放」工作台，支持一键切换「现场重算」与「格网编辑器」。

![三出口关闭后的同秒回看：A/B 对照、左门状态与策略用时差](docs/images/r62-exit-closure.png)

<details>
<summary>更多当前界面截图（报告厅 300 人 / 策略对照 / 诊断视图 / 格网编辑器）</summary>

| 场景 | 界面截图 |
| --- | --- |
| 报告厅 300 人 · `B-v1` 预计算轨迹与密度热力图 | ![报告厅 300 人 B-v1](docs/images/r62-auditorium-b1.png) |
| 同输入 `nearest` / `B-v2` 策略对照 | ![A / B-v2 策略对照](docs/images/r62-strategy-comparison.png) |
| 诊断页出口分配统计与明细表 | ![诊断视图](docs/images/r62-diagnostics.png) |
| 格网场景编辑器多格出口分流 | ![格网编辑器多格出口分流](docs/images/grid-editor-multicell.png) |

</details>

## 当前版本特性（R6.2 整理版）

- **连续工作台（主界面）**：
  - 随仓库提供 10 个预设 × `B-v2` / `nearest` / `B-v1` 共 30 组完整预计算真实轨迹，大场景可直接按倍速与时间轴拖拽演示；「现场重算」采用独立子进程计算，保持界面响应。
  - 外置分道出口门牌与状态着色、地图下方时间轴菱形事件标记（点击跳转事件后首帧，右键切换事件前/后），宽屏/紧凑自适应切换；已精简冗余的出口时序横条，并修正诊断页改道次数柱状图在 `0 次` 处的居中对齐。
  - 在 [demo-config.json](scenarios/continuous/demo-config.json) 补齐 `0.5 m`、`1.0 m`、`1.5 m`、`2.0 m` 出口宽度的实测 `ServiceRate` 标定，确保多种出口宽度预设可直接「按新设置运行」；若加载自定义出口宽度且缺失标定，界面将切换为「待调整」并弹窗提示。
- **格网场景编辑器（`格网编辑器` / `--legacy`）**：
  - 支持绘制墙体、擦除、出口与随机人口生成、策略 A/B 对比、完整结果包与离线 HTML 导出；顶栏「重设」重载预设，控制区「重置」回到当前编辑地图的初始第 0 步。
  - 优化 `conservative-v1` 阻塞队列移动规则：当严格降距邻格全被占用时，允许在满足交替奇偶条件与单次连续侧移限制的前提下，向有空降通道的等距邻格侧移分流，充分利用双格/多格出口带宽（实测 42×30 报告厅 200 人策略 A `T100` 由 `91.5 s` 降至 `59.5 s`，同时保持排列不变性与相向通道 `stalled` 终止判定）。

## 直接使用 Windows 版

1. 在 [GitHub Release](https://github.com/ke-ship-art/SmartEvac/releases/tag/desktop-r6.2-ui-acceptance-2026-12-02) 下载 `SafeFlow-R6.2-Windows-x64.zip`。
2. 在资源管理器中右键点击压缩包，选择“全部解压缩”，然后点击“提取”。
3. 打开解压后的 `SafeFlow` 文件夹，双击 `SafeFlow.exe`。请保留同级 `_internal` 文件夹，无需安装 Python。

主界面右上角「格网编辑器」按钮可直接启动格网版；源码命令行也可传入 `--legacy` 打开格网编辑器。

## 从源码运行

已验证环境为 **Windows x64、Python 3.12.14**。在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-deps -r requirements-desktop.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\python.exe desktop.py          # 启动连续空间工作台 R6.2
.\.venv\Scripts\python.exe desktop.py --legacy # 启动格网场景编辑器
```

桌面锁定文件已包含 Qt、连续计算、测试和打包所需依赖。预计算缓存严格匹配输入、内核（`engine_hash`）、Python 与依赖版本；代码或参数改动后应重新生成缓存。

### 工作台的关门演示与策略对照

1. 点击窗口右上方的 `关门 A / B-v2 演示`（小屏可在 `··· 更多` 中打开），软件会依次播放同一三出口关闭场景的 `nearest` 与 `B-v2`。
2. 拖动地图下方时间轴可回看任意时刻；点击或右键点击时间轴上的菱形事件标记可跳至「事件前」或「事件后」。完整记录可在 `··· 更多` → `查看全部出口事件` 查看。
3. 对照完成后，结果表与曲线上方显示两种策略的 T100 与用时差；可在 `结果表` 或小屏 `地图 / 结果 / 诊断` 选择器中切换对比，点击 `终态` 查看所选策略最后一帧。
4. 在监控栏 `导出` 菜单可保存 `导出结果包`（JSON/CSV/HTML）、`导出结果包（仅结果）`、带轨迹的 `导出结果包（带回放轨迹）`、`导出对照回放包` 与 `导出对照报告`。

### 交接回放

1. 定位到目标时刻后，选择 `导出` → `导出结果包（带回放轨迹）` 或 `导出对照回放包`。
2. 接收方解压/打开整个文件夹后，在工作台 `··· 更多` 中选择 `打开历史结果或对照回放包`，打开目录下的 `result.json` 或 `comparison.json`，即可恢复至导出时刻并继续沿时间轴核对。

仅运行连续内核可安装 `requirements-continuous.lock`；普通格网内核使用 `requirements-core.lock`。两种模型的空间单位与结果协议不同，不能直接混用比较。

## 验证

当前代码基线在 **Windows x64（Python 3.12.14，Qt `offscreen` 离屏模式）** 下完成分组测试与端到端冒烟检查：

```powershell
# 分进程运行非 UI 核心/协议/原生测试（262 passed, 31 subtests passed）
python -m pytest -q tests --ignore=tests/test_desktop.py --ignore=tests/test_demo_playback.py --ignore=tests/test_continuous_desktop.py

# 格网桌面与回放测试（33 passed）
python -m pytest -q tests/test_desktop.py tests/test_demo_playback.py

# 连续工作台桌面测试（57 passed）
python -m pytest -q tests/test_continuous_desktop.py

# 三项无界面/离屏端到端冒烟与展示链路（均退出 0）
python desktop.py --smoke-test <临时目录>
python desktop.py --continuous-smoke <临时目录>
python desktop.py --showcase <临时目录>
```

> 独立打包验证（解压 `dist/SafeFlow-R6.2-Windows-x64.zip` 并在 Qt `offscreen` 下执行 `SafeFlow.exe --profile-playback`）：全部 30 组预设命中预计算缓存，观察更新率 `47.44～57.89 FPS`（中位数 `52.77 FPS`），完整校验数据见 [验证数据](docs/desktop-r62-verification.json)。

## 重建轨迹与打包

```powershell
# 校验并按需重算当前引擎对应的 30 组回放轨迹（最多 3 个计算进程）
python scripts/prepare_r62_playback.py

# 生成 dist/SafeFlow 与 Windows 压缩包（及 .sha256；支持 -PythonExe 指定解释器）
powershell -ExecutionPolicy Bypass -File packaging/build.ps1

# 制作带 SHA-256 清单的 GitHub 源码上传快照包
python packaging/build_github_upload.py
```

`packaging/SafeFlow.spec` 会按当前 `engine_hash` 精确筛选并只打入活跃的 30 组预计算轨迹缓存。完整原生库、库清单、构建补丁和第三方来源保留在 `src/safeflow/continuous/native/` 与 `third-party/`，请完整保留。

## 目录

| 目录 | 内容 |
| --- | --- |
| `src/safeflow/core` | `conservative-v1` 格网模型、人口生成与路径场 |
| `src/safeflow/continuous` | 连续模型、策略、诊断与原生同步库适配 |
| `src/safeflow/application` | 场景构造、服务率标定与实验矩阵调度 |
| `src/safeflow/storage` | JSON/CSV/协议编解码与结构校验 |
| `src/safeflow/ui` | Qt 全景连续工作台与离散格网编辑器 |
| `scripts` | 回放、独立实时计算、标定与演示验证脚本 |
| `scenarios` | 预设场景、标定配置、对照样例与完整回放缓存 |
| `tests` | 核心、连续、协议、原生库与桌面 UI 测试 |
| `packaging` | PyInstaller Windows 构建与 GitHub 上传快照工具 |
| `experiments` | 历史实验脚本、结果与回归基线 |
| `docs` | 使用说明、模型文档、发布说明、校验数据与截图 |
| `third-party` | 第三方源码、补丁与许可 |

## 使用边界与资料

默认推荐对比 `nearest` 与 `B-v2`（`B-v1` / `B-v2` 标为试验性策略）。回放与实时运行均保留真实的停滞、超时和剩余人员，不能仅凭单次对照宣布一般性策略优势；未完成实测人群标定，项目仅用于教学、仿真和算法研究，不用于建筑或消防安全认证。

- [桌面操作说明](docs/desktop-guide.md)
- [核心格网模型说明](docs/model.md)
- [连续空间引擎说明](docs/continuous-model.md)
- [R6.2 性能修复与验证说明](docs/member-b-delivery-r62.md)
- [验证数据](docs/desktop-r62-verification.json)
- [GitHub 上传与 Release 指南](docs/github-upload-guide.md)
- [Release 说明](docs/release-notes-r62.md)
- [第三方来源与许可](third-party/README.md)
- [历史 README](docs/archive/README-before-github-r62.md)
