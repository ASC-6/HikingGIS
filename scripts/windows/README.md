# HikingGIS 本机启动入口

桌面双击 **HikingGIS**：检查并复用已就绪的服务，只启动缺少的服务，前后端就绪后打开浏览器。双击 **停止 HikingGIS**：只关闭本启动器创建的服务及其子进程。网页关闭后服务继续运行。

首次安装桌面快捷方式：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File E:\1HikingGIS\scripts\windows\Install-Shortcuts.ps1
```

命令行使用：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File E:\1HikingGIS\scripts\windows\HikingGIS.ps1 -Action start
powershell -NoProfile -ExecutionPolicy Bypass -File E:\1HikingGIS\scripts\windows\HikingGIS.ps1 -Action status
powershell -NoProfile -ExecutionPolicy Bypass -File E:\1HikingGIS\scripts\windows\HikingGIS.ps1 -Action stop
```

`-NoBrowser` 可用于无浏览器测试；`-Quiet` 避免错误时等待回车。默认地址为 `http://127.0.0.1:5173/`，后端为 `127.0.0.1:8000`。额外端口参数仅用于启动器隔离测试，当前后端 CORS 只允许现有 5173 前端，不能把任意测试端口当作完整应用配置。

解释器优先级为命令行显式 `-PythonExecutable`、项目 `.venv/Scripts/python.exe`、PATH 顺序中首个有效候选。显式值应为单个现有 `.exe` 的绝对路径。PATH 查找跳过 Microsoft WindowsApps 执行别名。`.env`、`py.exe` 和独立的 Python 环境变量不参与选择。后端沿用 `backend/.deps` 和 `backend` 的进程内 PYTHONPATH。前端调用项目安装的 Vite，启用 HMR 和 strictPort；后端启用 Uvicorn reload，监控 `backend/app`。依赖缺失时在操作窗口提示。

本地状态、`action-*.log` 操作记录和各服务日志位于 `backend/storage/launcher/5173-8000/`，受现有 Git 忽略规则保护。操作记录保留解释器来源、选中的单个文件路径、版本、启动器参数数组和失败阶段。每个实例有独立 worker 和 Windows Job Object。子进程加入 Job 后才执行。停止前校验项目、端口对、服务角色、实例和进程创建时间，再复核本次 worker 回执，由 worker 关闭自身 Job。并发启停按端口对串行化。worker 异常退出时 Windows 回收该 Job 的子进程。

端口已有服务时，先核对 Windows 监听进程和已登记实例的 Job，再探测应用。当前工作树的另一端口对已有就绪后端时，可以借用该后端。停止借用方只关闭自己拥有的前端。旧版状态、手动服务或另一工作树的进程若无法验证实例归属，启动会报告端口冲突，既有进程继续运行。

后端先通过健康检查，再使用只读连接检查 `GET /api/ready`。空间目录指工作树内的 `data/catalog/hikinggis.gpkg`，位置按服务模块解析。目录占用会有界重试。接口和日志区分文件缺失、拒绝访问、SQLite 打开失败、只读写入失败、版本不兼容和文件损坏。故障时可按操作日志中的 `/api/ready` 错误码定位，再用相同实例的后端日志核对调用位置。应使用桌面账户核对该文件的访问权。若服务已就绪而浏览器打开失败，可手动访问窗口显示的地址。停止后端会使内存中的导入记录失效，页面会提示重新导入 GPX 或读取已保存路线。

快捷方式可重复安装。安装器使用当前账户的 Windows 桌面位置，包含由 OneDrive 重定向的桌面。字段一致时直接复用原链接，只为缺失入口创建新链接。第二条写入失败时撤销本次新建的第一条。发现同名冲突时先核对实际桌面目录和原链接，备份并取得写入授权。可用 `-Destination` 显式指定已核对的目录，或在项目内临时目录试装。项目在本机回环地址提供服务。PowerShell 执行策略参数只对当前进程生效。
