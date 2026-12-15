"""Isolated DEM and split tracks. All files live in a pytest directory."""
import hashlib

import numpy as np
import pytest
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.transform import from_origin
from shapely.geometry import box, shape

from app import landcover_area
from app.catalog import api as catalog
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog, create_catalog
from app.landscape.api import router
from app.main import tracks, track_sources


@pytest.fixture
def generated(tmp_path, monkeypatch):
    db = tmp_path / 'test.gpkg'
    create_catalog(db)
    monkeypatch.setattr(catalog, 'CATALOG_PATH', db)
    monkeypatch.setattr(catalog, 'PROJECT_ROOT', tmp_path)
    dem = tmp_path / 'data/dem/generated.tif'
    dem.parent.mkdir(parents=True)
    cover = tmp_path / 'test-cover.tif'
    transform = from_origin(120, 32, .0001, .0001)
    for path, values, nodata in [
            (dem, np.arange(1024, dtype='float32').reshape(32, 32), -9999),
            (cover, np.full((32, 32), 30, dtype='uint8'), 0)]:
        with rasterio.open(path, 'w', driver='GTiff', width=32, height=32, count=1, dtype=values.dtype,
                           crs='EPSG:4326', transform=transform, nodata=nodata) as raster:
            raster.write(values, 1)
    conn = connect_catalog(db)
    try:
        add_source(conn, source_id='fixture', name='generated', license='local test')
        register_dem(conn, dataset_id='d', source_id='fixture', sha256=hashlib.sha256(dem.read_bytes()).hexdigest(),
                     relative_path='data/dem/generated.tif', horizontal_crs='EPSG:4326',
                     vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=10, nodata=-9999,
                     footprint=box(120, 31.9968, 120.0032, 32))
    finally:
        conn.close()
    monkeypatch.setattr(landcover_area, 'WORLD_COVER', cover)
    monkeypatch.setattr(landcover_area, 'worldcover_metadata', lambda: {
        'dataset_id': 'synthetic-cover', 'sha256': hashlib.sha256(cover.read_bytes()).hexdigest()})
    positions = [(6, 15), (14, 20), (25, 27)]
    segments = [[{'lon': 120 + i * .0001, 'lat': 31.9984} for i in part] for part in positions]
    monkeypatch.setitem(tracks, 'split', {'segments': segments})
    monkeypatch.setitem(track_sources, 'split', b'generated split route')
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client, dem, cover


VERIFY = '/api/landscape/validate-input'


def test_readonly_verification_of_shared_terrain(generated, tmp_path):
    client, dem, _ = generated
    endpoint = '/api/landscape/terrain/d'
    result = client.get(endpoint).json()
    original = result['input_snapshot']
    assert result['fields'] == client.get(endpoint).json()['fields']
    assert client.post(VERIFY, json=original).json() == {'matches': True}
    for changes in ({'kind': 'unsupported'}, {'algorithm': 'unrecognized'}, {'dem_sha256': 'a' * 64},
                    {'parameters': {**original['parameters'], 'relief_window_pixels': 5}},
                    {'dataset_id': None}):
        assert client.post(VERIFY, json={**original, **changes}).status_code == 409
    dem.write_bytes(dem.read_bytes() + b'changed')
    assert client.post(VERIFY, json=original).status_code == 409
    assert not (tmp_path / 'data/exports').exists()


def test_split_boundaries_area_and_changed_inputs(generated, monkeypatch):
    client, _, cover = generated
    request = {'dataset_id': 'd', 'track_id': 'split', 'buffer_m': 12}
    result = client.post('/api/landscape/corridor', json=request).json()
    parts = result['segment_boundaries']
    assert [p['segment_index'] for p in parts] == [0, 1, 2]
    a, b, c = (shape(p['geometry']) for p in parts)
    assert a.intersection(b).area > 0 and b.disjoint(c)
    union = shape(result['corridor_geometry'])
    assert union.equals(a.union(b).union(c))
    assert union.area < a.area + b.area + c.area
    assert result['landcover_statistics']['classes'][0]['code'] == 30
    original = result['input_snapshot']
    assert client.post(VERIFY, json=original).json() == {'matches': True}
    for name in ('route_sha256', 'route_geometry_sha256', 'landcover_sha256'):
        assert client.post(VERIFY, json={**original, name: 'b' * 64}).status_code == 409
    for width in (-1, 0, 1001):
        bad = {**original, 'parameters': {**request, 'buffer_m': width}}
        assert client.post(VERIFY, json=bad).status_code == 409
    with monkeypatch.context() as patch:
        patch.setitem(track_sources, 'split', b'changed')
        assert client.post(VERIFY, json=original).status_code == 409
    with monkeypatch.context() as patch:
        patch.setitem(tracks, 'split', {'segments': list(reversed(tracks['split']['segments']))})
        assert client.post(VERIFY, json=original).status_code == 409
    cover.write_bytes(cover.read_bytes() + b'changed')
    assert client.post(VERIFY, json=original).status_code == 409
