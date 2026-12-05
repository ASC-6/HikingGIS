import hashlib
import json
import warnings

import numpy as np
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.enums import ColorInterp
from rasterio.errors import NotGeoreferencedWarning
from rasterio.transform import from_origin

from app import imagery_layer as module


def fixture(root):
    source = root / module.SOURCE
    source.parent.mkdir(parents=True)
    values = np.array([[[0, 1, 4], [2, 4, 6], [3, 8, 10]]] * 3, dtype='uint16')
    with rasterio.open(source, 'w', driver='GTiff', width=3, height=3, count=3, dtype='uint16',
                       crs='EPSG:4326', transform=from_origin(10, 20, .01, .01), nodata=0) as ds:
        ds.write(values)
    with rasterio.open(source) as ds:
        valid = (ds.read_masks() > 0).all(axis=0)
        bounds = list(ds.bounds)
    low, high = np.percentile(values[:, valid], (2, 98))
    rgb = np.clip(np.clip((values.astype(np.float32) - low) / max(high - low, 1), 0, 1) ** .9 * 255, 0, 255).astype('uint8')
    rgba = np.concatenate((rgb, (valid.astype('uint8') * 255)[None]), axis=0)
    product = root / module.EXPERIMENT
    product.mkdir(parents=True)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', NotGeoreferencedWarning)
        with rasterio.open(product / 'rgba-1.png', 'w', driver='PNG', width=3, height=3, count=4, dtype='uint8') as ds:
            ds.write(rgba)
            ds.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
    meta = {'source': 'Copernicus Sentinel-2 L2A / Element 84 Earth Search COG',
            'scene_id': 'S2B_T50RKR_20261010T030327_L2A', 'acquired_on': '2026-10-10',
            'downloaded_on': '2026-10-31', 'crs': 'EPSG:4326', 'original_crs': 'EPSG:32650',
            'resolution_m': 10, 'bounds': dict(zip(('west', 'south', 'east', 'north'), bounds))}
    (root / module.METADATA).write_text(json.dumps(meta), encoding='utf-8')
    manifest = {'source': {'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'bounds': bounds,
                           'width': 3, 'height': 3},
                'source_metadata': {k: meta[k] for k in ('source', 'acquired_on', 'downloaded_on')},
                'stretch_percentiles': [float(low), float(high)]}
    (product / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return source, product / 'rgba-1.png', meta


def test_imagery_is_read_only_georeferenced_and_masked(monkeypatch, tmp_path):
    source, image, _ = fixture(tmp_path)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    app = FastAPI()
    app.include_router(module.router)
    client = TestClient(app)
    source_before, image_before = source.read_bytes(), image.read_bytes()
    info = client.get('/api/imagery/local/status').json()
    assert info['available'] and info['bounds']['west'] == 10 and info['bounds']['north'] == 20
    assert info['valid_pixels'] == 8 and info['invalid_pixels'] == 1
    response = client.get('/api/imagery/local/image')
    assert response.status_code == 200 and response.content == image_before
    assert response.headers['etag'] == f'"{hashlib.sha256(image_before).hexdigest()}"'
    assert source.read_bytes() == source_before and image.read_bytes() == image_before


def test_rejects_changed_source_wrong_bounds_and_alpha(monkeypatch, tmp_path):
    source, image, meta = fixture(tmp_path)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    app = FastAPI()
    app.include_router(module.router)
    client = TestClient(app)
    meta['bounds']['west'] += 1
    (tmp_path / module.METADATA).write_text(json.dumps(meta), encoding='utf-8')
    assert not client.get('/api/imagery/local/status').json()['available']
    meta['bounds']['west'] -= 1
    (tmp_path / module.METADATA).write_text(json.dumps(meta), encoding='utf-8')
    image.write_bytes(b'corrupt')
    assert client.get('/api/imagery/local/image').status_code == 409
    source.write_bytes(b'changed')
    assert not client.get('/api/imagery/local/status').json()['available']
