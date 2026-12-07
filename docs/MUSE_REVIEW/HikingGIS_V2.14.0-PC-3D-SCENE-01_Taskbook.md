# HikingGIS V2.14.0-PC-3D-SCENE-01 开发任务书

## 0. 基本信息

| 项目 | 内容 |
|---|---|
| 项目 | HikingGIS |
| 任务编号 | V2.14.0-PC-3D-SCENE-01 |
| 任务名称 | 三维场景分析能力补强（剖面联动、坡度着色、三维空间分析叠加、两点通视、飞行漫游） |
| 优先级 | P0/P1（WP0–WP2 为规格已要求但未完成项；WP3–WP5 为课程特色项） |
| 对应需求 | US02、US04、US08，`docs/PROJECT_SPEC.md` §2 与界面布局「中央：Cesium 3D 地形、轨迹按坡度分段着色、观景点标记」 |
| 工作区 | E:\1HikingGIS |
| 文档目录 | E:\1HikingGIS\docs |
| 执行环境 | Windows / PowerShell |
| 开发端 | PC 桌面端 |
| 预期执行轮数 | 2–3 轮 Codex 开发与验收（第一轮 WP0–WP2，第二轮 WP3–WP5），属于工作量估计 |
| 当前阶段 | 任务书编制完成，待 Codex 执行 Phase 0 |
| 开发授权 | Phase 0 方案经刘机确认后，才可修改代码 |
| 任务书编制 | Muse（基于快照 `2e821f61a24105bf9bafa9f7e79a0208f5ab2734` 的源码阅读与运行审阅） |

任务书文件名：

`HikingGIS_V2.14.0-PC-3D-SCENE-01_Taskbook.md`

## 1. 项目背景与开发依据

### 1.1 需求来源

本项目同时是「现代空间信息工程」和「三维地理信息系统」两门课程的作业。三维模块目前偏薄，需要补齐规格里已承诺、但三维页尚未实现的能力，并增加能体现三维空间分析的功能。

规格依据：

1. US02：Cesium 三维地形上显示轨迹，支持旋转、缩放、**飞行定位**、图层开关、**点选属性**。
2. US04：**点击剖面图定位三维轨迹点；点击三维路线在剖面图定位。**
3. US08（可选）：观景点**两点通视**；没有 DEM 数据时不允许输出伪结果。
4. 界面布局：中央 Cesium 3D 地形、**轨迹按坡度分段着色**、观景点标记。

### 1.2 已有能力（编制时按快照源码核对，开发前必须以当前代码复核）

三维场景 `frontend/src/components/ProfessionalScene.vue`：

- Cesium Viewer 使用 `EllipsoidTerrainProvider`，开启 `requestRenderMode: true`；
- DEM 地表为自定义图层（`demSurfaceLayer.ts`、分块 `chunkLayers`、带纹理的 `texturedDemSurfaceLayer.ts`），**不是** Cesium terrain provider；
- 贴地路线 `drapedRouteLayer.ts`：数据来自 `POST /api/terrain/drape`，按 `segments[].coordinates: [lon, lat, demHeight]` 分段绘制，统一使用橙色 `#fa733b`，另有起点、终点标记；
- TIN 线框（`tinLayer.ts`）、本地 Sentinel-2 纹理、点击地表查询高程（左键 `LEFT_CLICK` 目前固定用于高程查询）；
- 缺 DEM 时相机停在全球视角（见 Muse 审阅 `REVIEW.md` 问题 4）。

路线分析 `RouteAnalysis.vue` + `AnalysisChart.vue`：

- 已有剖面 / 坡度图，支持 `@hover`、`@select` 事件，二维地图已经实现剖面联动；
- 剖面数据 `Analysis.profile: ProfilePoint[]`，包含 `distance_m`、`segment_index`、`lon`、`lat`、`elevation_m`（GPS 高程）、`slope_pct`；
- 坡度分类与颜色：`chartModel.ts` 中的 `slopeColor()` / `SLOPE_COLORS`（≥ +5% 上坡，≤ −5% 下坡，其余为平路）。

景观分析 `LandscapeAnalysis.vue` + `LandscapeMap.vue`：

- 后端已有 `POST /api/landscape/viewshed`（`discrete-centre-line-v1`，返回 `cells` 栅格与 `bounds_wgs84`）和 `POST /api/landscape/corridor`；
- 结果**只在二维地图上显示**，`LandscapeMap.vue` 未使用 Cesium；
- 已有成果保存接口 `/api/landscape/artifacts`。

观景点：`GET/POST /api/viewpoints`（Point 坐标，名称、类型、备注）。

### 1.3 本轮开发目标

在不新增数据库、不修改 GeoPackage Schema、不引入新依赖的前提下，让三维页成为可演示的「三维空间分析工作台」：

- 无 DEM 时也能看到路线并正确引导；
- 剖面与三维双向联动；
- 三维轨迹按坡度着色并标注特征点；
- 视域、走廊结果叠加到三维地形；
- 观景点两点通视；
- 沿路线飞行漫游。

三维数据入库（PostGIS / GeoPackage 几何入库）属于**下一阶段任务**，本轮不做。

## 2. 总体设计要求

### 2.1 复用优先

- 剖面图复用 `AnalysisChart.vue`，坡度颜色和阈值复用 `chartModel.ts`，不得复制一份新阈值；
- 剖面定位复用 `profile.ts`（如 `nearestProfilePoint`）；
- 视域结果栅格化复用 `landscapeLayers.ts`（如 `analysisRaster`、`viewshedObserver`）；
- DEM 采样复用后端 `terrain/dem_surface.py` 和 `landscape/terrain.py` 现有函数；
- **禁止新写一套路线统计、坡度或视域算法。**

### 2.2 高程口径（必须遵守 `AGENTS.md` 第 6 条）

- 三维中轨迹的**位置高度**使用 DEM 贴地高度（drape 结果）；
- 坡度着色和剖面数值使用路线分析的 **GPS 剖面坡度**，与二维保持一致；
- 图例和提示必须写明：「坡度来自 GPS 剖面（与路线分析一致），轨迹高度为 DEM 贴地」；
- 极值点卡片显示 GPS 高程；如同时显示该处 DEM 高程，必须分开标注，不得混用。

### 2.3 分段与 NoData

- 原始 GPX 分段之间不得连线，drape 结果中因 NoData 拆开的 run 也不得连线；
- 剖面点落在 DEM NoData 区间时，三维游标不得伪造高度，要显示「此处无 DEM 高程」；
- 飞行漫游跨越分段断点时不绘制连接线（见 WP5）。

### 2.4 三维拾取规则

左键目前用于高程查询。本轮改为：

1. 先 `scene.pick` 拾取实体：命中路线 → 路线定位（WP1）；命中观景点或通视端点 → 显示属性 / 进入通视流程（WP4）；
2. 未命中实体，且处于「高程查询」模式 → 保留原有高程查询；
3. 通视选点模式下，左键用于选点，Esc 退出该模式。

需要提供明确的模式指示，例如右侧面板「点击场景用于：高程查询 / 通视选点」，并保证按钮状态与提示一致。

### 2.5 渲染

- 当前使用 `requestRenderMode`。任何动态效果（游标移动、飞行）都必须调用 `scene.requestRender()`，或在动画期间临时开启连续渲染、结束后恢复；
- 尊重 `prefers-reduced-motion`：开启时，飞行改为逐段跳转，相机切换不使用动画。

### 2.6 新增 API 原则

- 本轮只允许新增一个后端接口：两点通视（WP4）；
- 其余功能必须由现有接口完成。确需新增时，先报告必要性、输入输出和影响范围，经刘机同意后再做。

## 3. 功能需求

### WP0：三维基础态与无 DEM 降级（修复 REVIEW 问题 4，后续各 WP 的前提）

现状：没有 DEM 或空间目录时，相机停在约 22,000 km 高空的全球视角，看不到路线，只显示后端开发者提示。

要求：

1. 有当前路线时，无论 DEM 是否可用，进入三维页都要把相机定位到路线范围；
2. 无 DEM 时，在椭球面上绘制一条**不贴地的参考轨迹**（虚线或半透明，颜色与贴地路线区分），图例标注「未贴地参考线（无匹配 DEM）」；
3. `getTerrainCandidates` 请求失败或目录未配置时，同样进入降级态，显示面向用户的提示，例如：「本机尚未配置空间目录或匹配的 DEM，三维中无法显示真实地表与贴地轨迹。」，并提供「返回路线分析」「查看数据配置说明」两个操作；
4. 禁用按钮使用统一的禁用样式，并就近说明原因（例如本地 Sentinel-2 按钮当前禁用时仍是实心绿色）；
5. 可疑代码位置（编制时）：`ProfessionalScene.vue` 第 385–417 行的 `watch` 的 `catch` 分支没有调用 `resetView()`；第 94 行设置了全球初始视角。

### WP1：三维页剖面面板与双向联动（US04）

1. 三维页增加可收起的**底部剖面面板**，复用 `AnalysisChart.vue`，支持「叠加 / 仅高程 / 仅坡度」模式，与路线分析页模式切换方式一致；
2. **剖面 → 三维**：悬停剖面时，三维中显示游标（球形点 + 竖直引线），位置为该剖面点的 lon/lat，高度取 drape 结果中同段最近点的 DEM 高度；点击剖面时，相机平滑飞到该点（`flyToBoundingSphere`，保持当前俯仰角）；
3. **三维 → 剖面**：点击三维路线时，按 `segment_index` 和最近测地距离找到剖面点，剖面高亮该点，并显示与路线分析页一致的信息卡（里程 / 第 N 段 / 高程 / 坡度）；
4. 剖面点与 drape 点按「同 `segment_index` + 最近测地距离」匹配，距离超过阈值（建议 2 × max(剖面间距, drape 间距)）时视为不匹配，显示「此处无 DEM 贴地轨迹」；
5. 无 DEM 时（WP0 降级态），联动照常工作，游标放在椭球参考线上，并标注「未贴地」；
6. 面板在 1366×768 下的默认高度不超过视口高度的 30%，可收起，收起后要能明显找到展开入口。

### WP2：坡度分段着色与特征点

1. 贴地路线按 GPS 剖面坡度分类着色，颜色与阈值直接用 `chartModel.ts` 的 `slopeColor()`；
2. drape 顶点的坡度按 WP1 的匹配规则取最近剖面点；`slope_pct === null` 的区段用灰色，图例写「无有效坡度」，**不得归为平路**；
3. 同一 run 内颜色变化处切分为多条 polyline，不得跨 run、跨原始分段连线；
4. 右侧面板提供「着色方式：单色 / 按坡度」切换，默认按坡度，并显示图例；
5. 标注最高点、最低点（来自 `analysis.highest_point` / `lowest_point`）、最大上坡点、最大下坡点（来自 `slope_summary`），点击标注时显示属性卡并联动剖面；
6. 起点、终点标记保留现有颜色，标注可单独显示或隐藏；
7. 性能：路线点数较多时（真实轨迹约 1.7 万 trkpt，drape 间距 15 m），应合并同色连续区段，避免生成过多实体。如改用 `Primitive` / `PolylineCollection`，需说明理由。

### WP3：视域、走廊结果的三维叠加

1. 景观分析页的视域、走廊结果提供「在三维中查看」入口，跳到三维页后叠加到 DEM 地表上；
2. 结果来源优先级：本次会话刚算出的结果 → 已保存的 `/api/landscape/artifacts` 成果。**三维页不得重新发起视域计算**，用户需在景观页先计算；
3. 视域栅格用 `landscapeLayers.ts` 生成图像，参考 `texturedDemSurfaceLayer.ts` 的方式贴到 DEM 表面：可见区半透明绿色，不可见区半透明灰色或不着色，未知区（-2）用斜线或另一种颜色，范围外（-1）透明；同时显示观察点标记和观察高度；
4. 结果的 `dataset_id` / `source_sha256` 必须与三维当前加载的 DEM 一致，不一致时拒绝叠加，提示「该成果基于另一份 DEM，无法叠加到当前地表」；
5. 当前加载的是分块 DEM，且现有纹理方案不支持时（编制时代码中有「当前分块 DEM 暂不支持真彩色贴图」的限制），显示明确提示，不得静默失败；
6. 叠加层提供透明度滑块、显示开关、图例和算法局限说明（直接沿用后端返回的 `limitations` 文案）；
7. 走廊结果按其几何类型在三维中显示（贴 DEM 面或轮廓线），具体方式由 Codex 根据 `corridor` 返回结构确定并说明。

### WP4：两点通视（US08）

**后端（本轮唯一新增接口）**

`POST /api/landscape/line-of-sight`

请求示例：

```json
{
  "dataset_id": "<已校验 DEM>",
  "from": { "longitude": 0, "latitude": 0, "height_offset_m": 1.7 },
  "to":   { "longitude": 0, "latitude": 0, "height_offset_m": 0 },
  "spacing_m": null
}
```

要求：

- 复用 `_verified_source` 校验 DEM，复用现有 DEM 采样函数，不得新写栅格读取方式；
- 沿测地线按不大于 DEM 分辨率的间距采样（`spacing_m` 为空时取 DEM 分辨率）；
- 返回：`visible`（true / false / null，null 表示存在 NoData 无法判断）、`first_obstruction`（lon、lat、distance_m、terrain_m、sight_m，或 null）、`samples[]`（distance_m、terrain_m、sight_m、status）、`horizontal_distance_m`、`height_difference_m`、`algorithm`、`limitations`；
- `limitations` 写明：未考虑地球曲率与大气折射、植被和建筑，**不能作为安全结论**（`AGENTS.md` 第 7 条）；
- 端点超出 DEM 范围或落在 NoData 上时返回 409 和中文错误，**不得输出伪结果**；
- 端点距离上限建议 20 km，超出时返回 422 并给出说明；
- 坐标系、单位：输入为 WGS84 经纬度，距离和高度单位为 m，高度基准沿用 DEM 的垂直基准，在响应中返回。

**前端**

1. 右侧面板新增「两点通视」，点击「开始选点」后进入选点模式：依次点选 A、B（可以是地表任意点、观景点或路线上的点），可分别设置观察高度（默认 1.7 m）和目标高度（默认 0 m）；
2. 结果可视化：从 A 到 B 的视线，可见段绿色，遮挡后红色；在第一个遮挡点放标记；
3. 面板中给出简易剖面：地形线与视线对比，可复用 ECharts；
4. 结果卡显示可见 / 不可见 / 无法判断、水平距离、高差、遮挡点距离，以及局限说明；
5. 支持清除结果、重新选点；Esc 退出选点模式；
6. 无 DEM 时整个功能禁用，并说明「需要匹配的本地 DEM」。

### WP5：沿路线飞行漫游

1. 右侧面板或剖面面板上提供「飞行漫游」：播放 / 暂停 / 停止，速度 1× / 2× / 4×（1× 建议约为地面 20 m/s 的观感，可调整，需说明取值）；
2. 视角两种：**跟随视角**（相机在轨迹后上方，默认）和**第一人称视角**（高于贴地点约 1.7 m，朝向前进方向，俯仰角平缓）；
3. 相机位置使用 drape 坐标，朝向按前方一小段的平均方位计算，避免抖动；
4. 剖面游标与飞行进度同步，剖面面板显示当前里程；拖动剖面或进度条时，跳到对应位置；
5. 跨越原始分段或 NoData 断点时：不画连接线，相机直接跳到下一段起点，并短暂提示「已跳过第 N 段与第 N+1 段之间的断点」；
6. 飞行中用户手动拖动、缩放场景，则自动暂停；
7. 开启 `prefers-reduced-motion` 时，改为「逐段 / 逐公里跳转」，不做连续动画；
8. 无 DEM 时禁用飞行，并说明原因（也可以在椭球参考线上飞行，但必须标注「未贴地」，二选一，需说明选择）；
9. 离开三维页时停止飞行，并恢复 `requestRenderMode` 设置。

## 4. 必须复用的现有入口

开发前必须阅读并确认以下文件的实际内容：

| 文件 | 复用目的 |
|---|---|
| `frontend/src/components/ProfessionalScene.vue` | 三维场景主体、拾取、相机、图层管理 |
| `frontend/src/drapedRouteLayer.ts` | 贴地路线图层，WP2 在此基础上扩展 |
| `frontend/src/components/AnalysisChart.vue` | 剖面 / 坡度图组件 |
| `frontend/src/chartModel.ts`、`profile.ts` | 坡度颜色与阈值、剖面最近点 |
| `frontend/src/components/RouteAnalysis.vue` | 二维剖面联动的现有交互方式，三维需与之一致 |
| `frontend/src/currentTrack.ts` | 当前路线与分析数据 |
| `frontend/src/landscapeLayers.ts`、`components/LandscapeAnalysis.vue` | 视域栅格化、景观结果状态 |
| `frontend/src/texturedDemSurfaceLayer.ts`、`demSurfaceLayer.ts` | DEM 表面贴图方式 |
| `frontend/src/api.ts` | API 调用组织 |
| `backend/app/main.py` | `/api/terrain/drape`、`/api/terrain/dem-candidates`、`/api/viewpoints` |
| `backend/app/landscape/api.py`、`landscape/terrain.py` | 视域实现、`_verified_source`、新增通视接口的位置 |
| `backend/app/terrain/dem_surface.py`、`terrain/drape.py` | DEM 采样 |

同时沿调用关系检查相关测试：`drapedRouteLayer.test.ts`、`profile.test.ts`、`chartModel.test.ts`、`landscapeLayers.test.ts`、`backend/tests/test_landscape_api.py`、`test_landscape_terrain.py`、`test_terrain_drape.py`。

## 5. UI 与交互要求

### 5.1 布局

- 三维场景居中，右侧为现有「场景与图层」面板（新增「着色方式」「两点通视」「飞行漫游」分组），底部为可收起的剖面面板；
- 1366×768 下，剖面展开时三维视口高度不少于约 400 px，右侧面板可滚动，不得出现横向溢出；
- 1920×1080 下剖面面板可以更高，但不遮挡右侧面板操作；
- 新增控件沿用 HikingGIS 现有视觉风格和中文文案。

### 5.2 状态反馈

每个功能都要有：加载中、成功、无数据、错误四种状态的明确提示。禁用控件说明原因，错误信息面向用户，不直接透传后端开发者提示。

### 5.3 键盘

- Esc：退出通视选点模式 / 停止飞行；
- 空格：飞行播放 / 暂停（场景获得焦点时）。

## 6. 测试要求

所有自动化测试使用合成数据：合成 GPX（`backend/tests/fixtures/route-compare-review-a.gpx` 等）和测试中内存构造的合成 DEM（参考 `test_landscape_terrain.py`、`test_terrain_drape.py` 的构造方式）。不依赖真实路线和外部数据。

### 6.1 后端：两点通视

1. 平坦 DEM：A、B 互相可见，`first_obstruction` 为 null；
2. 中间有一道「墙」的 DEM：不可见，遮挡点距离正确（误差不超过一个采样间距）；
3. 抬高观察高度越过墙：变为可见；
4. 路径经过 NoData：`visible` 为 null，不输出 true / false；
5. 端点在 DEM 外或在 NoData 上：409；
6. 距离超过上限：422；
7. 非法输入（非数值、经纬度越界、高度为负或超过 100 m）：422；
8. DEM 文件哈希变化：沿用 `_verify_unchanged` 报错。

### 6.2 前端单元测试

1. 剖面点与 drape 点匹配：同段最近匹配；跨段不匹配；超过阈值时返回「无匹配」；
2. 坡度着色切分：颜色变化处切分；null 坡度为灰色；不跨 run、不跨分段；同色区段合并；
3. 飞行路径：跨断点时跳转而不插值；速度换算；朝向平滑；
4. 视域叠加：`dataset_id` / 哈希不一致时拒绝；四种编码的颜色映射；
5. 无 DEM 降级：相机目标为路线范围；参考线生成；功能禁用状态。

### 6.3 回归测试

运行全部现有前端和后端测试，不得通过删除或跳过测试来解决失败（`AGENTS.md` 第 10 条）。

## 7. PC 浏览器验收

正式验收尺寸：1366×768 与 1920×1080。

| 场景 | 数据 | 要求 |
|---|---|---|
| 无 DEM 降级（WP0） | 合成 A，目录未配置或 DEM 不覆盖 | 相机定位到路线、参考线可见、提示与操作正确 |
| 剖面联动（WP1） | 合成 A | 双向联动、无 DEM 时标注「未贴地」 |
| 有 DEM 的完整流程（WP1–WP5） | 刘机指定的 DEM 覆盖内路线 | 贴地着色、特征点、视域叠加、通视、飞行 |
| 1366×768 布局 | — | 剖面展开后视口高度达标、无横向溢出、按钮可见 |

- 涉及真实 DEM 和真实路线的截图标注「含真实位置」，只交给刘机，由刘机决定是否转给他人；
- 浏览器或本地数据不可用时如实报告，不能用构建成功代替浏览器验收；
- 无法验证的项目标记为 `NOT_VERIFIED`，不得直接标记通过。

## 8. 回归范围

必须验证以下已有功能不受影响：GPX 导入、多轨迹段、路线分析指标与剖面、二维剖面联动、双路线对比、三维 DEM 地表加载、分块 DEM、贴地路线、TIN、本地影像纹理、高程查询、景观分析（地形因子、视域、走廊、WorldCover、成果保存）、遥感页面、全局活动路线。

## 9. 开发执行顺序

### Phase 0：开发前基线检查与方案（不改代码）

1. 读取 `AGENTS.md`、`docs/PROJECT_SPEC.md`、`docs/TASKS.md` 和本任务书；
2. 检查 Git 分支、HEAD 和工作区状态，记录基线；
3. 按第 4 节阅读源码，核对第 1.2 节描述；不一致的地方先报告；
4. 输出实现方案：修改文件清单、新增文件、数据流、拾取模式设计、新接口定义、测试清单、预计轮次；
5. **等待刘机确认后再进入 Phase 1。**

### Phase 1（第一轮）：WP0 → WP1 → WP2

完成后运行测试，做两种分辨率的浏览器验收，提交阶段报告，等待刘机确认后进入第二轮。

### Phase 2（第二轮）：WP3 → WP4 → WP5

同样完成测试、浏览器验收和阶段报告。

### Phase 3：交付报告

见第 16 节。

## 10. 工作区保护

开发过程中必须保护：原始 GPX、GPX 轨迹分段、DEM、TIN、`dem-grid-full-v1`、GeoPackage、本地遥感影像、景观成果、历史报告、用户已有的未提交修改，以及 `docs/MUSE_REVIEW/` 下的审阅资料。

禁止：Git reset、Git clean、用 Git checkout 覆盖现有工作、Git stash、删除或重建用户文件、覆盖现有数据、无必要的大规模重构、修改与本轮目标无关的模块。

不得擅自提交或推送 Git。

## 11. 明确禁止的范围

本轮开发不包含：

1. **安装数据库或任何新依赖**（PostgreSQL、PostGIS、SpatiaLite、新的 npm / pip 包等）；
2. **新建或修改 GeoPackage Schema**，不把几何写入数据库（属于下一阶段）；
3. 修改正式空间数据；
4. 远程路线检索、在线 GPX 下载；
5. 遥感真实数据下载、Earth Search 真实请求、CDSE 或 GSCloud 认证；
6. Cesium ion token 或任何在线地形 / 影像服务；
7. 新增 Windows 服务、系统配置修改、虚拟化或 WSL 配置变更；
8. R03 恢复、R03 自检、R02 测试、R01 真实请求、D2 部署、真实 G4、D6–D10；
9. 把视域、通视结果描述为客观安全结论。

## 12. 停止条件

出现以下任一情况，必须停止相关操作并报告：

- 核心治理文件与本任务书冲突；
- 工作区存在可能被覆盖的既有改动；
- 必须新增依赖、安装数据库或修改 GeoPackage Schema 才能完成；
- 必须访问外部数据源或在线服务；
- DEM 表面现有实现无法支持视域纹理叠加，需要较大重构；
- 拾取模式改造会破坏现有高程查询；
- 需要新增两点通视以外的后端接口；
- 发现已有实现与本任务目标重复；
- 性能无法接受，例如真实轨迹着色后明显卡顿，且需要改变渲染架构。

不得自行突破停止条件。

## 13. 最终验收标准

本任务只有同时满足以下条件才算完成：

- 无 DEM 时相机定位到路线，显示参考线，提示正确（WP0）；
- 剖面与三维双向联动，与路线分析页行为一致（WP1）；
- 贴地路线按 GPS 剖面坡度着色，null 坡度为灰色，不跨段连线，图例写明口径（WP2）；
- 特征点标注正确，并能联动剖面（WP2）；
- 视域结果正确叠加，DEM 不一致时拒绝，分块 DEM 时有明确提示（WP3）；
- 两点通视接口与前端完成，NoData 不输出伪结果，局限说明完整（WP4）；
- 飞行漫游可用，断点处跳转不连线，手动操作时暂停，尊重减少动态效果设置（WP5）；
- 合成数据测试与回归测试全部通过；
- 1366×768 与 1920×1080 浏览器验收通过，或按规则标记 `NOT_VERIFIED`；
- 没有新增依赖、没有修改 Schema、没有外部请求；
- 工作区保护检查通过。

## 14. R03 冻结与审批门保护

R03 正式状态保持 `RECOVERY_ATTEMPT_CLOSED_WITH_EVIDENCE_UNVERIFIED`，原始证据 `UNVERIFIED`。

以下状态全部保持原样：G0 未通过；R03 自检未批准、未执行；R02 为 `R02_NO_GO`，98 个变体全部未执行；R01 为 `BLOCKED_USER_APPROVAL_REQUIRED / NOT_EXECUTED`；D2 未批准；真实 G4 未批准；D6–D10 未批准。

本任务不重新打开 R03，也不改变任何独立审批门。

## 15. 授权说明

- 刘机把本任务书发给 Codex，即授权执行 **Phase 0**（阅读、核对、出方案，不修改任何文件）；
- Phase 0 方案经刘机明确确认后，才可修改源码和测试；
- 每一轮结束后都要等刘机确认，再进入下一轮；
- 需要刘机本机 DEM 覆盖内路线时，先列出候选路线（只写文件名和所属 DEM，不贴坐标），由刘机指定。

## 16. 最终交付

Codex 应提供：

1. 完整功能实现；
2. 修改文件清单和新增文件清单；
3. 新增接口 `POST /api/landscape/line-of-sight` 的说明（同步到 README 的 API 一节）；
4. 高程口径与复用说明（哪些来自 GPS、哪些来自 DEM，复用了哪些函数）；
5. 合成数据测试报告与回归测试报告；
6. 两种分辨率的浏览器验收证据（截图、关键交互录屏）；
7. 工作区与 Git 状态报告（前后 `git status` 对比）；
8. 未解决问题与 `NOT_VERIFIED` 清单；
9. 可供课程报告使用的简要功能说明：每个 WP 一段，说明用到的三维 GIS 方法（地形采样、通视分析、视域、贴地、相机控制等）。

---

**任务书结束。**
