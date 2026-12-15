"""Prepare a local FABDEM crop with independently checked EGM2008 conversion.

The input files are never edited. Existing outputs are never overwritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pyproj
import rasterio
from pyproj import Geod, datadir
from pyproj.transformer import TransformerGroup
from rasterio.windows import Window, from_bounds, transform as window_transform


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def bilinear_geoid(grid: rasterio.io.DatasetReader, lon: float, lat: float) -> float:
    """Independently interpolate point-centered geoid values, without PROJ."""
    x, y = (~grid.transform) * (lon, lat)
    col, row = x - 0.5, y - 0.5
    c, r = math.floor(col), math.floor(row)
    if c < 0 or r < 0 or c + 1 >= grid.width or r + 1 >= grid.height:
        raise ValueError("大地水准面网格不能覆盖采样点")
    v = grid.read(1, window=Window(c, r, 2, 2)).astype("float64")
    if not np.isfinite(v).all() or (grid.nodata is not None and (v == grid.nodata).any()):
        raise ValueError("大地水准面网格含无效值")
    dx, dy = col - c, row - r
    return float(v[0, 0] * (1-dx) * (1-dy) + v[0, 1] * dx * (1-dy)
                 + v[1, 0] * (1-dx) * dy + v[1, 1] * dx * dy)


def prepare(gpx: Path, raw: Path, grid_path: Path, output: Path, buffer_m: float) -> dict:
    if not math.isfinite(buffer_m) or buffer_m <= 0:
        raise ValueError("缓冲距离必须为正数，单位米")
    files = [output / "fabdem_egm2008.tif", output / "fabdem_wgs84_ellipsoidal.tif", output / "metadata.json"]
    if any(p.exists() for p in files):
        raise FileExistsError("输出已存在；为保护数据，拒绝覆盖")
    pts = [(float(x.attrib['lon']), float(x.attrib['lat']))
           for x in ET.parse(gpx).iter() if x.tag.rsplit('}', 1)[-1] == 'trkpt']
    if not pts or any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in pts):
        raise ValueError("GPX 没有有效轨迹点")
    lons, lats = zip(*pts)
    west, east, south, north = min(lons), max(lons), min(lats), max(lats)
    geod = Geod(ellps="WGS84")
    # Buffer each corner with WGS84 geodesics; use the outer bounds.
    expanded = [geod.fwd(x, y, az, buffer_m)[:2]
                for x in (west, east) for y in (south, north) for az in (0, 90, 180, 270)]
    bounds = (min(x for x, _ in expanded), min(y for _, y in expanded),
              max(x for x, _ in expanded), max(y for _, y in expanded))
    datadir.append_data_dir(str(grid_path.resolve().parent))
    group = TransformerGroup("EPSG:4326+3855", "EPSG:4979", always_xy=True, allow_ballpark=False)
    if not group.best_available or not group.transformers:
        raise ValueError("缺少可用的 EGM2008 到 WGS84 椭球高转换")
    transformer = group.transformers[0]
    if grid_path.name not in (transformer.to_proj4() or ""):
        raise ValueError("PROJ 未选择指定的 EGM2008 网格")
    with rasterio.open(raw) as src, rasterio.open(grid_path) as grid:
        if src.crs != rasterio.crs.CRS.from_epsg(4326) or src.count != 1:
            raise ValueError("FABDEM 水平坐标系或波段不符合预期")
        if not (src.bounds.left <= bounds[0] and src.bounds.bottom <= bounds[1]
                and src.bounds.right >= bounds[2] and src.bounds.top >= bounds[3]):
            raise ValueError("原始瓦片无法完整覆盖缓冲范围")
        w = from_bounds(*bounds, transform=src.transform)
        c0, r0 = math.floor(w.col_off), math.floor(w.row_off)
        c1, r1 = math.ceil(w.col_off + w.width), math.ceil(w.row_off + w.height)
        window = Window(c0, r0, c1-c0, r1-r0)
        values = src.read(1, window=window, masked=True)
        mask = np.ma.getmaskarray(values) | ~np.isfinite(values.data)
        if mask.all():
            raise ValueError("裁剪区域没有有效高程")
        tr = window_transform(window, src.transform)
        rr, cc = np.indices(values.shape)
        xs = tr.c + (cc + .5) * tr.a + (rr + .5) * tr.b
        ys = tr.f + (cc + .5) * tr.d + (rr + .5) * tr.e
        valid_r, valid_c = np.where(~mask)
        sample_indices = np.linspace(0, len(valid_r)-1, min(9, len(valid_r)), dtype=int)
        samples = []
        for i in sample_indices:
            row, col = valid_r[i], valid_c[i]
            lon, lat, height = float(xs[row, col]), float(ys[row, col]), float(values.data[row, col])
            undulation = bilinear_geoid(grid, lon, lat)
            result = transformer.transform(lon, lat, height, errcheck=True)[2]
            difference = result - (height + undulation)
            if abs(difference) > 0.001:
                raise ValueError("PROJ 与独立双线性插值结果不一致")
            samples.append(dict(lon=lon, lat=lat, orthometric_m=height,
                                geoid_undulation_m=undulation, ellipsoidal_m=result,
                                independent_difference_m=difference))
        ellipsoid = np.full(values.shape, -9999, dtype="float32")
        transformed = transformer.transform(xs[~mask], ys[~mask], values.data[~mask], errcheck=True)[2]
        if not np.isfinite(transformed).all():
            raise ValueError("转换产生非有限高程")
        ellipsoid[~mask] = transformed
        profile = src.profile.copy()
        profile.update(width=window.width, height=window.height, transform=tr,
                       dtype="float32", nodata=-9999, compress="deflate")
        output.mkdir(parents=True, exist_ok=True)
        for dest, data, vertical in ((files[0], values.filled(-9999), "EGM2008 orthometric EPSG:3855"),
                                     (files[1], ellipsoid, "WGS84 ellipsoidal EPSG:4979")):
            with rasterio.open(dest, "w", **profile) as dst:
                dst.write(data.astype("float32"), 1)
                dst.update_tags(AREA_OR_POINT="Point", VERTICAL_DATUM=vertical,
                                SOURCE="FABDEM V1-2, University of Bristol and Fathom")
        valid = values.data[~mask]
        metadata = dict(source_url="https://doi.org/10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn",
                        license="CC BY-NC-SA 4.0", grid_url="https://cdn.proj.org/us_nga_egm08_25.tif",
                        grid_license="Public Domain", source_sha256=sha256(raw), grid_sha256=sha256(grid_path),
                        gpx_sha256=sha256(gpx), buffer_m=buffer_m, requested_bounds=bounds,
                        crop_bounds=tuple(rasterio.windows.bounds(window, src.transform)),
                        resolution=list(src.res), shape=list(values.shape), nodata=-9999,
                        valid_count=int((~mask).sum()), nodata_count=int(mask.sum()),
                        orthometric_stats_m=dict(min=float(valid.min()), max=float(valid.max()), mean=float(valid.mean())),
                        transformer=transformer.description, proj_pipeline=transformer.to_proj4(),
                        samples=samples, rasterio_version=rasterio.__version__, pyproj_version=pyproj.__version__,
                        proj_version=pyproj.proj_version_str,
                        outputs={p.name: sha256(p) for p in files[:2]})
        files[2].write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="安全裁剪 FABDEM 并验证 EGM2008 转椭球高")
    parser.add_argument("--gpx", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--geoid", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--buffer-m", type=float, default=3000)
    args = parser.parse_args()
    result = prepare(args.gpx, args.raw, args.geoid, args.output, args.buffer_m)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
