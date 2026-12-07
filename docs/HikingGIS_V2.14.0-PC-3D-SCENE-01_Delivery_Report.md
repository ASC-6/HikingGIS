# HikingGIS V2.14.0-PC-3D-SCENE-01 最终交付

2026-12-07（北京时间）

WP0–WP5 已实现。两轮合成数据验收覆盖 1366×768 和 1920×1080。正式路线、正式 DEM、实体桌面 GPU 和约 1.7 万点路线的三维交互性能仍为 `NOT_VERIFIED`。交付范围和各项判定依据见 [任务书](MUSE_REVIEW/HikingGIS_V2.14.0-PC-3D-SCENE-01_Taskbook.md)。

## 使用入口与课程说明

| 工作包 | 操作和三维 GIS 方法 |
| --- | --- |
| WP0 无 DEM 降级 | 导入路线后打开「三维场景」。系统从 WGS84 路线范围构造 Cesium 相机目标。缺少匹配地表时，按原始 GPX 段在椭球上绘制紫色参考线。侧栏提供路线复位、返回路线分析和数据配置说明。 |
| WP1 剖面联动 | 在三维页底部展开「路线剖面」。悬停显示游标，点击飞到该点，点击三维路线反向定位剖面。贴地响应的段内累计米数用来限定原始段和连续贴地段，再按 WGS84 椭球测地距离匹配邻近样点。默认阈值为 40 m。落在 NoData 缺口时提示缺少贴地高程。 |
| WP2 坡度着色与特征点 | 在「地形与路线图层」切换「按坡度」和「单色」。复用路线分析的 ±5% 分类，空坡度为灰色，同色邻边只在同一连续贴地段内合并。最高、最低、最大上坡、最大下坡来自已有 GPS 分析，可点选并联动剖面。 |
| WP3 景观叠加 | 在景观页计算视域或走廊，选择「在三维中查看」，也可在三维页读取已保存成果。单块 DEM 用同一个三角网材质合成影像、视域颜色或走廊轮廓。视域沿用像元中心判定，走廊保留多部件和内环。界面支持透明度、显隐和来源核对。 |
| WP4 两点通视 | 在「两点通视」中依次点选 A、B，设置相对地表高度并计算。后端沿 WGS84 测地线取样，将 DEM 三角面高程与视线高度比较，输出地形线、视线和首个遮挡点。路径缺值时显示「无法判断」。 |
| WP5 沿线飞行 | 在「沿线飞行漫游」选择跟随或第一人称，按 20、40、80 m/s 推进有效路线水平里程。航向取同一连续段前后短距离的平均方向，第一人称相机距贴地点约 1.7 m。跨断点直接跳转，拖动或缩放时暂停。开启减少动态效果后用分段或逐公里跳转。 |

### 高程口径与复用

- GPS 高程和 GPS 坡度取自当前路线已有分析。剖面、选点属性卡和着色共享这一口径，复用 [AnalysisChart](../frontend/src/components/AnalysisChart.vue)、[chartModel](../frontend/src/chartModel.ts) 和 [profile](../frontend/src/profile.ts)。
- 三维轨迹、通视采样和漫游使用本地已核验 DEM 的 WGS84 椭球高，单位为米。轨迹沿用 `drape_track()` 和 `sample_full_resolution_surface()`。段内里程保留原有测地距离，NoData 拆段后各连续段仍保有原始里程。参考线的高度来自椭球参考面，界面明确标出「未贴地」。[贴地采样](../backend/app/terrain/drape.py) · [三角面采样](../backend/app/terrain/dem_surface.py)
- 视域复用已有计算结果和 `viewshedObserver()`、栅格仿射配准及单块 DEM 纹理。成果叠加前同时核对 `dataset_id` 和 DEM 源哈希，走廊另核对路线归属。分块地表和路线可正常加载，视域及走廊贴图显示具体的降级提示。[景观图层](../frontend/src/landscapeLayers.ts) · [单块材质](../frontend/src/texturedDemSurfaceLayer.ts)

## 接口与数据契约

### POST /api/landscape/line-of-sight

请求包含 `dataset_id`、`from`、`to` 以及可空的 `spacing_m`。两端各传 `longitude`、`latitude` 和 `height_offset_m`，坐标为 WGS84 经纬度，相对地表高度允许 0–100 m。水平距离上限为 20 km，采样间距取请求值与适用 DEM 像元地面尺寸的较小值。前端 A、B 的默认相对高度分别为 1.7 m 和 0 m。

| 响应 | 含义 |
| --- | --- |
| `200` | `visible` 为 `true`、`false` 或 `null`。另返回 `first_obstruction`、`samples`、水平距离、B 端视线高度减 A 端视线高度、实际采样间距、DEM 来源与垂直基准。中途 NoData 时结果为 `null`，首遮挡点也为空。 |
| `409` | `LOS_ENDPOINT_NO_DATA` 表示端点在有效 DEM 网格外或缺少高程。DEM 无法读取、校验失败或计算期间发生变化时返回 `LOS_DEM_UNAVAILABLE`。 |
| `422` | `INVALID_LOS_REQUEST` 表示参数不合法或端点重合，`LOS_DISTANCE_LIMIT` 表示超距，`LOS_SAMPLE_LIMIT` 表示超出采样预算。 |

接口复用 `_verified_source()`、`_verify_unchanged()` 和三角面采样。已有目录错误继续使用目录层状态与错误码。计算未考虑地球曲率、大气折射、植被和建筑物，结果不能作为安全结论。[后端接口](../backend/app/landscape/api.py) · [README API](../README.md#api)

既有 `POST /api/terrain/drape` 增加每个连续段的 `segment_distances_m` 数组，与 `coordinates` 逐点对齐。既有成果详情 GET 保留默认文件下载，使用 `Accept: application/vnd.hikinggis.scene+json` 可读取经核验的显示数据。保存的视域从 GeoTIFF 回读，保存的走廊从 JSON 回读，均沿用成果与清单哈希校验。[成果读取](../backend/app/landscape/artifacts.py)

## 变更文件

文件清单以 Phase 0 进场工作树为基准。部分既有文件在进场时已是未跟踪文件。

| 类型 | 文件 |
| --- | --- |
| 修改，前端 | `frontend/src/` 下的 `App.vue`、`api.ts`、`components/ProfessionalScene.vue`、`components/AnalysisChart.vue`、`components/LandscapeAnalysis.vue`、`drapedRouteLayer.ts`、`drapedRouteLayer.test.ts`、`landscapeLayers.ts`、`landscapeLayers.test.ts`、`texturedDemSurfaceLayer.ts`、`texturedDemSurfaceLayer.test.ts` |
| 修改，后端 | `backend/app/` 下的 `terrain/drape.py`、`terrain/dem_surface.py`、`landscape/api.py`、`landscape/artifacts.py`、`landscape/terrain.py`。测试为 `backend/tests/` 下的 `test_terrain_drape.py`、`test_landscape_api.py`、`test_landscape_terrain.py` |
| 修改，文档 | `README.md` |
| 新增，第一轮 | `frontend/src/` 下的 `components/SceneProfilePanel.vue`、`sceneRouteModel.ts`、`sceneRouteModel.test.ts`、`scenePick.ts`、`scenePick.test.ts` |
| 新增，第二轮 | `frontend/src/` 下的 `components/SceneLineOfSight.vue`、`components/SceneFlightPanel.vue`、`sceneLandscape.ts`、`sceneLandscape.test.ts`、`sceneLineOfSight.ts`、`sceneFlight.ts`、`sceneFlight.test.ts`。第一轮新增的 `scenePick.ts` 和 `scenePick.test.ts` 在第二轮扩展了通视拾取。 |
| 新增，交付 | 本报告及 [验收证据目录](v2.14.0-pc-3d-scene-01/evidence/) |

## 测试和回归

前端在 `frontend/` 运行 `npm run lint`、`npm run typecheck`、`npm run build` 和 `npm test`。第一轮通过 102 项，第二轮最终通过 109 项。Vite 在 Node 22.11.0 环境构建成功，同时报告 Node 版本门槛和产物分块大小提示。

后端使用项目既有 `backend/.deps`，运行 `python -B -m ruff check --no-cache backend/app backend/tests` 全部通过。使用 `python -B -m pytest -q --tb=short -p no:cacheprovider --basetemp <短路径隔离目录>` 运行关键用例和广泛回归。广泛回归使用本机已安装的 OpenSSL 测试 TLS，排除依赖正式资产的用例。

| 范围 | 第一轮 | 第二轮 |
| --- | --- | --- |
| 关键后端用例 | 57 项通过 | 24 项通过 |
| 广泛后端回归 | 460 项通过，1 项 DPAPI 失败，9 项真实资产用例未执行 | 462 项通过，1 项 DPAPI 失败，9 项真实资产用例未执行 |
| DPAPI 复验 | 同一个合成用例脱离隔离执行限制后单独通过 | 同一个合成用例脱离隔离执行限制后单独通过 |

后端新增覆盖平坦地形、合成墙遮挡、抬高观察点、NoData、端点范围、20 km 上限、非法输入和计算中源哈希变化。前端新增覆盖同段匹配、折返、NoData 断点、着色合并、DEM 来源拒绝、纹理坐标和飞行里程。回归包含 GPX、二维指标和剖面、A/B 对比、DEM 地表与分块、TIN、本地影像、景观因子、视域、走廊、WorldCover、成果保存回读、遥感本地入口及全局活动路线。TIN 的本轮证据来自自动化测试。

广泛后端回归排除表达式为 `not real_gpx and not real_extrema_and_all_profile_positions and not real_local_dem_coverage_read_only and not real_output_heights_and_hash and not local_quantized_tiles_share_boundary_heights and not real_local_imagery_available`。相关用例保留在仓库中。[第一轮关键测试](v2.14.0-pc-3d-scene-01/evidence/wp02-pytest-key.txt) · [第二轮关键测试](v2.14.0-pc-3d-scene-01/evidence/wp35-pytest-key.txt) · [第二轮广泛回归](v2.14.0-pc-3d-scene-01/evidence/wp35-pytest.txt) · [第二轮 DPAPI 复验](v2.14.0-pc-3d-scene-01/evidence/wp35-pytest-dpapi.txt)

## 浏览器证据

使用隔离 Chrome 和 SwiftShader，浏览器视口按目标尺寸设置。所有截图、录屏和浏览器夹具均使用合成 GPX、合成 DEM 或合成土地覆盖。浏览器测试记录的页面和夹具请求均为本机回环地址。

| 验收项 | 1366×768 | 1920×1080 |
| --- | --- | --- |
| 三维场景和剖面尺寸 | 场景约 449 px，剖面约 223 px，无横向溢出 | 场景 732 px，剖面 252 px，无横向溢出 |
| 无 DEM 参考线与剖面联动 | [截图](v2.14.0-pc-3d-scene-01/evidence/reference-linked-1366x768.png) | [截图](v2.14.0-pc-3d-scene-01/evidence/reference-linked-1920x1080.png) |
| GPS 坡度着色 | [截图](v2.14.0-pc-3d-scene-01/evidence/terrain-slope-1366x768.png) | [截图](v2.14.0-pc-3d-scene-01/evidence/terrain-slope-1920x1080.png) |
| 视域和九块 DEM 降级 | [视域](v2.14.0-pc-3d-scene-01/evidence/viewshed-1366x768.png) · [分块](v2.14.0-pc-3d-scene-01/evidence/chunked-fallback-1366x768.png) | [视域](v2.14.0-pc-3d-scene-01/evidence/viewshed-1920x1080.png) · [分块](v2.14.0-pc-3d-scene-01/evidence/chunked-fallback-1920x1080.png) |
| 通视遮挡和缺值 | [遮挡](v2.14.0-pc-3d-scene-01/evidence/line-of-sight-1-1366x768.png) · [缺值](v2.14.0-pc-3d-scene-01/evidence/line-of-sight-2-1366x768.png) | [遮挡](v2.14.0-pc-3d-scene-01/evidence/line-of-sight-1-1920x1080.png) · [缺值](v2.14.0-pc-3d-scene-01/evidence/line-of-sight-2-1920x1080.png) |
| 第一人称漫游 | [截图](v2.14.0-pc-3d-scene-01/evidence/flight-first-person-1366x768.png) | [截图](v2.14.0-pc-3d-scene-01/evidence/flight-first-person-1920x1080.png) |
| 关键交互录屏 | [MP4](v2.14.0-pc-3d-scene-01/evidence/scene-interactions-1366x768.mp4) | [MP4](v2.14.0-pc-3d-scene-01/evidence/scene-interactions-1920x1080.mp4) |

录屏串联无 DEM 剖面选点、单色与坡度切换、视域叠加、通视遮挡和飞行越过 NoData 段。两段分别为 25.62 秒和 27.94 秒，已核对分辨率并完整解码。机器记录包含 [第一轮浏览器](v2.14.0-pc-3d-scene-01/evidence/wp02-browser-validation.json)、[第二轮浏览器](v2.14.0-pc-3d-scene-01/evidence/wp35-browser-validation.json)、[九块 DEM](v2.14.0-pc-3d-scene-01/evidence/wp35-chunk-browser-validation.json) 和 [录屏验证](v2.14.0-pc-3d-scene-01/evidence/recording-validation.json)。[证据 SHA-256 清单](v2.14.0-pc-3d-scene-01/evidence/SHA256SUMS.txt)

## 工作区保护与待验收

分支 `fix/v2.1-route-analysis`，HEAD `7c81c58b44b6ad042bd667ebb2d0ed7639cb13f4`。Phase 0 为 20 个未暂存修改、1,776 个未跟踪文件，第一轮结束为 20 和 1,781，第二轮结束为 20 和 1,788，最终交付为 20 和 1,821。从最终状态清单扣除本任务新增的 12 个源码及测试文件和 33 个交付文件后，状态清单与 Phase 0 匹配。该校验覆盖 Git 路径与状态标志。工作区没有本任务的暂存、提交或推送。[工作区核验](v2.14.0-pc-3d-scene-01/evidence/workspace-verification.json)

正式 GeoPackage 的 SHA-256 与此前核验记录一致。新增通视计算走已核验数据的读取路径，保存回归写入隔离库。本任务新增接口只有两点通视，未新增依赖，未修改 GeoPackage Schema。R03 保持 `RECOVERY_ATTEMPT_CLOSED_WITH_EVIDENCE_UNVERIFIED`，原始证据 `UNVERIFIED`。G0、R03 自检、R02、R01、D2、真实 G4 和 D6–D10 的独立审批门维持原状。

| 未解决或 `NOT_VERIFIED` 项 | 当前判定 |
| --- | --- |
| 真实 GPX、正式 DEM、实体桌面 GPU、约 1.7 万点路线交互性能 | 合成 Chrome 验收通过，正式数据和设备表现待现场验证。 |
| 9 项历史真实资产用例 | 按本次合成验收范围保留未执行状态。 |
| 分块 DEM 的视域纹理与走廊贴图 | 当前采用任务书允许的提示与降级。九块合成 DEM 的地表、贴地路线和降级提示已核验。 |
| 视域栅格配准范围 | 三维贴图适用已校验的北向 EPSG:4326 栅格，缺乏合格配准信息的旧成果会提示原因。 |
| 第一人称显示 | 相机贴近当前剖面选点时，游标引线可短暂进入画面中心。 |

本机正式验收候选沿用此前结果，路线为 `wugongshan-original.gpx`，所属 DEM 为武功山 FABDEM V1-2 `fabdem_wgs84_ellipsoidal.tif`。由刘机指定后再进行正式数据验收。
