# 数据来源记录

| 数据 | 来源与授权 | 坐标系与高程 | 分辨率 | 获取日期 | 用途与限制 |
| --- | --- | --- | --- | --- | --- |
| 武功山原始 GPX | 用户提供的个人真实记录；仅限本地课程实验，公开授权尚未确认 | WGS84，EPSG:4326；GPS 高程垂直基准未声明 | 原始轨迹点间距不固定，17,368 点、5 段 | 2026-10-27（项目包记录日期） | M1 导入、M2 距离与 GPS 高程分析；不上传第三方，不公开提交 |
| DEM | 尚未选定或下载，授权待确认 | 待确认水平与垂直基准 | 待确认 | 未获取 | 当前无 DEM，三维场景显示椭球；不提供 DEM 高程或地形结论 |
| ESA WorldCover 2021 v200 地表覆盖 | ESA WorldCover 官方公开瓦片 `ESA_WorldCover_10m_2021_v200_N27E114_Map.tif`；CC BY 4.0，展示时须署名 | EPSG:4326，分类栅格无高程基准 | 约 10 m，11 类；本地按 GPX 范围裁剪 | 2026-10-31 | M3 沿路线中心线每 10 m 采样；分类反映 2021 年地表覆盖，不等于可见景色、当前通行状态或安全结论 |
| 武功山秋季 Sentinel-2 L2A 真彩色 | Copernicus Sentinel-2；Element 84 Earth Search COG 公共目录，场景 `S2B_T50RKR_20261010T030327_L2A`；[Copernicus Sentinel Data Legal Notice](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice) 允许免费、充分、开放使用及改作；[Earth Search](https://github.com/Element84/earth-search) | 原波段 EPSG:32650；裁剪件 `data/remote_sensing/wugongshan/autumn-bands.tif` 为 EPSG:4326，B04/B03/B02 | 约 10 m，472×449 像元，轨迹外扩 0.008° | 成像 2026-10-10；本地获取 2026-10-31 | 整景云量 0.000995%，不是局部云量；COG 按需读取，双线性重投影，共用 2–98 百分位及 0.9 gamma 生成显示 PNG；GeoTIFF 保留地理参考与原始 DN。仅用于路线背景，不代表安全结论。 |

M2 的 DEM 准备流程：确认可公开/课程使用的数据产品及许可后，记录产品版本、获取日期、水平与垂直基准、分辨率和 NoData；依据轨迹范围加缓冲区裁剪本地副本；保留原始下载文件及处理记录。当前已实现本地 GeoTIFF 读取与采样接口，但未执行下载或裁剪，也未将 GPX GPS 高程当作 DEM 高程。

WorldCover 来源与许可：[ESA 官方数据页](https://esa-worldcover.org/en/data-access)。署名：© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium。产品引用：Zanaga et al. (2022), ESA WorldCover 10 m 2021 v200, DOI: 10.5281/zenodo.7254221。此产品 2021 v200 的全球总体精度并非 100%，局部山地分类可能偏差；沿线结果仅用于课程探索。
