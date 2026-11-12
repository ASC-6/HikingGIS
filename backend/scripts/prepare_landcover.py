"""Crop an already downloaded WorldCover tile around the private local GPX."""

import sys
from pathlib import Path

import rasterio
from rasterio.windows import from_bounds, transform

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.gpx import parse_gpx  # noqa: E402


def prepare(source: str, gpx: Path, destination: Path, margin_degrees: float = 0.01):
    bounds = parse_gpx(gpx.read_bytes())["bounds"]
    with rasterio.open(source) as raster:
        if str(raster.crs) != "EPSG:4326":
            raise ValueError("裁剪脚本要求 WorldCover EPSG:4326 瓦片")
        window = from_bounds(bounds["west"] - margin_degrees, bounds["south"] - margin_degrees, bounds["east"] + margin_degrees, bounds["north"] + margin_degrees, raster.transform).round_offsets().round_lengths()
        data = raster.read(1, window=window, boundless=True, fill_value=raster.nodata or 0)
        profile = raster.profile.copy()
        profile.update(width=data.shape[1], height=data.shape[0], transform=transform(window, raster.transform), compress="deflate")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(destination, "w", **profile) as output:
            output.write(data, 1)
    print(f"已裁剪至 {destination}，尺寸 {data.shape[1]}×{data.shape[0]} 像素")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("用法: python scripts/prepare_landcover.py 原始瓦片.tif 原始轨迹.gpx 输出.tif")
    prepare(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
