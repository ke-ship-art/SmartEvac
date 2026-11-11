# JuPedSim 批量同步扩展

上游为仓库保存的 JuPedSim 1.4.2 源码包。新增 sync_api.cpp 在同一原生库内实现 CFSM-v2 的批量坐标同步。未改写 CFSM-v2 的速度、邻居与墙体避让公式，也不跨 DLL 解读对象内部布局。

同步先检查人数、id、有限坐标并完成全部人员查找，再统一写入，失败不部分更新。调用者必须先执行扫掠圆与身体可通行检查。本项目在连续引擎中保留这些约束及逐步不变量检查。邻域索引由原生 iterate 在下一步开始时重建。

正式接入采用 reset_orientation=True，复现 continuous-v3 原先重建时的方向归零规则。保留方向历史属于单独的模型行为变更，当前版本未启用。

上游完整源码与依赖许可位于 ../sources/jupedsim-1.4.2.tar.gz，许可文本位于 ../LGPL-3.0.txt、../GPL-3.0.txt 及上游源码包。当前二进制摘要、原始源码与补丁摘要、配置记录在 ../../src/safeflow/continuous/native/library.json。Python 适配器与结果记录原生扩展构建身份。

需要重新构建时，在项目终端执行：

```powershell
.\.venv\Scripts\python.exe scripts/build_native_sync.py
```

脚本发现本机已有的 Visual Studio 2022 C++、CMake 与 Ninja，在项目 .cache 内构建，不安装软件或改系统配置。需先关闭使用该库的演示窗口。重新构建会更新库摘要，必须重新执行回归并生成匹配的缓存与验证记录。
