# HikingGIS 项目目录树

由 `python scripts/generate-project-tree.py` 从当前目录生成。依赖、缓存、原始数据、截图和备份目录折叠，不列出私人数据文件。

```text
HikingGIS/
├── .agents/  # 本项目可复用的设计 Skill
│   └── skills/
│       ├── frontend-design/
│       │   ├── LICENSE.txt
│       │   └── SKILL.md
│       └── ui-ux-pro-max/
│           ├── data/
│           │   ├── stacks/
│           │   │   ├── angular.csv
│           │   │   ├── astro.csv
│           │   │   ├── avalonia.csv
│           │   │   ├── flutter.csv
│           │   │   ├── html-tailwind.csv
│           │   │   ├── javafx.csv
│           │   │   ├── jetpack-compose.csv
│           │   │   ├── laravel.csv
│           │   │   ├── nextjs.csv
│           │   │   ├── nuxt-ui.csv
│           │   │   ├── nuxtjs.csv
│           │   │   ├── react-native.csv
│           │   │   ├── react.csv
│           │   │   ├── shadcn.csv
│           │   │   ├── svelte.csv
│           │   │   ├── swiftui.csv
│           │   │   ├── threejs.csv
│           │   │   ├── uno.csv
│           │   │   ├── uwp.csv
│           │   │   ├── vue.csv
│           │   │   ├── winui.csv
│           │   │   └── wpf.csv
│           │   ├── app-interface.csv
│           │   ├── catalog-summary.json
│           │   ├── charts.csv
│           │   ├── colors.csv
│           │   ├── data-provenance.json
│           │   ├── google-font-licenses.json
│           │   ├── google-fonts.csv
│           │   ├── icons.csv
│           │   ├── landing.csv
│           │   ├── motion.csv
│           │   ├── phosphor-icons-upstream.json
│           │   ├── products.csv
│           │   ├── react-performance.csv
│           │   ├── styles.csv
│           │   ├── typography.csv
│           │   ├── ui-reasoning.csv
│           │   └── ux-guidelines.csv
│           ├── references/
│           │   ├── pro-rules.md
│           │   └── quick-reference.md
│           ├── scripts/
│           │   ├── tests/
│           │   │   ├── fixtures/
│           │   │   │   ├── catalogs/
│           │   │   │   │   ├── google-api.json
│           │   │   │   │   ├── google-catalog.json
│           │   │   │   │   ├── google-existing.csv
│           │   │   │   │   ├── google-metadata.json
│           │   │   │   │   ├── google-overrides.json
│           │   │   │   │   ├── icons-curated.csv
│           │   │   │   │   ├── phosphor-core.json
│           │   │   │   │   ├── phosphor-package.json
│           │   │   │   │   ├── phosphor-react-exports.json
│           │   │   │   │   └── phosphor-react-package.json
│           │   │   │   ├── relevance-baseline.json
│           │   │   │   ├── relevance-cases.json
│           │   │   │   └── relevance-thresholds.json
│           │   │   ├── test_catalog_refresh.py
│           │   │   ├── test_catalog_summary_line_endings.py
│           │   │   ├── test_core.py
│           │   │   ├── test_core_data_quality.py
│           │   │   ├── test_data_contracts.py
│           │   │   ├── test_design_system_mode.py
│           │   │   ├── test_design_system_stack.py
│           │   │   ├── test_ime_composition.py
│           │   │   ├── test_native_desktop_stack_freshness.py
│           │   │   ├── test_relevance_evaluator.py
│           │   │   ├── test_rtl_support.py
│           │   │   ├── test_skill_script_paths.py
│           │   │   ├── test_style_taxonomy.py
│           │   │   ├── test_text_layout_resilience.py
│           │   │   └── test_web_stack_freshness.py
│           │   ├── core.py
│           │   ├── design_system.py
│           │   ├── reasoning_contract.py
│           │   ├── search.py
│           │   └── validate_data.py
│           ├── LICENSE
│           └── SKILL.md
├── .git/  # Git 历史与分支元数据，不手工编辑
├── .pytest_cache/  # 生成内容/本地资源，仅展示目录
├── .ruff_cache/  # 生成内容/本地资源，仅展示目录
├── backend/  # 后端：FastAPI / Python
│   ├── .deps/  # 生成内容/本地资源，仅展示目录
│   ├── .pytest_cache/  # 生成内容/本地资源，仅展示目录
│   ├── .ruff_cache/  # 生成内容/本地资源，仅展示目录
│   ├── app/  # API 与分析算法
│   │   ├── __pycache__/  # 生成内容/本地资源，仅展示目录
│   │   ├── __init__.py
│   │   ├── analysis.py  # 测地线、剖面、坡度与质量
│   │   ├── dem.py
│   │   ├── gpx.py  # GPX 安全解析与分段
│   │   ├── landcover.py
│   │   ├── main.py  # API 入口与内存轨迹存储
│   │   └── viewpoints.py
│   ├── scripts/
│   │   ├── __pycache__/  # 生成内容/本地资源，仅展示目录
│   │   ├── prepare_autumn_imagery.py
│   │   └── prepare_landcover.py
│   ├── tests/  # 后端测试与合成夹具
│   │   ├── __pycache__/  # 生成内容/本地资源，仅展示目录
│   │   ├── fixtures/  # 合成测试数据，可以入 Git
│   │   │   ├── invalid-coordinate.gpx
│   │   │   └── v2-other-region.gpx
│   │   ├── test_analysis.py
│   │   ├── test_api.py
│   │   ├── test_dem.py
│   │   └── test_landcover_viewpoints.py
│   ├── requirements.in
│   └── requirements.txt  # 锁定后端依赖版本，必须提交
├── backups/  # 历史快照与 Git bundle：不上传
├── data/  # 数据来源说明入 Git，实际数据只在本地备份
│   ├── landcover/  # WorldCover 原始/裁剪栅格：本地保存
│   ├── raw/  # 原始个人 GPX：不可修改，不入 Git
│   ├── remote_sensing/  # Sentinel-2 影像与元数据：本地保存
│   └── SOURCES.md  # 来源、许可、坐标系与分辨率
├── docs/  # 规格、任务、目录和操作文档
│   ├── screenshots/  # 生成内容/本地资源，仅展示目录
│   ├── v2/  # V2 交付与测试记录
│   │   ├── screenshots/  # 生成内容/本地资源，仅展示目录
│   │   ├── backend-lint-output.txt
│   │   ├── backend-test-output.txt
│   │   ├── browser-results.json
│   │   ├── data-integrity.json
│   │   ├── DELIVERY_REPORT.md
│   │   ├── dependency-integrity.json
│   │   ├── skills-manifest.json
│   │   ├── source-changes.json
│   │   └── TEST_REPORT.md
│   ├── HikingGIS_RouteAnalysis_V2_TASK.md
│   ├── PROJECT_SPEC.md
│   ├── PROJECT_TREE.html  # 本页面：可展开、搜索的离线目录树
│   ├── PROJECT_TREE.md  # 目录树文本版本
│   ├── SYSTEM_STATUS_AND_OPERATION_2026-11-10.md
│   ├── TASKS.md
│   ├── VERSION_CONTROL.md  # 提交、回退、备份与 GitHub 使用说明
│   └── VERSION_SETUP_REPORT.md
├── frontend/  # 前端：Vue 3 / TypeScript / Vite / ECharts
│   ├── dist/  # 生成内容/本地资源，仅展示目录
│   ├── node_modules/  # 生成内容/本地资源，仅展示目录
│   ├── src/  # 前端业务源码
│   │   ├── components/  # 地图、综合图和指标组件
│   │   │   ├── AnalysisChart.vue  # 高程/坡度数值轴图表
│   │   │   ├── RouteAnalysis.vue  # 二维路线地图、联动及全屏
│   │   │   └── RouteMetrics.vue  # 爬升下降、圆环及极值
│   │   ├── mock/
│   │   │   └── routes.test.ts
│   │   ├── services/
│   │   ├── api.ts  # 前后端 API 与类型约定
│   │   ├── App.vue  # 首页、导航与 GPX 导入
│   │   ├── cesium.test.ts
│   │   ├── chartModel.test.ts
│   │   ├── chartModel.ts
│   │   ├── currentTrack.test.ts
│   │   ├── currentTrack.ts  # 唯一当前路线状态与恢复
│   │   ├── main.ts
│   │   ├── profile.test.ts
│   │   ├── profile.ts
│   │   ├── routeMap.test.ts
│   │   ├── routeMap.ts
│   │   └── style.css
│   ├── eslint.config.js
│   ├── index.html
│   ├── package-lock.json  # 锁定前端依赖版本，必须提交
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── scripts/  # 开发、验证与版本维护脚本
│   ├── __pycache__/  # 生成内容/本地资源，仅展示目录
│   ├── audit-installed-ui-skills.py
│   ├── backup-project.py  # 创建并校验完整本地快照
│   ├── browser-session.mjs
│   ├── check-version-files.py  # 提交前检查敏感路径与常见密钥
│   ├── generate-project-tree.py  # 重新生成目录树
│   ├── project-tree-template.html
│   └── verify-v2-browser.mjs
├── .env.example  # 无密钥配置模板
├── .gitattributes  # 统一文本换行规则
├── .gitignore  # 哪些文件不得进入 Git
├── AGENTS.md  # 项目开发约束
└── README.md  # 项目入口、运行方式和已知限制
```

目录变化后重新运行生成命令。可视化版本：[PROJECT_TREE.html](PROJECT_TREE.html)。版本使用说明：[VERSION_CONTROL.md](VERSION_CONTROL.md)。
