import hashlib
import json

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
    terrain_input = result['input_snapshot']
    assert terrain_input['dem_sha256'] == source_hash
    assert client.post('/api/landscape/artifacts', json={'kind': 'terrain', 'dataset_id': 'd', 'confirmed': True}).status_code == 422
    saved = client.post('/api/landscape/artifacts', json={'kind': 'terrain', 'dataset_id': 'd', 'confirmed': True,
                        'input_snapshot': terrain_input})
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
    assert json.loads(manifest.read_bytes())['provenance']['input_snapshot'] == terrain_input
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
    view_input = view.json()['input_snapshot']
    request = {**view_input['parameters'], 'kind': 'viewshed', 'confirmed': True, 'input_snapshot': view_input}
    changed_parameters = client.post('/api/landscape/artifacts', json={**request, 'radius_m': 26})
    assert changed_parameters.status_code == 409
    assert changed_parameters.json()['detail']['code'] == 'LANDSCAPE_INPUT_CHANGED'
    wrong_algorithm = {**view_input, 'algorithm': 'different'}
    assert client.post('/api/landscape/artifacts', json={**request, 'input_snapshot': wrong_algorithm}).status_code == 409
    saved_view = client.post('/api/landscape/artifacts', json=request)
    assert saved_view.status_code == 201
    view_result_url = f"/api/landscape/artifacts/{saved_view.json()['artifact_id']}"
    assert reopened.get(view_result_url).content == view_tif.content
    view_manifest = root / 'data/exports/landscape' / saved_view.json()['artifact_id'] / 'result.tif.manifest.json'
    provenance = json.loads(view_manifest.read_bytes())['provenance']
    assert provenance['algorithm'] == 'discrete-centre-line-v1'
    assert provenance['input_snapshot'] == view_input
    assert provenance['parameters'] == view.json()['parameters']
    selection = reopened.get(view_result_url, headers={'Accept': 'application/vnd.hikinggis.scene+json'})
    assert selection.status_code == 200
    assert selection.json()['kind'] == 'viewshed'
    assert selection.json()['result']['cells'] == view.json()['cells']
    assert selection.json()['result']['observer_cell'] == [3, 3]
    assert selection.json()['result']['source_sha256'] == source_hash
    assert selection.json()['result']['persisted'] is True
    start = {'longitude': 114.00015, 'latitude': 27.99985, 'height_offset_m': 1.7}
    end = {'longitude': 114.00055, 'latitude': 27.99985, 'height_offset_m': 0}
    los = {'dataset_id': 'd', 'from': start, 'to': end, 'spacing_m': None}
    los_url = '/api/landscape/line-of-sight'
    sight = client.post(los_url, json=los)
    assert sight.status_code == 200 and sight.json()['visible'] is True
    assert sight.json()['source_sha256'] == source_hash and sight.json()['horizontal_crs'] == 'EPSG:4326'
    assert sight.json()['vertical_datum'] == 'WGS84 ellipsoidal height, metres'
    for change in ({'longitude': 'x'}, {'latitude': 91}, {'height_offset_m': -1}, {'height_offset_m': 101}, {'height_offset_m': True}):
        invalid = client.post(los_url, json={**los, 'to': {**end, **change}})
        assert invalid.status_code == 422 and invalid.json()['detail']['code'] == 'INVALID_LOS_REQUEST'
    missing = client.post(los_url, json={**los, 'to': {**end, 'latitude': 27.99965, 'longitude': 114.00045}})
    assert missing.status_code == 409 and missing.json()['detail']['code'] == 'LOS_ENDPOINT_NO_DATA'
    outside = client.post(los_url, json={**los, 'to': {**end, 'latitude': 28.002}})
    assert outside.status_code == 409
    far = client.post(los_url, json={**los, 'to': {**end, 'latitude': 29}})
    assert far.status_code == 422 and far.json()['detail']['code'] == 'LOS_DISTANCE_LIMIT'
    from app.landscape import api as landscape_api
    verify = landscape_api._verify_unchanged
    with monkeypatch.context() as patch:
        def source_changed(item, filepath):
            patch.setattr(landscape_api.hashlib, 'file_digest', lambda *_: hashlib.sha256(b'synthetic changed digest'))
            verify(item, filepath)
        patch.setattr(landscape_api, '_verify_unchanged', source_changed)
        changed = client.post(los_url, json=los)
        assert changed.status_code == 409 and '计算期间' in changed.json()['detail']['message']
    from app import landcover_area
    from app.main import track_sources, tracks
    cover = root / 'cover.tif'
    with rasterio.open(cover, 'w', driver='GTiff', width=7, height=7, count=1, dtype='uint8',
                       crs='EPSG:4326', transform=from_origin(114, 28, .0001, .0001), nodata=0) as raster:
        raster.write(np.full((7, 7), 10, dtype='uint8'), 1)
    monkeypatch.setattr(landcover_area, 'WORLD_COVER', cover)
    monkeypatch.setattr(landcover_area, 'worldcover_metadata', lambda: {
        'dataset_id': 'synthetic-cover', 'sha256': hashlib.sha256(cover.read_bytes()).hexdigest()})
    route_bytes = b'complete synthetic route contents'
    monkeypatch.setitem(track_sources, 'fixture-corridor', route_bytes)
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
    corridor_input = corridor.json()['input_snapshot']
    corridor_request = {**corridor_input['parameters'], 'kind': 'corridor', 'confirmed': True,
                        'input_snapshot': corridor_input}
    with monkeypatch.context() as patch:
        patch.setitem(track_sources, 'fixture-corridor', b'changed synthetic route')
        assert client.post('/api/landscape/artifacts', json=corridor_request).status_code == 409
    with monkeypatch.context() as patch:
        patch.setitem(tracks, 'fixture-corridor', {'segments': [[{'lon': 114.00015, 'lat': 27.99965},
                                                               {'lon': 114.0005, 'lat': 27.99965}]]})
        assert client.post('/api/landscape/artifacts', json=corridor_request).status_code == 409
    saved_corridor = client.post('/api/landscape/artifacts', json=corridor_request)
    assert saved_corridor.status_code == 201
    corridor_manifest = root / 'data/exports/landscape' / saved_corridor.json()['artifact_id'] / 'result.json.manifest.json'
    proven = json.loads(corridor_manifest.read_bytes())['provenance']
    assert proven['route_sha256'] == hashlib.sha256(route_bytes).hexdigest()
    assert proven['landcover_sha256'] == hashlib.sha256(cover.read_bytes()).hexdigest()
    assert proven['input_snapshot'] == corridor_input
    with rasterio.open(cover, 'r+') as source:
        source.write(np.full((7, 7), 40, dtype='uint8'), 1)
    assert client.post('/api/landscape/artifacts', json=corridor_request).status_code == 409
    media = {'Accept': 'application/vnd.hikinggis.scene+json'}
    with monkeypatch.context() as patch:
        def unexpected_calculation(*_args, **_kwargs):
            raise AssertionError('已保存成果回读不可重新计算')
        patch.setattr(landscape_api, 'viewshed', unexpected_calculation)
        patch.setattr(landscape_api, 'analyze_corridor', unexpected_calculation)
        assert reopened.get(view_result_url, headers=media).status_code == 200
        corridor_id = saved_corridor.json()['artifact_id']
        saved_result = reopened.get(f'/api/landscape/artifacts/{corridor_id}', headers=media)
        assert saved_result.status_code == 200 and saved_result.json()['kind'] == 'corridor'
        assert saved_result.json()['result']['track_id'] == hashlib.sha256(route_bytes).hexdigest()[:16]
        assert shape(saved_result.json()['result']['corridor_geometry']).equals(expected)
    assert client.post('/api/landscape/corridor', json={'dataset_id': 'd', 'track_id': 'fixture-corridor', 'buffer_m': 1001}).status_code == 422
    assert client.get('/api/landscape/terrain/unknown').status_code == 409
    with rasterio.open(path, 'r+') as changed:
        changed.write(np.full((7, 7), 23, dtype='float32'), 1)
    conn = connect_catalog(catalog)
    try:
        with conn:
            conn.execute('UPDATE dem_datasets SET sha256=? WHERE dataset_id=?',
                         (hashlib.sha256(path.read_bytes()).hexdigest(), 'd'))
    finally:
        conn.close()
    assert client.get('/api/landscape/terrain/d').status_code == 200
    changed_dem = client.post('/api/landscape/artifacts', json=request)
    assert changed_dem.status_code == 409
    assert changed_dem.json()['detail']['code'] == 'LANDSCAPE_INPUT_CHANGED'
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
