"""ESA WorldCover centreline sampling; classes describe cover, not visible scenery."""

import os
from collections import defaultdict
from pathlib import Path

import rasterio
from rasterio.warp import transform

from .analysis import analyze

CLASSES = {
    10: ("树木覆盖", "#006400"), 20: ("灌木地", "#ffbb22"),
    30: ("草地", "#ffff4c"), 40: ("耕地", "#f096ff"),
    50: ("建设用地", "#fa0000"), 60: ("裸地或稀疏植被", "#b4b4b4"),
    70: ("冰雪", "#f0f0f0"), 80: ("永久水体", "#0064c8"),
    90: ("草本湿地", "#0096a0"), 95: ("红树林", "#00cf75"),
    100: ("苔藓与地衣", "#fae6a0"),
}


class LandcoverError(ValueError):
    pass


def dataset_path():
    value = os.getenv("HIKINGGIS_LANDCOVER_PATH", "")
    path = Path(value).expanduser().resolve() if value else Path(__file__).resolve().parents[2] / "data/landcover/wugongshan-worldcover-2021.tif"
    if not path.is_file() or path.suffix.lower() not in {".tif", ".tiff"}:
        raise LandcoverError("本地土地覆盖 GeoTIFF 不存在；请按 README 准备数据")
    return path


def status():
    try:
        with rasterio.open(dataset_path()) as raster:
            if raster.crs is None or raster.count < 1:
                raise LandcoverError("土地覆盖栅格缺少坐标系或分类波段")
            return {"available": True, "dataset_id": "esa-worldcover-2021-v200", "source": "ESA WorldCover 2021 v200", "license": "CC BY 4.0", "crs": str(raster.crs), "resolution": list(map(abs, raster.res)), "nodata": raster.nodata, "year": 2021, "message": "本地土地覆盖栅格可用"}
    except (LandcoverError, rasterio.errors.RasterioError) as exc:
        return {"available": False, "message": str(exc)}


def sample_class(raster, lon, lat):
    x, y = transform("EPSG:4326", raster.crs, [lon], [lat])
    if not (raster.bounds.left <= x[0] < raster.bounds.right and raster.bounds.bottom < y[0] <= raster.bounds.top):
        return None
    value = next(raster.sample([(x[0], y[0])], masked=True))[0]
    if getattr(value, "mask", False):
        return None
    code = int(value)
    return code if code in CLASSES else None


def analyze_landcover(track, raster, spacing_m=10):
    profile = analyze(track, spacing_m)["profile"]
    lengths = defaultdict(float)
    samples = []
    covered = 0.0
    total = 0.0
    previous = None
    for point in profile:
        code = sample_class(raster, point["lon"], point["lat"])
        samples.append({"lon": point["lon"], "lat": point["lat"], "distance_m": point["distance_m"], "segment_index": point["segment_index"], "class_code": code})
        if previous is not None and previous["segment_index"] == point["segment_index"]:
            length = point["distance_m"] - previous["distance_m"]
            total += length
            if code is not None:
                lengths[code] += length
                covered += length
        previous = point
    class_stats = [{"class_code": code, "label": CLASSES[code][0], "color": CLASSES[code][1], "length_m": round(length, 2), "pct": round(length / covered * 100, 2) if covered else 0} for code, length in sorted(lengths.items())]
    warnings = ["按路线中心线每 10 m 采样，长度占比不是缓冲区面积占比；分类年份为 2021，不能代表当前现场状态或可见景色"]
    if covered < total:
        warnings.append("部分路线超出栅格范围、为 NoData 或未识别类别")
    return {"dataset_id": "esa-worldcover-2021-v200", "buffer_m": 0, "spacing_m": spacing_m, "class_stats": class_stats, "coverage_pct": round(covered / total * 100, 2) if total else 0, "samples": samples, "warnings": warnings}
