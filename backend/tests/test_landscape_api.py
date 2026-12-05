import hashlib

import numpy as np
import pytest
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.transform import from_origin
from rasterio.io import MemoryFile
from shapely.geometry import box, shape

from app.catalog import api as catalog_api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog, create_catalog
from app.landscape.api import router


def test_landscape_api_checks_source_and_returns_honest_nodata(monkeypatch, tmp_path):
    root = tmp_path
    catalog = root / 'catalog.gpkg'
    create_catalog(catalog)
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', catalog)
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', root)
    path = root / 'data/dem/fixture.tif'
    path.parent.mkdir(parents=True)
    values = np.zeros((7, 7), dtype='float32')
    values[3, 4] = -9999
    with rasterio.open(path, 'w', driver='GTiff', width=7, height=7, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(114, 28, .0001, .0001), nodata=-9999) as raster:
        raster.write(values, 1)
    source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    conn = connect_catalog(catalog)
    add_source(conn, source_id='s', name='synthetic', license='test')
    register_dem(conn, dataset_id='d', source_id='s', sha256=source_hash, relative_path='data/dem/fixture.tif',
                 horizontal_crs='EPSG:4326', vertical_datum='WGS84 ellipsoidal height, metres',
                 resolution_m=10, nodata=-9999, footprint=box(114, 27.9993, 114.0007, 28))
    conn.close()
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    terrain = client.get('/api/landscape/terrain/d')
    assert terrain.status_code == 200
    result = terrain.json()
    assert result['source_sha256'] == source_hash and result['persisted'] is False
    assert result['fields']['slope_deg'][3][3] is None
    assert result['fields']['slope_deg'][1][1] == 0
    geo = client.get('/api/landscape/terrain/d/geotiff')
    assert geo.status_code == 200 and geo.headers['x-content-sha256'] == hashlib.sha256(geo.content).hexdigest()
    with MemoryFile(geo.content) as memory, memory.open() as output:
        assert output.count == 4 and output.crs.to_epsg() == 4326
        assert output.descriptions == ('slope_deg', 'aspect_deg', 'hillshade', 'relief_m')
        assert output.read(1, masked=True)[3, 3].mask
    assert client.post('/api/landscape/artifacts', json={'kind': 'terrain', 'dataset_id': 'd'}).status_code == 422
    saved = client.post('/api/landscape/artifacts', json={'kind': 'terrain', 'dataset_id': 'd', 'confirmed': True})
    assert saved.status_code == 201
    artifact_id = saved.json()['artifact_id']
    # A new application instance reads the on-disk record, not process memory.
    restarted = FastAPI()
    restarted.include_router(router)
    reopened = TestClient(restarted)
    assert reopened.get('/api/landscape/artifacts').json()['artifacts'][0]['status'] == 'ready'
    result_url = f'/api/landscape/artifacts/{artifact_id}'
    assert reopened.get(result_url).content == geo.content
    manifest = root / 'data' / 'exports' / 'landscape' / artifact_id / 'result.tif.manifest.json'
    manifest.write_bytes(manifest.read_bytes() + b' ')
    assert reopened.get(result_url).status_code == 409
    assert reopened.get('/api/landscape/artifacts').json()['artifacts'][0]['status'] == 'hash_mismatch'
    view = client.post('/api/landscape/viewshed', json={'dataset_id': 'd', 'longitude': 114.00035,
                       'latitude': 27.99965, 'radius_m': 25})
    assert view.status_code == 200
    assert view.json()['observer_cell'] == [3, 3]
    assert view.json()['transform'] == [.0001, 0, 114, 0, -.0001, 28]
    assert view.json()['cells'][3][4] == -2
    assert view.json()['area_m2']['unknown_m2'] > 0
    view_tif = client.post('/api/landscape/viewshed/geotiff', json={'dataset_id': 'd', 'longitude': 114.00035,
                           'latitude': 27.99965, 'radius_m': 25})
    assert view_tif.status_code == 200
    with MemoryFile(view_tif.content) as memory, memory.open() as output:
        assert output.read(1)[3, 4] == -2 and output.read(1)[3, 3] == 1
    from app import landcover_area
    from app.main import tracks
    cover = root / 'cover.tif'
    with rasterio.open(cover, 'w', driver='GTiff', width=7, height=7, count=1, dtype='uint8',
                       crs='EPSG:4326', transform=from_origin(114, 28, .0001, .0001), nodata=0) as raster:
        raster.write(np.full((7, 7), 10, dtype='uint8'), 1)
    monkeypatch.setattr(landcover_area, 'WORLD_COVER', cover)
    monkeypatch.setattr(landcover_area, 'worldcover_metadata', lambda: {'sha256': 'a' * 64})
    monkeypatch.setitem(tracks, 'fixture-corridor', {'segments': [[{'lon': 114.0002, 'lat': 27.99965},
                                                                  {'lon': 114.0005, 'lat': 27.99965}]]})
    corridor = client.post('/api/landscape/corridor', json={'dataset_id': 'd', 'track_id': 'fixture-corridor', 'buffer_m': 50})
    assert corridor.status_code == 200
    from app.landcover_area import corridor_geometry
    expected, _ = corridor_geometry([[(114.0002, 27.99965), (114.0005, 27.99965)]], 50)
    assert corridor.json()['corridor_crs'] == 'EPSG:4326'
    assert shape(corridor.json()['corridor_geometry']).equals(expected)
    assert corridor.json()['slope_landcover']['joint_valid_area_m2'] > 0
    assert corridor.json()['landcover_statistics']['classes'][0]['code'] == 10
    assert client.post('/api/landscape/corridor', json={'dataset_id': 'd', 'track_id': 'fixture-corridor', 'buffer_m': 1001}).status_code == 422
    assert client.get('/api/landscape/terrain/unknown').status_code == 409
    path.write_bytes(path.read_bytes() + b'changed')
    assert client.get('/api/landscape/terrain/d').status_code == 409


def test_corridor_cross_samples_nearest_and_counts_missing(tmp_path):
    from app.landscape.corridor import slope_landcover_cross

    dem = tmp_path / 'dem.tif'
    cover = tmp_path / 'cover.tif'
    transform = from_origin(114, 28, .0001, .0001)
    with rasterio.open(dem, 'w', driver='GTiff', width=7, height=7, count=1, dtype='float32',
                       crs='EPSG:4326', transform=transform, nodata=-9999) as out:
        out.write(np.zeros((7, 7), dtype='float32'), 1)
    classes = np.full((7, 7), 10, dtype='uint8')
    classes[:, 4:] = 40
    classes[3, 3] = 0
    with rasterio.open(cover, 'w', driver='GTiff', width=7, height=7, count=1, dtype='uint8',
                       crs='EPSG:4326', transform=transform, nodata=0) as out:
        out.write(classes, 1)
    with rasterio.open(dem) as source:
        result = slope_landcover_cross(source, cover, [[(114.0002, 27.99965), (114.0005, 27.99965)]], 100)
    assert result['available'] is True
    assert {row['cover_code'] for row in result['classes']} == {10, 40}
    assert {row['slope_class'] for row in result['classes']} == {'0–5°'}
    assert result['cover_unknown_area_m2'] > 0
    assert result['slope_unknown_area_m2'] > 0
    assert sum(row['area_m2'] for row in result['classes']) == pytest.approx(result['joint_valid_area_m2'])
