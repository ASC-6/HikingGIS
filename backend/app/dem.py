"""Read an explicitly configured local GeoTIFF. No remote data is fetched."""

import json
import os
from math import isfinite
from pathlib import Path

import rasterio
from rasterio.warp import transform

REQUIRED_METADATA = {"source", "license", "acquired_on", "vertical_datum"}


class DEMError(ValueError):
    pass


def configured_dem():
    value = os.getenv("HIKINGGIS_DEM_PATH", "")
    if not value:
        raise DEMError("未配置本地 DEM；请先确认数据授权并设置 HIKINGGIS_DEM_PATH")
    path = Path(value).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() not in {".tif", ".tiff"}:
        raise DEMError("DEM 文件不存在或不是 GeoTIFF")
    metadata_path = path.with_suffix(".metadata.json")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DEMError("缺少有效的 DEM 元数据 JSON") from exc
    if not isinstance(metadata, dict) or any(not metadata.get(key) for key in REQUIRED_METADATA):
        raise DEMError("DEM 元数据须填写来源、许可证、获取日期和垂直基准")
    return path, metadata


def describe_dem():
    try:
        path, metadata = configured_dem()
        with rasterio.open(path) as raster:
            if raster.crs is None:
                raise DEMError("DEM 缺少水平坐标系")
            return {"available": True, "message": "本地 DEM 可用", "source": metadata["source"], "license": metadata["license"], "acquired_on": metadata["acquired_on"], "vertical_datum": metadata["vertical_datum"], "crs": str(raster.crs), "resolution": [abs(raster.res[0]), abs(raster.res[1])], "nodata": raster.nodata}
    except (DEMError, rasterio.errors.RasterioError) as exc:
        return {"available": False, "message": str(exc)}


def sample_dem(raster, lon: float, lat: float):
    if raster.crs is None:
        raise DEMError("DEM 缺少水平坐标系")
    x, y = transform("EPSG:4326", raster.crs, [lon], [lat])
    x, y = x[0], y[0]
    if not (raster.bounds.left <= x <= raster.bounds.right and raster.bounds.bottom <= y <= raster.bounds.top):
        return None
    value = next(raster.sample([(x, y)], masked=True))[0]
    if getattr(value, "mask", False):
        return None
    elevation = float(value)
    return elevation if isfinite(elevation) and (raster.nodata is None or elevation != raster.nodata) else None
