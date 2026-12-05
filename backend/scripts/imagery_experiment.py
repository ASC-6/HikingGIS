"""Small local imagery experiment; never overwrites sources or downloads data.

Generate a unique derived directory, then optionally serve that directory on loopback.
The tile grid is local image pixels, NOT global XYZ/Web Mercator.
"""

import argparse
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import statistics
import threading
from time import perf_counter
from datetime import datetime, timezone, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import warnings

import numpy as np
from pyproj import Geod
import rasterio
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import NotGeoreferencedWarning

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = ROOT / 'data/remote_sensing/experiments'


def rgb_and_mask(bands, masks):
    """All source bands must be valid. Display black is not a NoData criterion."""
    if bands.shape != masks.shape or bands.ndim != 3 or bands.shape[0] != 3:
        raise ValueError('需要同尺寸的三个RGB波段与原始波段掩膜')
    valid = np.all(masks > 0, axis=0) & np.all(np.isfinite(bands), axis=0)
    if not valid.any():
        raise ValueError('没有有效像元，不能生成显示图')
    low, high = np.percentile(bands[:, valid], (2, 98))
    scaled = np.clip((bands.astype(np.float32) - low) / max(high - low, 1), 0, 1)
    rgb = np.clip(scaled ** .9 * 255, 0, 255).astype(np.uint8)
    rgba = np.concatenate((rgb, (valid.astype(np.uint8) * 255)[None]), axis=0)
    return rgba, valid, [float(low), float(high)]


def reduce_rgba(rgba, factor):
    """Box average in premultiplied-alpha space; transparent zeros never darken RGB."""
    if factor not in (1, 2, 4):
        raise ValueError('本实验只允许原生、1/2、1/4尺寸')
    if factor == 1:
        return rgba.copy()
    _, height, width = rgba.shape
    out = np.zeros((4, (height + factor - 1) // factor, (width + factor - 1) // factor), np.uint8)
    for y in range(out.shape[1]):
        for x in range(out.shape[2]):
            block = rgba[:, y*factor:min((y+1)*factor, height), x*factor:min((x+1)*factor, width)]
            weights = block[3].astype(np.float64) / 255
            if weights.sum():
                out[:3, y, x] = np.rint((block[:3] * weights).sum(axis=(1, 2)) / weights.sum()).astype(np.uint8)
            out[3, y, x] = round(float(weights.mean() * 255))
    return out


def write_png(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', NotGeoreferencedWarning)
        with rasterio.open(path, 'w', driver='PNG', width=values.shape[2], height=values.shape[1],
                           count=values.shape[0], dtype='uint8') as dest:
            dest.write(values)
            if values.shape[0] == 4:
                dest.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)


class ExperimentHandler(SimpleHTTPRequestHandler):
    """Only an explicitly chosen generated directory; conditional cache for local experiment."""

    def log_message(self, *_args):
        pass

    def send_head(self):
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / 'index.html'
        root = Path(self.directory).resolve()
        try:
            path.resolve().relative_to(root)
        except ValueError:
            self.send_error(403)
            return None
        if not path.is_file():
            self.send_error(404)
            return None
        etag = '"' + hashlib.sha256(path.read_bytes()).hexdigest() + '"'
        self.send_response(304 if self.headers.get('If-None-Match') == etag else 200)
        self.send_header('ETag', etag)
        self.send_header('Cache-Control', 'private, max-age=3600')
        self.send_header('Content-Type', self.guess_type(str(path)))
        if self.headers.get('If-None-Match') == etag:
            self.end_headers()
            return None
        self.send_header('Content-Length', str(path.stat().st_size))
        self.end_headers()
        return path.open('rb')


def http_benchmark(folder, groups):
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(ExperimentHandler, directory=str(folder)))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f'http://127.0.0.1:{server.server_port}/'
    results = []
    try:
        for name, paths in groups.items():
            etags, statuses, received = {}, [], 0
            started = perf_counter()
            for path in paths:
                with urlopen(base + path, timeout=10) as response:
                    received += len(response.read())
                    statuses.append(response.status)
                    etags[path] = response.headers['ETag']
            initial_ms = (perf_counter() - started) * 1000
            repeat_statuses, repeat_bytes = [], 0
            started = perf_counter()
            for path in paths:
                try:
                    with urlopen(Request(base + path, headers={'If-None-Match': etags[path]}), timeout=10) as response:
                        repeat_statuses.append(response.status)
                        repeat_bytes += len(response.read())
                except HTTPError as exc:
                    if exc.code != 304:
                        raise
                    repeat_statuses.append(304)
                    repeat_bytes += len(exc.read())
            results.append({'case': name, 'requests': len(paths), 'first_statuses': statuses,
                            'first_body_bytes': received, 'first_elapsed_ms': round(initial_ms, 3),
                            'conditional_statuses': repeat_statuses, 'conditional_body_bytes': repeat_bytes,
                            'conditional_elapsed_ms': round((perf_counter()-started)*1000, 3)})
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
    return results


def build(source, output, tile_size=128):
    source = source.resolve()
    output = output.resolve()
    output.relative_to(EXPERIMENTS.resolve())
    if tile_size != 128:
        raise ValueError('本轮有限实验固定128像素分块')
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with rasterio.open(source) as dataset:
        if dataset.count != 3 or not dataset.crs or dataset.width * dataset.height > 1_000_000:
            raise ValueError('仅允许带CRS的三波段小范围源影像，最多100万像元')
        bands, masks = dataset.read(), dataset.read_masks()
        rgba, valid, stretch = rgb_and_mask(bands, masks)
        bounds, crs, transform = list(dataset.bounds), dataset.crs, dataset.transform
        lon, lat = (bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2
        if crs.to_epsg() != 4326:
            raise ValueError('本轮仅验证既有EPSG:4326副本，不自动重投影')
        geod = Geod(ellps='WGS84')
        pixel_m = [geod.inv(lon, lat, lon+dataset.res[0], lat)[2],
                   geod.inv(lon, lat, lon, lat+dataset.res[1])[2]]
        source_info = {'relative_path': str(source.relative_to(ROOT)), 'sha256': source_digest,
                       'width': dataset.width, 'height': dataset.height, 'crs': str(crs), 'bounds': bounds,
                       'resolution_degrees': dataset.res, 'center_pixel_ground_m': pixel_m,
                       'nodata': dataset.nodata, 'overviews': dataset.overviews(1),
                       'valid_pixels': int(valid.sum()), 'invalid_pixels': int((~valid).sum()),
                       'valid_black_pixels': int((valid & np.all(rgba[:3] == 0, axis=0)).sum())}
    output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    levels = []
    for factor in (1, 2, 4):
        small = reduce_rgba(rgba, factor)
        write_png(output / f'rgba-{factor}.png', small)
        tiles = []
        for y in range(0, small.shape[1], tile_size):
            for x in range(0, small.shape[2], tile_size):
                tile = small[:, y:y+tile_size, x:x+tile_size]
                name = f'tiles/{factor}/{x//tile_size}-{y//tile_size}.png'
                write_png(output / name, tile)
                tiles.append({'url': name, 'x': x, 'y': y, 'width': tile.shape[2],
                              'height': tile.shape[1], 'bytes': (output/name).stat().st_size})
        levels.append({'factor': factor, 'width': small.shape[2], 'height': small.shape[1],
                       'image': f'rgba-{factor}.png', 'image_bytes': (output/f'rgba-{factor}.png').stat().st_size,
                       'tile_count': len(tiles), 'tile_bytes': sum(t['bytes'] for t in tiles), 'tiles': tiles})
    # A separate derived GeoTIFF permits read timing without touching the source TIFF.
    derived = output / 'rgba-overviews.tif'
    with rasterio.open(derived, 'w', driver='GTiff', width=rgba.shape[2], height=rgba.shape[1], count=4,
                       dtype='uint8', crs=crs, transform=transform, tiled=True, blockxsize=128,
                       blockysize=128, compress='deflate') as dest:
        dest.write(rgba)
        dest.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
        dest.build_overviews([2, 4], Resampling.average)
        dest.update_tags(ns='rio_overview', resampling='average')
    construction_ms = round((perf_counter()-started)*1000, 3)
    timings = []
    with rasterio.open(derived) as ds:
        actual_overviews = ds.overviews(1)
        for factor in (1, 2, 4):
            samples = []
            for _ in range(30):
                start = perf_counter()
                ds.read(out_shape=(4, (ds.height+factor-1)//factor, (ds.width+factor-1)//factor), resampling=Resampling.average)
                samples.append((perf_counter()-start)*1000)
            timings.append({'factor': factor, 'reads': 30, 'median_ms': round(statistics.median(samples), 4),
                            'max_ms': round(max(samples), 4)})
    groups = {'whole_native': ['rgba-1.png']}
    for level in levels:
        groups[f'all_local_tiles_factor_{level["factor"]}'] = [tile['url'] for tile in level['tiles']]
    metadata_path = source.parent/'autumn-rgb.json'
    metadata = json.loads(metadata_path.read_text(encoding='utf-8')) if metadata_path.exists() else {}
    manifest = {'experiment': 'E1/E2 local image-pixel pyramid; not global XYZ',
                'created_at': datetime.now(timezone(timedelta(hours=8))).isoformat(),
                'source': source_info, 'source_metadata': {k: metadata.get(k) for k in ['source', 'acquired_on', 'downloaded_on', 'cloud_cover_pct', 'cloud_cover_note']},
                'license_note': '沿用 data/SOURCES.md 的 Copernicus Sentinel 数据许可和署名；派生数据仅本地保存。',
                'stretch_percentiles': stretch, 'default_opacity': .75,
                'mask_rule': 'all original band masks valid AND all band values finite; never use display RGB black as nodata',
                'downsample': 'box average with premultiplied alpha; partial edge blocks averaged over actual pixels',
                'levels': levels, 'derived_tiff_overviews': actual_overviews,
                'derived_tiff_bytes': derived.stat().st_size, 'construction_ms': construction_ms,
                'cached_file_read_timings': timings, 'loopback_http': http_benchmark(output, groups),
                'limitations': ['No browser timings measured by this script', 'Loopback sequential requests, not internet performance',
                               'Conditional requests still perform HTTP requests; 304 means zero image body, not zero requests',
                               'Checkerboard is a technical transparency background, not an online basemap',
                               'No provider connected; no 1km matching, coverage scoring or global XYZ implemented',
                               'No spatial detail above original approximately 10m pixels']}
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_digest:
        raise RuntimeError('源文件在实验期间发生变化')
    (output/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copyfile(Path(__file__).with_suffix('.html'), output/'index.html')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT/'data/remote_sensing/wugongshan/autumn-bands.tif')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--serve', type=Path, help='Serve an existing experiment; does not regenerate it')
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    if args.serve:
        directory = args.serve.resolve()
        directory.relative_to(EXPERIMENTS.resolve())
        if not (directory/'manifest.json').is_file():
            parser.error('仅允许服务已生成的实验目录')
        server = ThreadingHTTPServer(('127.0.0.1', args.port), partial(ExperimentHandler, directory=str(directory)))
        print(f'本地影像实验：http://127.0.0.1:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S-%f')
    output = args.output or EXPERIMENTS/stamp
    manifest = build(args.source, output)
    print(json.dumps({'output': str(output), 'source': manifest['source'], 'loopback_http': manifest['loopback_http']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
