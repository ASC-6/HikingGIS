import hashlib
import json

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.transform import from_origin
from shapely.geometry import box

from app.catalog import api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog
from app.main import app
from app.terrain.generation import schedule_grid


def setup_fixture(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    source = tmp_path / 'data/dem/test.tif'
    source.parent.mkdir(parents=True)
    values = np.arange(25, dtype='float32').reshape(5, 5)
    values[2, 2] = -9999
    with rasterio.open(source, 'w', driver='GTiff', width=5, height=5, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(110, 30, .001, .001), nodata=-9999) as out:
        out.write(values, 1)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    conn = connect_catalog(api.CATALOG_PATH)
    add_source(conn, source_id='s', name='合成测试', license='test')
    register_dem(conn, dataset_id='d', source_id='s', sha256=digest, relative_path='data/dem/test.tif',
                 horizontal_crs='EPSG:4326', vertical_datum='WGS84 ellipsoidal height, metres',
                 resolution_m=30, nodata=-9999, footprint=box(110, 29.995, 110.005, 30))
    conn.close()
    return client, source, digest


def test_generate_and_reuse_with_mask(monkeypatch, tmp_path):
    client, source, digest = setup_fixture(monkeypatch, tmp_path)
    url = '/api/terrain/grid-jobs'
    assert client.post(url, json={'dataset_id': 'd'}).status_code == 422
    response = client.post(url, json={'dataset_id': 'd', 'confirmed': True})
    assert response.status_code == 202
    result = response.json()
    assert result['reused'] is False
    job = client.get(f"/api/catalog/jobs/{result['job_id']}").json()['job']
    assert job['status'] == 'succeeded'
    product = client.get(f"/api/catalog/products/{result['product_id']}/verify").json()
    assert product['valid'] is True
    mesh = client.get(f"/api/catalog/products/{result['product_id']}/mesh").json()
    assert mesh['valid_pixels'] == 24 and len(mesh['triangles']) == 24
    assert any(v[2] == 0 for v in mesh['vertices'])
    again = client.post(url, json={'dataset_id': 'd', 'confirmed': True}).json()
    assert again['reused'] is True and again['product_id'] == result['product_id']
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute('SELECT count(*) FROM processing_jobs').fetchone()[0] == 1
    conn.close()


def test_existing_orphan_and_active_job_prevent_generation(monkeypatch, tmp_path):
    client, source, digest = setup_fixture(monkeypatch, tmp_path)
    folder = tmp_path / 'data/terrain'
    folder.mkdir(parents=True)
    (folder / 'old.json').write_text('{}', encoding='utf-8')
    (folder / 'old.json.manifest.json').write_text(json.dumps({'source_sha256': digest, 'stride_pixels': 1}), encoding='utf-8')
    url = '/api/terrain/grid-jobs'
    assert client.post(url, json={'dataset_id': 'd', 'confirmed': True}).status_code == 409
    (folder / 'old.json.manifest.json').unlink()
    conn = connect_catalog(api.CATALOG_PATH)
    first = schedule_grid(conn, tmp_path, 'd', confirmed=True)
    assert first['reused'] is False
    assert client.post(url, json={'dataset_id': 'd', 'confirmed': True}).status_code == 409
    conn.close()
    source.write_bytes(b'changed')
    assert client.post(url, json={'dataset_id': 'd', 'confirmed': True}).status_code == 409
