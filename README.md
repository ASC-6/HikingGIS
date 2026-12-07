# HikingGIS 山地徒步路线景观分析

融合遥感与三维 GIS 的本机应用，支持 GPX 二维与剖面分析、本地 DEM 三维场景、Sentinel-2、景观空间图层和 GeoPackage 数据管理。当前工作版本已接入 PC 双路线对比，最近一次开发任务为 `V2.13.0-PC-ROUTE-COMPARE-01`。用户实际试用后的问题正在收集。 [Muse 审阅指引](docs/MUSE_REVIEW.md)

## 使用

1. 启动下方前后端，打开 [本地工作台](http://127.0.0.1:5173/)。
2. 首页选择“导入 GPX 路线”，文件不超过 10 MB。可选择本机 `data/raw/wugongshan-original.gpx`；它与其他文件走完全相同的导入流程。
3. 路线分析展示当前文件的名称、日期、分段轨迹、指标和剖面。无名称时使用文件名，不默认命名为武功山。
4. 地图滚轮缩放、拖动平移、按钮复位；获得焦点后也可用方向键和 + / −。悬停高程曲线或坡度色带定位地图，点击轨迹附近定位同段有效剖面样点，最高/最低点卡片可定位两者。
5. 图表支持“叠加 / 仅高程 / 仅坡度”，右侧圆环按有效坡度区间的水平距离统计。“详细指标与数据质量”提供完整口径和缺失原因。
6. 地图右上角“全屏展示”进入沉浸布局，分析区以 380 ms 动画收拢成底部居中浮层；可收起分析、退出或按 Esc。浏览器拒绝 Fullscreen API 时自动使用 CSS 沉浸回退。尊重减少动态效果偏好。
7. PC 主导航选择「双路线对比」，分别导入两条 GPX。里程、爬升下降、有效高程极值和覆盖率按同一口径比较，差值为 B−A。对比页的清空和替换只影响对应槽位。 [合成样例和复现流程](docs/MUSE_REVIEW.md#从二维路线开始复现)

切换模块保持当前数据、图表模式与地图视图。刷新仅恢复保存的 `currentTrackId`，重新请求并验证数据；后端重启后内存 ID 失效，会清除旧指标并提示重新导入。网页重新获得可见状态时也会复核。浏览器未刷新、未重新变为可见时，不会实时探测后端进程重启。

三维场景会自动检查当前路线与本地 DEM，发现唯一兼容网格时显示真实地表和贴地轨迹。TIN、Sentinel-2 和高程查询位于三维页。景观分析支持地形因子、视域、走廊和 WorldCover，可按提示显式保存成果。无匹配 DEM 的路线仍可用二维分析。

「遥感数据」支持生成路线 AOI、核对发送范围、授权检索 Sentinel-2 L2A、选择候选及管理本机下载和真彩色产品。三维、景观与遥感工作台均可收起控制面板。审阅快照使用本机合成数据，约束见 [审阅指引](docs/MUSE_REVIEW.md)。

## 本机启动

在项目根目录运行 [Windows 一键启动脚本](scripts/windows/README.md)。

```powershell
.\scripts\windows\HikingGIS.ps1 -Action start
```

默认由启动器管理 5173 与 8000 端口。后端 `/api/health` 表示进程存活，`/api/ready` 检查空间目录是否就绪；目录损坏、版本和权限问题各有明确提示。旧托管后端缺少就绪接口时，用同一启动器 `stop`、`start` 切换到当前服务。进程内未保存轨迹需要重新导入，已保存路线可从三维数据目录重新读取。

手动调试时，两个 PowerShell 终端分别执行：

```powershell
# 终端一：后端，工作目录为项目根目录
Set-Location E:\1HikingGIS
$env:PYTHONPATH='E:\1HikingGIS\backend\.deps;E:\1HikingGIS\backend'
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
# 终端二：前端
Set-Location E:\1HikingGIS\frontend
npm run dev
```

健康检查：[FastAPI health](http://127.0.0.1:8000/api/health)。更新后端代码后需重启；不要双击 `index.html`。服务不会随电脑启动自动运行。

新机器使用 Node.js 22.12+、Python 3.11+：前端 `npm ci`；后端创建项目虚拟环境并 `python -m pip install -r requirements.txt`。依赖锁文件本轮未修改。本机 Node 22.11.0 构建成功但低于 Vite 声明下限，仍有版本警告；本轮未修改系统环境。

## 数据与计算

- GPX 经纬度为 WGS84 / EPSG:4326；距离为 WGS84 椭球水平测地线，单位 m/km，段间距离不计。无效坐标造成的记录中断拆段，不连接两侧记录。
- 每段独立 20 m 重采样，5 点中值滤波，单次相邻高差绝对值达到 3 m 才计入爬升/下降。保留旧算法：连续小于 3 m 的缓坡不会累积后判阈值。
- 极值来自处理后剖面；GPS 高程单位 m，垂直基准未声明，不冒充 DEM。坡度为相邻有效高差 / 水平距离 ×100%，API 保留两位小数；分类使用返回的坡度值。
- 上坡 ≥ +5%，平路 −5% < 坡度 < +5%，下坡 ≤ −5%。圆环分母为有效区间水平距离；显示占比使用 0.1% 最大余数分配，合计 100%。无有效区间时占比不可用，不把缺失归为平路。
- 平均坡度为按有效水平距离加权的绝对坡度；最大坡度为有效区间最大绝对值，同时保留最大上/下坡位置。有效高程覆盖率按样点数，坡度覆盖率按水平长度。
- 二维底图在整条路线落于本地 Sentinel-2 范围时使用影像，跨边界或覆盖外仍可查看独立轨迹。三维纹理按真实像元外边界贴合 DEM，覆盖外和透明像元保留地形底色。
- 来源、许可、坐标系、分辨率与获取日期见 [数据来源记录](data/SOURCES.md) 和本地影像元数据。
- `backend/tests/fixtures/v2-other-region.gpx` 是明确标注的合成验证文件，不是真实徒步记录或公开演示入口。

## API

- `POST /api/tracks/import`：本机导入，返回 `track_id`。
- `POST /api/tracks/compare`：分析一个对比槽位的本地 GPX，返回 20 m 统计摘要。每个槽位独立调用。
- `GET /api/tracks/{track_id}`：分段几何、名称、日期、范围和真实 Waypoint。
- `GET /api/tracks/{track_id}/analysis?spacing_m=20&elevation_source=gpx`：同 ID 的剖面、统计、极值位置、坡度汇总与覆盖率。
- `GET /api/route-imagery`、`/api/route-imagery/image`：本地影像及元数据，损坏时明确错误并回退。
- `GET /api/viewpoints`：读取已有真实本地用户标注，当前页面按视图范围显示；未新增标注编辑模块。
- 原 `/api/local-route` 仅保留为后端兼容接口，前端已完全解除引用。
- `/api/terrain/` 提供本地候选、网格、贴地与高程。 `/api/landscape/` 提供分析和成果，`/api/catalog/` 提供本地目录。启动后可在 [OpenAPI](http://127.0.0.1:8000/docs) 查看实际接口。
- `POST /api/landscape/line-of-sight` 使用已登记的本地 DEM。请求字段包括 `dataset_id`、`from`、`to`、可空的 `spacing_m`。两端各传 WGS84 `longitude`、`latitude` 和相对地表的 `height_offset_m`（0–100 m）。水平距离上限 20 km，默认间距由 DEM 像元的地面尺寸决定。
- 通视响应包含 `visible`、首个遮挡点、地形和视线采样、水平距离、B 减 A 的端点高差、实际间距及 DEM 垂直基准。路径缺值时 `visible` 为 `null`。端点缺值或源 DEM 无法核验返回 409，参数无效、超距或超采样预算返回 422。结果未考虑曲率、折射、植被和建筑物，不能作为安全结论。
- `GET /api/landscape/artifacts/{artifact_id}` 默认提供原有下载格式。使用 `Accept: application/vnd.hikinggis.scene+json` 可读取校验过的视域或走廊显示数据，读取成果无需重新计算。

## 检查与交付

前端目录运行：`npm run lint`、`npm run typecheck`、`npm test`、`npm run build`。

根目录设置上述 `PYTHONPATH` 后运行：`python -m ruff check backend/app backend/tests`、`python -m pytest backend/tests -q`。

最新审阅与复现流程见 [Muse 审阅指引](docs/MUSE_REVIEW.md)，开发范围见 [PC 双路线开发任务书](docs/HikingGIS_V2.13.0-PC-ROUTE-COMPARE-01_Taskbook.md)。历史二维交付见 [V2.0 交付报告](docs/v2/DELIVERY_REPORT.md) 和 [测试报告](docs/v2/TEST_REPORT.md)。

个人原始轨迹、实际空间数据和运行截图仅供本机使用。审阅可使用内附的人工合成 GPX。分析用于行前探索。

## 版本、备份与项目目录

- [版本与备份操作说明](docs/VERSION_CONTROL.md)：提交、同步、查看历史和恢复快照。
- [可视化目录树](docs/PROJECT_TREE.html)：下载到本地打开，可搜索、展开和收起。
- [文本目录树](docs/PROJECT_TREE.md)：可直接在 GitHub 阅读。
- Git 标签 `v2.0-baseline` 保留历史二维基线。完整私人数据快照位于本机 `backups/`。
