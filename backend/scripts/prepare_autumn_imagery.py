"""Crop a selected Sentinel-2 L2A STAC scene to the private local GPX AOI.

This script makes no catalog query. Supply a reviewed STAC item JSON locally.
Only the required COG blocks are read over HTTPS; no full scene is downloaded.
"""

import argparse
from datetime import date
import json
from pathlib import Path
import sys

import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.windows import from_bounds as window_from_bounds
from rasterio.warp import reproject, Resampling, transform_bounds
from pyproj import Geod

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.gpx import parse_gpx  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
GEOD = Geod(ellps="WGS84")


def render_rgb(bands, destination):
    valid = np.all(bands > 0, axis=0)
    if valid.mean() < 0.95:
        raise ValueError(f"研究区有效像元仅 {valid.mean():.1%}，请换一景")
    low, high = np.percentile(bands[:, valid], (2, 98))
    scaled = np.clip((bands.astype(np.float32) - low) / max(high - low, 1), 0, 1)
    rgb = np.clip(scaled ** 0.9 * 255, 0, 255).astype(np.uint8)
    with rasterio.open(destination, "w", driver="PNG", width=bands.shape[2], height=bands.shape[1],
                       count=3, dtype="uint8") as display:
        display.write(rgb)


def main():
    parser = argparse.ArgumentParser(description="裁剪已选定的 Sentinel-2 L2A 真彩色影像")
    parser.add_argument("item_json", type=Path, help="经人工核实的 STAC Item JSON")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/remote_sensing/wugongshan")
    args = parser.parse_args()
    item = json.loads(args.item_json.read_text(encoding="utf-8"))
    props = item["properties"]
    acquired = props["datetime"][:10]
    cloud = float(props["eo:cloud_cover"])
    if acquired[5:7] not in ("09", "10") or acquired[:4] not in ("2025", "2026") or cloud > 20:
        raise ValueError("仅接受 2025/2026 年 9–10 月且场景云量不超过 20% 的影像")
    track = parse_gpx((ROOT / "data/raw/wugongshan-original.gpx").read_bytes())
    extent = track["bounds"]
    bounds = (extent["west"] - 0.008, extent["south"] - 0.008,
              extent["east"] + 0.008, extent["north"] + 0.008)
    item_bounds = item["bbox"]
    if not (item_bounds[0] <= bounds[0] and item_bounds[1] <= bounds[1] and item_bounds[2] >= bounds[2] and item_bounds[3] >= bounds[3]):
        raise ValueError("所选场景没有完整覆盖轨迹及缓冲区")
    center_lat = (bounds[1] + bounds[3]) / 2
    width_m = GEOD.inv(bounds[0], center_lat, bounds[2], center_lat)[2]
    height_m = GEOD.inv(bounds[0], bounds[1], bounds[0], bounds[3])[2]
    width, height = round(width_m / 10), round(height_m / 10)
    transform = from_bounds(*bounds, width, height)
    bands = np.zeros((3, height, width), dtype=np.uint16)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        for index, aliases in enumerate((('red', 'B04'), ('green', 'B03'), ('blue', 'B02'))):
            asset = next((item["assets"].get(key) for key in aliases if item["assets"].get(key)), None)
            if not asset:
                raise ValueError(f"缺少 {aliases[0]} 波段")
            href = asset["href"]
            if not href.startswith("https://"):
                raise ValueError("只读取公开 HTTPS 波段地址")
            with rasterio.open(href) as source:
                source_bounds = transform_bounds("EPSG:4326", source.crs, *bounds)
                window = window_from_bounds(*source_bounds, transform=source.transform).round_offsets().round_lengths()
                cropped = source.read(1, window=window, boundless=True, fill_value=0)
                reproject(cropped, bands[index], src_transform=source.window_transform(window), src_crs=source.crs,
                          src_nodata=source.nodata or 0, dst_transform=transform, dst_crs="EPSG:4326",
                          dst_nodata=0, resampling=Resampling.bilinear)
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    with rasterio.open(output / "autumn-bands.tif", "w", driver="GTiff", width=width, height=height,
                       count=3, dtype="uint16", crs="EPSG:4326", transform=transform, nodata=0,
                       compress="deflate", tiled=True) as dest:
        dest.write(bands)
        dest.descriptions = ("Sentinel-2 B04 red", "Sentinel-2 B03 green", "Sentinel-2 B02 blue")
    render_rgb(bands, output / "autumn-rgb.png")
    metadata = {"source": "Copernicus Sentinel-2 L2A / Element 84 Earth Search COG", "scene_id": item["id"],
                "acquired_on": acquired, "downloaded_on": date.today().isoformat(), "cloud_cover_pct": cloud, "cloud_cover_note": "整景元数据，非轨迹局部云量",
                "resolution_m": 10, "crs": "EPSG:4326", "original_crs": str(source.crs),
                "bounds": {"west": bounds[0], "south": bounds[1], "east": bounds[2], "north": bounds[3]},
                "processing": "B04/B03/B02，轨迹边界外扩 0.008°；COG 按需读取；双线性重投影至 EPSG:4326 约 10 m；三波段共用有效像元 2–98 百分位拉伸和 0.9 gamma 显示。autumn-bands.tif 保留地理参考与原始 DN。",
                "catalog_item": item.get("self_href") or next((link["href"] for link in item.get("links", []) if link.get("rel") == "self"), None)}
    (output / "autumn-rgb.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成：{output}，{width}×{height}，{acquired}，整景云量 {cloud}%")


if __name__ == "__main__":
    main()
