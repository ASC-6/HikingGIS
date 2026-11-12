# HikingGIS 路线分析 V2.0

融合遥感与三维 GIS 的山地徒步路线景观分析系统。本轮交付为 **真实 GPX 路线分析 V2.0**；当前地图是二维 SVG 遥感叠加视图，未开发三维地形、景观评分、全国影像或新数据库。

## 使用

1. 启动下方前后端，打开 [本地工作台](http://127.0.0.1:5173/)。
2. 首页选择“导入 GPX 路线”，文件不超过 10 MB。可选择本机 `data/raw/wugongshan-original.gpx`；它与其他文件走完全相同的导入流程。
3. 路线分析展示当前文件的名称、日期、分段轨迹、指标和剖面。无名称时使用文件名，不默认命名为武功山。
4. 地图滚轮缩放、拖动平移、按钮复位；获得焦点后也可用方向键和 + / −。悬停高程曲线或坡度色带定位地图，点击轨迹附近定位同段有效剖面样点，最高/最低点卡片可定位两者。
5. 图表支持“叠加 / 仅高程 / 仅坡度”，右侧圆环按有效坡度区间的水平距离统计。“详细指标与数据质量”提供完整口径和缺失原因。
6. 地图右上角“全屏展示”进入沉浸布局，分析区以 380 ms 动画收拢成底部居中浮层；可收起分析、退出或按 Esc。浏览器拒绝 Fullscreen API 时自动使用 CSS 沉浸回退。尊重减少动态效果偏好。

切换模块保持当前数据、图表模式与地图视图。刷新仅恢复保存的 `currentTrackId`，重新请求并验证数据；后端重启后内存 ID 失效，会清除旧指标并提示重新导入。网页重新获得可见状态时也会复核。浏览器未刷新、未重新变为可见时，不会实时探测后端进程重启。

三维场景仍留空；遥感、景观评价和导出保留入口及未接入提示，旧虚构统计面板已移除。

## 本机启动

现有本机依赖可直接使用，无需重装。两个 PowerShell 终端分别执行：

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
- 本地 Sentinel-2 影像仅在整条轨迹完全落于元数据真实边界内时使用；跨边界或覆盖外显示独立轨迹视图。没有下载全国影像或向第三方上传个人轨迹。
- 来源、许可、坐标系、分辨率与获取日期见 `data/SOURCES.md` 和 `data/remote_sensing/wugongshan/autumn-rgb.json`。原始 GPX、Sentinel-2、WorldCover、元数据及来源记录本轮哈希均不变。
- `backend/tests/fixtures/v2-other-region.gpx` 是明确标注的合成验证文件，不是真实徒步记录或公开演示入口。

## API

- `POST /api/tracks/import`：本机导入，返回 `track_id`。
- `GET /api/tracks/{track_id}`：分段几何、名称、日期、范围和真实 Waypoint。
- `GET /api/tracks/{track_id}/analysis?spacing_m=20&elevation_source=gpx`：同 ID 的剖面、统计、极值位置、坡度汇总与覆盖率。
- `GET /api/route-imagery`、`/api/route-imagery/image`：本地影像及元数据，损坏时明确错误并回退。
- `GET /api/viewpoints`：读取已有真实本地用户标注，当前页面按视图范围显示；未新增标注编辑模块。
- 原 `/api/local-route` 仅保留为后端兼容接口，前端已完全解除引用。
- DEM、WorldCover、标注写入等既有 API 保留，但本轮未扩展对应产品模块。

## 检查与交付

前端目录运行：`npm run lint`、`npm run typecheck`、`npm test`、`npm run build`。

根目录设置上述 `PYTHONPATH` 后运行：`python -m ruff check backend/app backend/tests`、`python -m pytest backend/tests -q`。

完整修改清单、分阶段结果、已知限制、截图、Skill 来源和恢复方法见 [V2.0 交付报告](docs/v2/DELIVERY_REPORT.md) 与 [测试报告](docs/v2/TEST_REPORT.md)。历史状态文档 `docs/SYSTEM_STATUS_AND_OPERATION_2026-11-10.md` 保留作为改前记录。

原始个人轨迹、图像、浏览器测试配置与运行截图均仅供本机使用；截图目录已排除 Git。分析不提供实时导航或安全保障。

## 版本、备份与项目目录

- [版本与备份操作说明](docs/VERSION_CONTROL.md)：提交、同步、查看历史和恢复快照。
- [可视化目录树](docs/PROJECT_TREE.html)：下载到本地打开，可搜索、展开和收起。
- [文本目录树](docs/PROJECT_TREE.md)：可直接在 GitHub 阅读。
- Git 基线标签 `v2.0-baseline` 保存当前代码；完整私人数据快照位于本机 `backups/`，不上传 GitHub。V2 人工验收仍待完成。
