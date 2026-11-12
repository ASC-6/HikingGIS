# V2.0 测试报告

日期：2026-11-11。测试使用本机既有依赖，无新增运行依赖。

## 分阶段记录

| 阶段 | 检查与结果 |
| --- | --- |
| 改前基线 | 前端 8 项、后端 16 项通过；前端类型/lint 与后端 Ruff 通过 |
| 1. 统一真实数据流 | 前端 11 项、后端 18 项通过；同 ID、换路线、刷新失效和异步旧响应保护 |
| 2. 指标与综合图 | 前端 13 项、后端 21 项通过；初次 ECharts 类型导入错误已修正，随后 typecheck 通过 |
| 3. 极值和联动 | 前端 16 项通过，类型检查通过；覆盖真实分段拾取、断点空隙与重叠分段 |
| 4–5. 全屏、视觉和交付 | 前端 16 项、后端 23 项通过；ESLint 无错误/警告，TypeScript、Ruff、生产构建通过；浏览器 20 项通过 |

## 命令

在 `E:\1HikingGIS\frontend`：

```powershell
npm run lint
npm run typecheck
npm test
npm run build
```

结果：ESLint 通过，vue-tsc 通过，Vitest 6 个文件/16 项通过；Vite 生产构建成功。保留 Node 22.11.0 版本警告和 JS 大于 500 kB 提示，不静默关闭警告。

在 `E:\1HikingGIS`：

```powershell
$env:PYTHONPATH='E:\1HikingGIS\backend\.deps;E:\1HikingGIS\backend'
python -m ruff check backend/app backend/tests
python -m pytest backend/tests -q
```

结果：Ruff 通过，pytest 23 项通过。1 条既有 Starlette/AnyIO 弃用警告。未增加 Python 静态类型检查器，TypeScript 检查只指前端。

## 单元/API 覆盖

- 原有真实 GPX 5 段/17,368 点、XML 实体、上传大小、坐标校验、WGS84 测地线、零距离、缺高程、DEM/NoData、WorldCover 和标注测试保留。
- 新增通用轨迹几何与分析返回同 ID，另一地区导入，未命名轨迹使用文件名，失效 ID 真实 404。
- 无效坐标中断拆段，不生成连接距离；影像元数据损坏返回可理解 409。
- 坡度 ±5% 边界、20 m 与 5 m 不等距区间按长度加权、缺失区间排除、百分比合计 100%。
- 全缺高程、单点/零有效区间显示不可用与原因；真实武功山距离、爬升、下降、1,033 点剖面和极值回归。
- 前端 currentTrackId 存储/恢复/清理，旧异步请求不覆盖新路线。
- 数值里程和分段模型，完整保留段首，色带不跨段或缺值，图片完全覆盖判断，地图正确分段拾取。
- 旧 mock 测试文件保留并改写为演示入口禁用回归检查，没有通过删除测试掩盖失败。

## 浏览器自动化

执行：`node scripts/verify-v2-browser.mjs`。

前置：本机前端 5173、后端 8000；独立测试 Chrome 启用本地调试端口 9226。脚本使用 Node 自带 WebSocket / fetch，无新安装 Playwright 依赖。真实文件只发送到 localhost。测试配置与截图均留本机。

20 项通过，完整机器可读记录见 `browser-results.json`：

1. 空状态不默认读取武功山。
2. 武功山普通导入后地图五段与距离一致。
3. ECharts 两个 x 轴均为 value，五个高程系列保留全部 1,033 点，坡度区间为实际距离宽度。
4. 最高点卡片定位到 API 返回的同一里程、坐标和第 3 段。
5. 鼠标悬停高程曲线更新地图。
6. 鼠标点击真实第 5 段，剖面关联同段。
7. 三模式切换。
8. 切模块保持路线和地图缩放。
9. 全屏回退进入，视图保持。
10. 全屏极值联动。
11. 分析浮层收起/展开和图表 resize。
12. Esc 退出。
13. 1366×768 普通及沉浸视图不溢出，唯一浮层水平居中，地图 SVG 底部在浮层上方。
14. 1920×1080 同上。
15. reduced-motion 下无浮层动画。
16. 异地合成 GPX 成功替换，2 段/1 Waypoint，影像不误配，缺高程留空。
17. 刷新验证并恢复当前 ID。
18. 后端返回真实失效 ID 404，旧指标完全清空。
19. 390 px 窄屏无横向溢出。
20. 以上操作无未捕获脚本异常。

测试脚本最初对最高点里程使用了错误常量，失败后改为读取分析 API 的真实最高点里程进行对照，未改业务数据或放宽断言。最终完整重跑通过。

## 视觉检查与人工验收边界

逐张查看了实际普通/沉浸截图和异地缺高程截图，核对布局、颜色、分段空隙、色带和质量覆盖率。截图不是生成的效果图。

原生 Fullscreen API 在无头 Chrome 返回 not granted，已验证 CSS 回退。补充 Edge 人工验收可进入首页，但上传接口要求扩展本地文件权限；原生选择器尝试被 Computer Use 的 URL 验证机制停止。因而“真实桌面原生全屏成功 + 完整人工操作验收”尚未完成，不把自动化结果等同于人工验收通过。

## 数据完整性

`data-integrity.json`：改前记录的 14 个 data 文件 SHA256 全部保持一致，包括原始 GPX、Sentinel-2、WorldCover 和来源元数据。`frontend/package-lock.json`、`backend/requirements.txt` 未改变。

Skill 核验记录见 `skills-manifest.json`：官方提交对照的 75+2 个安装文件全部相符。
