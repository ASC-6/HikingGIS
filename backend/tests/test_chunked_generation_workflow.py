import hashlib
import json

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box
from fastapi.testclient import TestClient

from app.catalog import api as catalog_api
from app.catalog.footprints import register_dem
from app.catalog.products import get_job, get_product, read_chunked_manifest, read_chunked_tile, verify_product
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog, create_catalog
from app.main import app
from app.terrain import chunked_surface, generation


def fixture_catalog(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    raster_path = tmp_path / 'data/dem/fixture.tif'
    raster_path.parent.mkdir(parents=True)
    values = np.arange(35, dtype='float32').reshape(5, 7)
    values[2, 3] = -9999
    with rasterio.open(raster_path, 'w', driver='GTiff', width=7, height=5, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(110, 30, .001, .001), nodata=-9999) as out:
        out.write(values, 1)
    digest = hashlib.sha256(raster_path.read_bytes()).hexdigest()
    conn = connect_catalog(path)
    add_source(conn, source_id='s', name='isolated', license='test')
    register_dem(conn, dataset_id='d', source_id='s', sha256=digest, relative_path='data/dem/fixture.tif',
                 horizontal_crs='EPSG:4326', vertical_datum='WGS84 ellipsoidal height, metres',
                 resolution_m=30, nodata=-9999, footprint=box(110, 29.995, 110.007, 30))
    return path, conn, raster_path


def test_chunk_job_registers_verified_product_and_reuses(monkeypatch, tmp_path):
    catalog, conn, source = fixture_catalog(tmp_path)
    monkeypatch.setattr(generation, '_MAX_PIXELS', 4)
    original = source.read_bytes()
    scheduled = generation.schedule_grid(conn, tmp_path, 'd', confirmed=True)
    assert scheduled['format'] == 'hikinggis-dem-grid-chunk-v1'
    generation.execute_grid(catalog, tmp_path, scheduled['job_id'])
    job = get_job(conn, scheduled['job_id'])
    assert job['status'] == 'succeeded' and job['progress'] == 100
    product = get_product(conn, scheduled['product_id'])
    assert product['status'] == 'ready'
    checked = verify_product(conn, tmp_path, scheduled['product_id'])
    assert checked['total_chunks'] == 1 and checked['ready_chunks'] == 1
    public = read_chunked_manifest(conn, tmp_path, product['product_id'])
    tile = read_chunked_tile(conn, tmp_path, product['product_id'], public['manifest']['chunks'][0]['key'])
    assert tile['chunk']['format'] == 'hikinggis-dem-grid-chunk-v1'
    with pytest.raises(ValueError):
        read_chunked_tile(conn, tmp_path, product['product_id'], '../escape')
    with pytest.raises(KeyError):
        read_chunked_tile(conn, tmp_path, product['product_id'], '0' * 64)
    assert generation.schedule_grid(conn, tmp_path, 'd', confirmed=True)['reused'] is True
    manifest_relative = conn.execute('SELECT relative_path FROM terrain_products WHERE product_id=?', (product['product_id'],)).fetchone()[0]
    manifest = json.loads((tmp_path / manifest_relative).read_text(encoding='utf-8'))
    chunk = tmp_path / manifest['chunks'][0]['relative_path']
    chunk.write_bytes(chunk.read_bytes() + b' ')
    with pytest.raises(ValueError, match='不一致'):
        verify_product(conn, tmp_path, product['product_id'])
    with pytest.raises(ValueError):
        read_chunked_tile(conn, tmp_path, product['product_id'], tile['chunk_key'])
    with pytest.raises(ValueError):
        generation.schedule_grid(conn, tmp_path, 'd', confirmed=True)
    assert source.read_bytes() == original
    conn.close()


def test_partial_job_explicit_retry_preserves_history_and_files(monkeypatch, tmp_path):
    catalog, conn, source = fixture_catalog(tmp_path)
    monkeypatch.setattr(generation, '_MAX_PIXELS', 4)
    scheduled = generation.schedule_grid(conn, tmp_path, 'd', confirmed=True)
    with pytest.raises(ValueError, match='仅可重试'):
        generation.retry_chunked_grid(conn, tmp_path, scheduled['job_id'], confirmed=True)
    real = chunked_surface._window_grid
    def fail(*args):
        raise ValueError('isolated failure')
    monkeypatch.setattr(chunked_surface, '_window_grid', fail)
    generation.execute_grid(catalog, tmp_path, scheduled['job_id'])
    assert get_job(conn, scheduled['job_id'])['status'] == 'failed'
    old = get_product(conn, scheduled['product_id'])
    assert old['status'] == 'incomplete'
    with pytest.raises(ValueError, match='状态'):
        verify_product(conn, tmp_path, old['product_id'])
    with pytest.raises(ValueError, match='明确确认'):
        generation.retry_chunked_grid(conn, tmp_path, scheduled['job_id'], confirmed=False)
    retry = generation.retry_chunked_grid(conn, tmp_path, scheduled['job_id'], confirmed=True)
    assert retry['job_id'] != scheduled['job_id'] and retry['product_id'] != scheduled['product_id']
    monkeypatch.setattr(chunked_surface, '_window_grid', real)
    generation.execute_grid(catalog, tmp_path, retry['job_id'])
    assert get_job(conn, retry['job_id'])['status'] == 'succeeded'
    assert get_job(conn, scheduled['job_id'])['status'] == 'failed'
    assert get_product(conn, old['product_id'])['status'] == 'incomplete'
    assert verify_product(conn, tmp_path, retry['product_id'])['total_chunks'] == 1
    assert source.is_file()
    conn.close()


def test_real_budget_routes_large_fixture_to_chunk_job(tmp_path):
    catalog = tmp_path / 'catalog.gpkg'
    create_catalog(catalog)
    raster_path = tmp_path / 'data/dem/large.tif'
    raster_path.parent.mkdir(parents=True)
    with rasterio.open(raster_path, 'w', driver='GTiff', width=708, height=708, count=1, dtype='int16',
                       crs='EPSG:4326', transform=from_origin(110, 30, .0001, .0001), nodata=-9999) as out:
        out.write(np.zeros((708, 708), dtype='int16'), 1)
    digest = hashlib.sha256(raster_path.read_bytes()).hexdigest()
    conn = connect_catalog(catalog)
    add_source(conn, source_id='large-source', name='isolated', license='test')
    register_dem(conn, dataset_id='large', source_id='large-source', sha256=digest,
                 relative_path='data/dem/large.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=30,
                 nodata=-9999, footprint=box(110, 29.9292, 110.0708, 30))
    scheduled = generation.schedule_grid(conn, tmp_path, 'large', confirmed=True)
    assert scheduled['format'] == 'hikinggis-dem-grid-chunk-v1'
    generation.execute_grid(catalog, tmp_path, scheduled['job_id'])
    assert get_job(conn, scheduled['job_id'])['status'] == 'succeeded'
    assert verify_product(conn, tmp_path, scheduled['product_id'])['total_chunks'] == 9
    assert hashlib.sha256(raster_path.read_bytes()).hexdigest() == digest
    conn.close()


def test_manifest_rejects_missing_window_even_with_matching_hash(monkeypatch, tmp_path):
    catalog, conn, _ = fixture_catalog(tmp_path)
    monkeypatch.setattr(generation, '_MAX_PIXELS', 4)
    scheduled = generation.schedule_grid(conn, tmp_path, 'd', confirmed=True)
    generation.execute_grid(catalog, tmp_path, scheduled['job_id'])
    row = conn.execute('SELECT relative_path,sha256 FROM terrain_products WHERE product_id=?', (scheduled['product_id'],)).fetchone()
    data = json.loads((tmp_path / row[0]).read_text(encoding='utf-8'))
    data['chunks'][0]['cell_window'][0] += 1
    payload = json.dumps(data).encode('utf-8')
    path = tmp_path / 'data/terrain/products/forged/manifest.json'
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    source_hash = conn.execute("SELECT sha256 FROM dem_datasets WHERE dataset_id='d'").fetchone()[0]
    with pytest.raises(ValueError, match='窗口'):
        chunked_surface.inspect_chunked_surface(tmp_path, path.relative_to(tmp_path).as_posix(),
                                               hashlib.sha256(payload).hexdigest(), source_hash)
    conn.close()


def test_chunked_http_surface_and_drape(monkeypatch, tmp_path):
    catalog, conn, _ = fixture_catalog(tmp_path)
    conn.close()
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', catalog)
    monkeypatch.setattr(generation, '_MAX_PIXELS', 4)
    client = TestClient(app)
    scheduled = client.post('/api/terrain/grid-jobs', json={'dataset_id': 'd', 'confirmed': True})
    assert scheduled.status_code == 202
    product = scheduled.json()['product_id']
    surface = client.get('/api/terrain/surface/d')
    assert surface.status_code == 200
    data = surface.json()
    assert data['grid'] is None and data['product_id'] == product
    assert data['manifest']['status'] == 'complete'
    key = data['manifest']['chunks'][0]['key']
    tile = client.get(f'/api/terrain/chunks/{product}/{key}')
    assert tile.status_code == 200 and tile.json()['chunk']['triangles']
    gpx = b'<gpx><trk><trkseg><trkpt lat="29.999" lon="110.001"/><trkpt lat="29.9988" lon="110.002"/></trkseg></trk></gpx>'
    track = client.post('/api/tracks/import', files={'file': ('chunk-test.gpx', gpx)}).json()['track_id']
    route = client.post('/api/terrain/drape', json={'track_id': track, 'dataset_id': 'd'})
    assert route.status_code == 200
    assert route.json()['segments'] and route.json()['cache_hit'] is None
