# HikingGIS PC 审阅指引

审阅对象为 2026-12-05 的 HikingGIS 工作版本，最近一次开发任务为 `V2.13.0-PC-ROUTE-COMPARE-01`。用户试用后发现多处问题，具体问题等待通过界面录屏或逐步操作复现。最近的合成数据自动化通过记录可帮助定位变化，实际使用结论以本轮审阅为准。

## 如何实际打开工作台

在已授权访问本仓库的环境中克隆审阅分支 `codex/muse-review-2026-12-05`。如果已经在该分支，无需再次克隆。

```powershell
git clone --single-branch --branch codex/muse-review-2026-12-05 https://github.com/ASC-6/HikingGIS.git HikingGIS-muse-review
```

需要 Node.js 22.12 或更新的受支持版本，以及满足 [Python 锁定依赖](../backend/requirements.txt) 的解释器。首次准备只需项目内依赖。在项目根目录运行后端，第二个终端运行前端。

```powershell
# 终端一，项目根目录
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
$env:PYTHONPATH = (Join-Path (Get-Location) 'backend')
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 终端二，从项目根目录进入前端
Set-Location frontend
npm ci
npm run dev
```

打开 [PC 工作台](http://127.0.0.1:5173/)，按需查看 [后端健康状态](http://127.0.0.1:8000/api/health) 与 [API 契约](http://127.0.0.1:8000/docs)。本地预览应与前后端在同一台机器或同一个审阅容器内。GitHub 提供源码和文档，界面由本机前后端渲染。

## 从二维路线开始复现

1. 先访问首页，以 [合成 A](../backend/tests/fixtures/route-compare-review-a.gpx) 导入当前路线。核对分段轨迹、剖面、坡度、极值和页面滚动。
2. 进入「双路线对比」，分别在 A、B 槽选择 [合成 A](../backend/tests/fixtures/route-compare-review-a.gpx) 和 [合成 B](../backend/tests/fixtures/route-compare-review-b.gpx)。核对文件名、替换／清空反馈、表头、单位和差值。两条路线的预期显示里程分别为 0.30 km 和 0.40 km，差值为 +0.10 km。
3. 在 B 槽再选择合成 A，检查差值回零。清空 B 后应出现等待提示，A 的结果继续显示。退出对比后，原当前路线应可继续用于路线分析、三维入口和景观入口。
4. 在 1366×768 和 1920×1080 核对窗口宽度、分栏对齐、可点击控件和页面返回。可记录合成数据画面或录屏，用实际操作复现问题。
5. 三维和景观页面可以检查导航、布局和缺数据提示。DEM、TIN、遥感和正式空间目录需本地受控数据才能完成实景验收。审阅不要求设置访问凭证或发起真实遥感请求。

这对 GPX 为项目人工构造样例，坐标系为 EPSG:4326，单位为经纬度和米。无原始实地记录、记录时间或外部数据许可依赖。三维与景观的空态由缺少本机受保护数据的环境触发。

## 从页面查到代码

| 模块 | 主要代码 |
| --- | --- |
| 主导航与首页 | [App.vue](../frontend/src/App.vue)、[HomeOverview.vue](../frontend/src/components/HomeOverview.vue) |
| 单路线与活动状态 | [RouteAnalysis.vue](../frontend/src/components/RouteAnalysis.vue)、[currentTrack.ts](../frontend/src/currentTrack.ts) |
| A/B 状态与指标 | [RouteComparison.vue](../frontend/src/components/RouteComparison.vue)、[routeComparison.ts](../frontend/src/routeComparison.ts) |
| 请求与分析 | [api.ts](../frontend/src/api.ts)、[FastAPI](../backend/app/main.py)、[GPX 解析](../backend/app/gpx.py)、[统计算法](../backend/app/analysis.py) |
| 三维与景观 | [ProfessionalScene.vue](../frontend/src/components/ProfessionalScene.vue)、[LandscapeAnalysis.vue](../frontend/src/components/LandscapeAnalysis.vue) |

上次开发验收记录为前端 90 项、后端合成与关键 API 57 项和双分辨率 Chrome 通过。实体文件选择器、日常 Chrome 环境与生产 DEM/TIN 实景仍待验收。对应实现要求及可复现用例见 [开发任务书](HikingGIS_V2.13.0-PC-ROUTE-COMPARE-01_Taskbook.md)。有疑问时可以只跑本次功能的合成测试。

```powershell
# 根目录并且 Python 依赖已安装
$env:PYTHONPATH = (Join-Path (Get-Location) 'backend')
.\.venv\Scripts\python.exe -m pytest backend/tests/test_route_comparison.py -q

# 前端目录
npm test -- src/routeComparison.test.ts
```

反馈时按「页面和窗口尺寸 → 操作与样例 → 实际画面 → 期望表现」记录，优先提供复现路径及可定位的源码。需要正式数据才能复现的问题可列为本机待核。R03 冻结及 G0、R03 自检、R02、R01、D2、真实 G4、D6–D10 的审批门照旧。
