# HikingGIS 山地徒步路线景观分析

当前代码版本：**V2.17-RC11**。这是本地运行的二维路线分析、三维地形与景观分析系统。公开仓库不附带个人轨迹、本地空间目录或影像数据。

- **路线分析与双路线对比**：GPX 分段、剖面、坡度、爬升及时间统计。首尾时间跨度是记录跨度，不等同于实际徒步耗时。
- **在线底图**：二维与三维可选天地图，按当前视野加载；未配置或失败时保留离线界面。Key 由使用者按需配置，不随项目分发。二维和三维应在同一浏览器、同一地址与端口下复用浏览器设置。
- **三维与景观分析**：匹配本地 DEM 后可显示贴地轨迹、路线剖面、沿线飞行、视域、走廊及地形因子。匹配本地数据时可叠加 Sentinel-2、WorldCover；对齐不意味着三层覆盖相同，共同有效面积也不等于路线覆盖率。未匹配地形时仍可做二维分析。
- **遥感数据**：本地影像查询、预览和叠加。在线检索、下载需要配置与明确授权，不是底图平移、缩放时的自动下载。

## Windows 本机运行

需要 Node.js 22.12+ 和可安装后端锁定依赖的 Python。RC11 本机回归使用 Python 3.14。项目只监听回环地址。

在仓库根目录准备环境：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location frontend
npm ci
Set-Location ..
```

在仓库根目录启动及停止：

```powershell
.\scripts\windows\HikingGIS.ps1 -Action start -PythonExecutable (Resolve-Path .\.venv\Scripts\python.exe).Path
.\scripts\windows\HikingGIS.ps1 -Action stop -PythonExecutable (Resolve-Path .\.venv\Scripts\python.exe).Path
```

默认页面为 http://127.0.0.1:5173/，后端就绪检查为 http://127.0.0.1:8000/api/ready。也可分别在仓库根目录执行 `.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000`，在 `frontend` 执行 `npm run dev`。

使用自己的 GPX（不超过 10 MB），或使用项目附带的合成样例。新克隆默认不含 DEM、WorldCover、Sentinel-2、本机 GeoPackage 或第三方凭据，因此不会复现已配置样区的三维效果。卫星底图不是 DEM，也不能用来推断安全状况。

## 回归检查

- 前端（`frontend`）：`npm test`、`npm run build`、`npm run lint`。
- 后端（仓库根目录）：`$env:PYTHONPATH = (Resolve-Path .\backend).Path`，随后运行 `.\.venv\Scripts\python.exe -m pytest backend\tests -q`。依赖未公开 GPX 的用例会跳过。另有 4 项 RC10/RC11 本地样区集成测试，只有在单独准备兼容的空间目录与数据后，才设置 `$env:HIKINGGIS_TEST_LOCAL_SCENE = "1"` 运行；无需为公开仓库下载或上传私人数据。
- RC11 完成离线浏览器回归，用户已通过初验。天地图公开样点的二维和三维单瓦片均可解码显示；真实在线整幅视野及所有区域的覆盖和清晰度不在该结果的证明范围内。

[数据来源](data/SOURCES.md) · [项目规格](docs/PROJECT_SPEC.md) · [历史版本说明](docs/VERSION_CONTROL.md)
