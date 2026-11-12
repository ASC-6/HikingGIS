# 版本管理建立与验证记录

日期：2026-11-12。范围：本地 Git、私有仓库同步准备、目录树与可恢复备份；V2 人工验收按用户要求暂缓，本轮不改业务逻辑。

## 版本与文件

- 初始代码提交：`e433f17c1a06ce2e3a8cfc5e300f641a5a02a788`，标签 `v2.0-baseline`，分支 `main`。
- 署名：`ASC-6 <122955516+ASC-6@users.noreply.github.com>`，仅配置当前仓库。
- `.gitignore` 排除私有数据、用户标注、截图、敏感历史报告、密钥、依赖、缓存和备份；`.gitattributes` 声明文本换行。
- `scripts/check-version-files.py` 检查暂存文件的受限路径和常见密钥，不输出密钥。它是人工提交前运行的辅助检查，未安装自动 Git hook，也不能代替差异审查。
- `scripts/generate-project-tree.py` 生成 `PROJECT_TREE.md` 和离线可搜索的 `PROJECT_TREE.html`。
- `scripts/backup-project.py` 生成带逐项 SHA256 的本地完整快照及 Git bundle。
- 操作说明：`VERSION_CONTROL.md`。既有改前快照继续保留。

## 实际执行与结果

| 命令或验证 | 结果 |
| --- | --- |
| `git --version` | 2.55.0.windows.5 |
| `python scripts/generate-project-tree.py` | 两种目录树生成成功；私有目录不展开，未列出个人 GPX 文件 |
| `python -m py_compile`（三项新增 Python 脚本） | 通过 |
| Ruff（后端、测试、三项新增脚本） | 通过 |
| 目录 HTML 内容检查、内联脚本 `node --check` | 通过；未完成浏览器交互预览 |
| `python scripts/check-version-files.py`（初始提交前） | 144 个暂存文件通过；data 仅有 SOURCES.md，GPX 仅有合成测试夹具 |
| 前端 `npm run lint`、`npm run typecheck`、`npm test` | 全部通过，6 个测试文件 / 16 项测试 |
| 后端 `python -m pytest backend/tests -q` | 23 项通过，1 条既有 Starlette/AnyIO 弃用警告 |
| 原始数据 SHA256 对照改前清单 | 14 个文件全部不变 |
| `python scripts/backup-project.py --label v2.0-baseline --with-git` | 170 个文件，ZIP 约 118.44 MiB，归档和源文件逐项校验通过，bundle verify 通过 |
| 在独立目录 clone bundle、解压 ZIP、逐项 SHA256、`git fsck --full` | 全部通过；Git HEAD 与基线一致 |

完整首次备份：`backups/2026-11-12_095944_v2.0-baseline/`。实际解压恢复副本位于其中的 `restore-check/`；复核记录为 `RESTORE_TEST.json`。恢复过程中发现 Windows 换行造成的索引状态差异：内容 diff 为空，在副本 `git add --renormalize .` 后工作区干净；所有原始字节 SHA256 仍一致。

初次密钥扫描将第三方 Skill 中微软文档 URL 的 `task-...` 子串误判为 `sk-...`；已添加前导边界，修复误报，保留第三方源文件。全库 `git diff --check` 提示第三方 Skill 既有尾随空格及任务书 Markdown 双空格换行，本轮未改动这些原始文件；本轮新增改动检查通过。

本轮未重新进行产品构建和 V2 浏览器验收，既有结果见 `v2/TEST_REPORT.md`。前端 Node/Vite 版本提示、原生全屏及完整人工验收限制继续保留。

## 远端状态

用户完成 Git Credential Manager 设备授权后，通过 GitHub 官方 API 确认登录账号为 `ASC-6`。检查时 `ASC-6/HikingGIS` 已存在且为私有空仓库，直接复用，未覆盖任何远端提交。

已原子推送 `main` 与 `v2.0-baseline`，并通过 `git ls-remote` 核对：首次上传的 main 为 `8d91af41e4e668154c8ef0e9adf058d063396f63`；标签解引用为基线 `e433f17c1a06ce2e3a8cfc5e300f641a5a02a788`。本记录随后作为独立文档提交同步，不移动基线标签。

仓库地址：https://github.com/ASC-6/HikingGIS 。GitHub 连接器对该新私有仓库仍返回 404，因此使用本机已授权的 Git 与官方 API 完成操作和验证；未扩大连接器权限。登录凭据由 Git Credential Manager 管理，不写入仓库或远程 URL。

本次联网命令临时使用本机已有代理 `http://127.0.0.1:7897`，没有修改系统或全局 Git 配置。网络需要代理时，可将日常推送改为 `git -c http.proxy=http://127.0.0.1:7897 push origin main`；代理关闭或端口变化后须按实际网络调整。
