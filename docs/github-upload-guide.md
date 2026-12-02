# R6.2 GitHub 仓库上传说明

本包是 R6.2 桌面工作台与 0.7.0 连续内核的源码快照，基于前次接入的上游 `6f0e895`。包含源码、测试、锁定依赖、构建脚本、场景、30 组完整回放、原生同步库及其源码/许可、当前界面截图和验证记录。不是全部上游实验附件的镜像。

## 先解压

上传包中的 `SmartEvac/` 是仓库根目录。应上传这个目录里面的内容，使 README.md、desktop.py、pyproject.toml 与 src/ 位于 GitHub 仓库根目录；不要把整个 ZIP 当成源码上传，也不要多嵌套一层 SmartEvac 文件夹。

包内没有 .git、.venv、本机缓存、构建目录和打包后的 exe。保留了当前 30 组演示轨迹，排除了过期的重复回放数据。公开文档的本机用户名路径及主机名已作脱敏，原始场景、轨迹、数值结果和逻辑摘要不变。

## 推荐：使用 GitHub Desktop

1. 使用 GitHub Desktop 克隆 `https://github.com/ke-ship-art/SmartEvac`。
2. 创建分支，例如 `delivery/r6.2-desktop`。
3. 将解压后 SmartEvac/ 内的文件和文件夹复制到该克隆目录，按相对路径合并，覆盖同名文件；保留克隆目录原有的 .git。
4. 检查修改列表，确认包含 .gitattributes、.gitignore、源码与完整场景，且不包含本机环境或运行输出。
5. 提交后推送该分支，再创建 Pull Request 合入主分支。远端若有本包之后的新改动，先在分支中比较和解决冲突。

本包不要求批量删除远端已有的历史研究资料。旧的回放目录不再被当前缓存键引用，可先保留，后续单独整理。

## 命令行方式

在一个新的本地目录克隆仓库：

```powershell
git clone https://github.com/ke-ship-art/SmartEvac.git SmartEvac-upload
cd SmartEvac-upload
git switch -c delivery/r6.2-desktop
```

随后手动将包内 SmartEvac/ 的内容复制到当前克隆目录，再执行：

```powershell
git status --short
git add --all
git diff --cached --stat
git commit -m "Deliver R6.2 desktop playback and isolated live simulation"
git push -u origin delivery/r6.2-desktop
```

上面的提交和推送由维护者执行；制作上传包时没有替你提交或推送。

## 大文件和网页上传

本包内每个仓库文件均小于 25 MiB，不需要额外配置 Git LFS。GitHub 网页上传的单文件上限为 25 MiB，每次最多 100 个文件；文件较多时建议用 GitHub Desktop 或 Git 命令行。若坚持网页上传，解压后分批上传文件，并保留完整目录结构和隐藏配置文件。[GitHub 官方文件上传说明](https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository)

## Windows 运行包放在哪里

已交付的 `SafeFlow-R6.2-Windows-x64.zip` 应作为 GitHub Release 附件单独上传，不要放入源码仓库根目录。当前基础修复 UI 验收更新使用标签 `desktop-r6.2-ui-acceptance-2026-12-02`，发布标题 `基础修复版（UI验收更新）`。发布说明可采用 [release-notes-r62.md](release-notes-r62.md)。它与内核版本 0.7.0 是两个不同的版本号。[GitHub 大文件与 Release 说明](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github)

## 上传后核对

- 根目录 `README.md` 正常显示，界面截图可以加载。
- `src/safeflow/continuous/native/` 同时包含 DLL 和 `library.json`。
- `scenarios/continuous/playback/` 中保留清单列出的当前活跃 30 组回放目录（切勿混入或修改换行格式；`.gitattributes` 确保核心源码与清单字节哈希稳定）。
- `dist/` 与 `build/` 已在 `.gitignore` 中忽略，`SafeFlow-R6.2-Windows-x64.zip`（及 `.sha256`）请作为 GitHub Release 附件上传，不要直接提交到源码分支。
- 若使用上传打包脚本，需保证 `docs/desktop-r62-verification.json` 中的 `engine_hash`、`source_hash` 与 `trajectory_inventory`（30 组键）已同步至当前源码，并在仓库根目录运行 `python packaging/build_github_upload.py` 与 `python packaging/verify_github_upload.py` 核对文件清单（脚本只依赖标准库）。
- 若需上传或忽略本地评审截图与草稿目录（如 `docs/ui-review-r*/`），请在提交前按需整理。安装、启动和测试命令见根目录 `README.md`。
