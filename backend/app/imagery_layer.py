"""Verified read-only access to the existing local Sentinel-2 RGBA image.

This deliberately exposes a single local image, not an XYZ service. No data is
downloaded or generated, and no route or personal coordinates are requested.
"""
from __future__ import annotations

import hashlib
import json
import warnings
from datetime import date
from pathlib import Path

import numpy as np
import rasterio
from fastapi import APIRouter, HTTPException, Response
from rasterio.enums import ColorInterp
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path('data/remote_sensing/wugongshan/autumn-bands.tif')
METADATA = Path('data/remote_sensing/wugongshan/autumn-rgb.json')
EXPERIMENT = Path('data/remote_sensing/experiments/20261117-192937-664725')
router = APIRouter(prefix='/api/imagery/local', tags=['local-imagery'])


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect_local_imagery(root: Path) -> tuple[dict, bytes]:
    """Verify provenance, raster footprint and exact RGBA before serving it."""
    try:
        source = (root / SOURCE).read_bytes()
        manifest = json.loads((root / EXPERIMENT / 'manifest.json').read_text(encoding='utf-8'))
        meta = json.loads((root / METADATA).read_text(encoding='utf-8'))
        png = (root / EXPERIMENT / 'rgba-1.png').read_bytes()
        if len(source) > 32_000_000 or len(png) > 16_000_000:
            raise ValueError('本地影像超过大小限制')
        if (_hash(source) != manifest['source']['sha256']
                or meta['source'] != 'Copernicus Sentinel-2 L2A / Element 84 Earth Search COG'
                or meta['scene_id'] != 'S2B_T50RKR_20261010T030327_L2A'
                or meta['crs'] != 'EPSG:4326' or meta['original_crs'] != 'EPSG:32650'
                or meta['resolution_m'] != 10 or manifest['source_metadata']['source'] != meta['source']):
            raise ValueError('影像来源或源文件哈希不匹配')
        acquired = date.fromisoformat(meta['acquired_on']).isoformat()
        downloaded = date.fromisoformat(meta['downloaded_on']).isoformat()
        if acquired != manifest['source_metadata']['acquired_on'] or downloaded != manifest['source_metadata']['downloaded_on']:
            raise ValueError('影像日期与清单不一致')
        with MemoryFile(source) as memory, memory.open() as ds:
            if (ds.crs is None or ds.crs.to_epsg() != 4326 or ds.count != 3
                    or ds.width * ds.height > 1_000_000 or ds.transform.b != 0 or ds.transform.d != 0
                    or ds.transform.a <= 0 or ds.transform.e >= 0):
                raise ValueError('影像地理参考或波段不符合显示要求')
            bands = ds.read()
            valid = (ds.read_masks() > 0).all(axis=0) & np.isfinite(bands).all(axis=0)
            if not valid.any():
                raise ValueError('影像没有有效像元')
            bounds = list(ds.bounds)
            recorded = meta['bounds']
            stated = [recorded['west'], recorded['south'], recorded['east'], recorded['north']]
            if (not np.allclose(bounds, stated, rtol=0, atol=1e-9)
                    or not np.allclose(bounds, manifest['source']['bounds'], rtol=0, atol=1e-9)
                    or ds.width != manifest['source']['width'] or ds.height != manifest['source']['height']):
                raise ValueError('影像范围与实际栅格不一致')
            low, high = np.percentile(bands[:, valid], (2, 98))
            if not np.allclose([low, high], manifest['stretch_percentiles'], rtol=0, atol=1e-6):
                raise ValueError('影像处理参数与源文件不一致')
            scaled = np.clip((bands.astype(np.float32) - low) / max(high - low, 1), 0, 1)
            rgb = np.clip(scaled ** .9 * 255, 0, 255).astype(np.uint8)
            resolution_degrees = list(ds.res)
            width, height = ds.width, ds.height
            nodata = ds.nodata
        with warnings.catch_warnings(), MemoryFile(png) as memory:
            warnings.simplefilter('ignore', NotGeoreferencedWarning)
            with memory.open() as ds:
                if (ds.driver != 'PNG' or ds.count != 4 or ds.width != width or ds.height != height
                        or ds.dtypes != ('uint8',) * 4
                        or ds.colorinterp != (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)):
                    raise ValueError('RGBA 影像格式不匹配')
                rgba = ds.read()
        if (not np.array_equal(rgba[:3], rgb)
                or not np.array_equal(rgba[3], valid.astype('uint8') * 255)):
            raise ValueError('RGBA 影像与源波段或有效掩膜不一致')
        info = {
            'available': True, 'source': meta['source'], 'scene_id': meta['scene_id'],
            'acquired_on': acquired, 'downloaded_on': downloaded,
            'resolution_m': meta['resolution_m'], 'resolution_degrees': resolution_degrees,
            'crs': 'EPSG:4326', 'original_crs': meta['original_crs'],
            'bounds': dict(zip(('west', 'south', 'east', 'north'), bounds)),
            'license': 'Copernicus Sentinel Data Legal Notice：免费、充分、开放使用及改作',
            'license_url': 'https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice',
            'attribution': 'Contains modified Copernicus Sentinel data (2026)',
            'sha256': _hash(png), 'source_sha256': _hash(source),
            'image_url': '/api/imagery/local/image', 'default_opacity': .75,
            'width': width, 'height': height, 'nodata': nodata,
            'valid_pixels': int(valid.sum()), 'invalid_pixels': int((~valid).sum()),
            'mask_rule': '所有源波段掩膜有效且数值有限；显示黑色不视为无效',
        }
        return info, png
    except (OSError, KeyError, TypeError, json.JSONDecodeError, rasterio.errors.RasterioError) as exc:
        raise ValueError('本地影像缺失、损坏或元数据不完整') from exc


@router.get('/status')
def local_imagery_status():
    try:
        return inspect_local_imagery(ROOT)[0]
    except ValueError as exc:
        return {'available': False, 'message': str(exc)}


@router.get('/image')
def local_imagery_image():
    try:
        info, png = inspect_local_imagery(ROOT)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(png, media_type='image/png', headers={'ETag': f'"{info["sha256"]}"',
                                                         'Cache-Control': 'private, no-cache'})
