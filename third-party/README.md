# 第三方来源

便携包采用 Python 3.14.5 官方 Windows x64 嵌入式发行版。原始 `LICENSE.txt` 位于 `runtime`，已下载的官方运行时和依赖文件名、来源与 SHA-256 见 `scripts/runtime-assets.json`。运行时校验值与官方发行页面一致。[Python 3.14.5](https://www.python.org/downloads/release/python-3145/)

五个计算依赖为 NumPy 2.4.6、Shapely 2.2.0、JuPedSim 1.4.2、Deprecated 1.2.18 和 wrapt 1.17.3。便携包的 `wheelhouse` 保留原始 wheel，内容安装在 `runtime/Lib/site-packages`，各自的 `.dist-info` 目录保留原始许可证及元数据。

动态演示使用 Python 标准库 Tkinter。其 Python 模块、扩展及 Tcl/Tk 文件取自本机相同版本的 Python 3.14.5 安装，文件摘要记录在 `tkinter-runtime.json`。原始 Python 许可位于 `runtime/LICENSE.txt`，Tk 许可保留在 `runtime/tcl/tk8.6/license.terms`，Tcl 8.6.15 官方许可保存在 `TCL-LICENSE.txt` 和 `runtime/tcl/LICENSE-TCL.txt`。[Tcl 原始许可](https://github.com/tcltk/tcl/blob/core-8-6-15/license.terms)

Tcl 所用的 `zlib1.dll` 同样取自该 Python 安装，运行库版本为 1.3.1，对应原始许可证保存在 `ZLIB-LICENSE.txt`。[zlib 原始许可](https://github.com/madler/zlib/blob/v1.3.1/LICENSE)

`runtime/MSVCP140.dll` 取自 Shapely wheel 附带的 C++ 运行库，字节保持原样，SHA-256 见 `scripts/runtime-assets.json`。其原始许可说明保留在 `runtime/Lib/site-packages/shapely-2.2.0.dist-info/licenses/LICENSE_win32`。应用本地部署规则见 Microsoft 的组件部署说明。[Microsoft DLL 部署说明](https://learn.microsoft.com/en-us/cpp/windows/determining-which-dlls-to-redistribute?view=msvc-170)

JuPedSim 使用 LGPL-3.0-or-later，包含 CFSM-v2 连续运动实现。`sources/jupedsim-1.4.2.tar.gz` 是与 wheel 对应的官方源码发行包，包含其第三方代码及构建说明。`LGPL-3.0.txt` 和 `GPL-3.0.txt` 从该官方源码所附完整许可文本提取，原始许可仍保留在源码包内。[JuPedSim 源码](https://github.com/PedestrianDynamics/jupedsim/tree/v1.4.2)

Shapely wheel 使用 GEOS 3.14.1，其 LGPL 许可文本保留在 wheel 和 `GEOS-COPYING.txt` 中。`sources/geos-3.14.1.tar.bz2` 保留对应 GEOS 官方源代码。[GEOS 源码发行目录](https://download.osgeo.org/geos/)

`sources/sha256.json` 记录对应源码包的完整性摘要。源代码发行包内的依赖许可证、构建脚本与说明一同保留。便携运行采用可替换的独立第三方模块。修改或重新构建时应保留相关许可和来源，替换兼容版本的模块后重新运行验收。

SmartEvac 自研部分包括场景转换、身体与墙体路径校验、运动约束、局部退让、出口分配与事件、指标、诊断、配对实验和交付校验。JuPedSim 提供底层连续运动模型，参赛材料应按此说明技术组成。

0.6.2 连续引擎采用 JuPedSim 1.4.2 的项目内批量位置同步构建。补丁与构建说明在 safeflow-jupedsim-sync，二进制及摘要位于 src/safeflow/continuous/native。原模型公式与 continuous-v3 方向处理保持兼容，结果另记录同步构建身份。上游源码及全部原有许可证仍随交付保留。
