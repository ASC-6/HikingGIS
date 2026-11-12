# HikingGIS 版本与备份

本项目从 2026-11-12 建立 Git 版本历史。`v2.0-baseline` 是当前代码的保存点，不表示 V2 人工验收通过；此前的文件快照继续保留在 `backups/`，没有虚构历史提交。

## 三种保存方式

| 保存方式 | 保存内容 | 使用时机 |
| --- | --- | --- |
| 本地 Git | 代码、合成测试、锁文件、非敏感文档、设计 Skills | 每完成一个可说明的改动 |
| [GitHub 私有仓库](https://github.com/ASC-6/HikingGIS) | 已推送的 Git 历史 | 提交后同步，防止仅保存在本机 |
| `backups/` 完整快照 | 代码、个人 GPX、栅格、截图、本地配置；可附 Git bundle | 大改前、阶段完成后 |

真实 GPX、栅格、用户标注、密钥、截图、含个人记录时间的历史状态文档和轨迹指纹报告不进入 Git，即使仓库是私有的。依赖与缓存可重新安装，不打入快照。磁盘上的备份无法抵御同一磁盘损坏，重要快照应另外复制到自己的移动硬盘等受控存储。

## 平时怎么保存一个版本

在 PowerShell 中进入 `E:\1HikingGIS`：

```powershell
git status
python scripts/generate-project-tree.py
git add .
python scripts/check-version-files.py
git diff --cached --stat
git diff --cached
git commit -m "说明本次修改的功能与原因"
git push origin main
```

检查脚本非零退出时先处理问题，不要继续提交。脚本拦截敏感目录与常见密钥格式，但无法识别所有隐私内容；仍须查看暂存差异。不要用 `git add -f` 强行加入被忽略文件。新增真实数据时先确认其目录是否已忽略。

提交署名只配置在当前项目：`ASC-6 <122955516+ASC-6@users.noreply.github.com>`。GitHub 登录凭据由 Git Credential Manager 管理，不写进项目；不要把 token 放在远程地址或聊天里。

目录树：[可搜索 HTML](PROJECT_TREE.html)（本地双击打开）与 [文本版本](PROJECT_TREE.md)。GitHub 不直接运行 HTML 的交互脚本，可在线查看 Markdown 版本。目录变化后重新生成。

## 查看和恢复旧代码

```powershell
git log --oneline --decorate --graph --all
git show v2.0-baseline --stat
git diff v2.0-baseline..main -- frontend/src
```

建议先在新目录恢复，保留当前工作目录：

```powershell
git clone E:\1HikingGIS E:\HikingGIS-restore
git -C E:\HikingGIS-restore switch --detach v2.0-baseline
```

恢复目录必须尚不存在。Git 只恢复已提交文件，不恢复被忽略的个人数据。需要撤销已提交的某次改动时，在工作区干净并确认目标提交后使用 `git revert 提交编号`，保留撤销记录；不要随意 `reset --hard` 或强制推送。

## 完整快照与校验

```powershell
python scripts/backup-project.py --label before-next-change --with-git
```

脚本创建独立时间戳目录，输出 `project-snapshot.zip`、`manifest.json`、`VERIFIED.txt` 和 `repository.bundle`。它逐项校验归档及源文件 SHA256；任何失败都返回非零退出码，此时不要把该目录当作成功备份。完整快照包含私人数据及可能存在的 `.env`，只能保存在自己的受控存储，不上传仓库。

恢复步骤：

1. 将 ZIP 解压到新的空目录，避免覆盖现有项目；用 manifest 中每项 SHA256 校验文件。
2. 如需 Git 历史，先 `git clone 路径/repository.bundle 新目录`，再把 ZIP 解压到该克隆目录，补回未入 Git 的数据与配置。
3. 按 README 重建依赖、启动服务并运行测试。bundle 不包含本机 Git 配置、凭据、未提交改动及私有数据；ZIP 才保存当时的工作文件。

Windows 下 ZIP 保留原始换行，Git 克隆会按 `.gitattributes` 转换换行。覆盖后如果 `git status` 显示修改而 `git diff` 无内容变化，可在恢复副本运行 `git add --renormalize .` 更新索引，再检查 `git diff --cached`；不要对有实际待保存修改的主工作目录盲目执行。

当前完整备份不包含 `node_modules`、`.venv`、`.deps`、`dist`、浏览器配置、日志和缓存。它是可重建的项目快照，不是操作系统镜像。

## 新电脑与私有仓库

使用具有仓库访问权的 GitHub 账号登录后运行：

```powershell
git clone https://github.com/ASC-6/HikingGIS.git
```

按 README 安装依赖。真实 GPX、影像及配置需要从本地快照单独恢复；仅克隆仓库不能获得你的私有数据。2026-11-12 已确认仓库为私有，并推送 main 和 v2.0-baseline；详见 [建立与验证记录](VERSION_SETUP_REPORT.md)。

本机本次连接 GitHub 使用已有代理，未修改全局 Git 配置。普通 `git push` 无法连通时，在原代理已开启且端口仍为 7897 的前提下，可运行：

```powershell
git -c http.proxy=http://127.0.0.1:7897 push origin main
```

该设置只影响这一次命令，不会开启代理或更改系统网络。若代理地址变化，使用实际地址。
