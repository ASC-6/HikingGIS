import hashlib
import sqlite3

from fastapi.testclient import TestClient

from app.catalog import api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog
from app.main import app
from shapely.geometry import box
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin


def test_catalog_status_and_explicit_non_overwriting_creation(monkeypatch, tmp_path):
    path = tmp_path / 'store' / 'catalog.gpkg'
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    client = TestClient(app)
    status = client.get('/api/catalog/status').json()
    assert status['available'] is False and status['reason'] == 'directory_missing'
    assert client.get('/api/ready').json() == {'status': 'ready', 'catalog': 'not_configured'}
    assert not path.exists()
    path.parent.mkdir()
    assert client.get('/api/catalog/status').json()['reason'] == 'file_missing'
    assert client.post('/api/catalog/create').status_code == 201
    status = client.get('/api/catalog/status').json()
    assert status['available'] and status['dem_count'] == 0
    assert client.get('/api/ready').json() == {'status': 'ready', 'catalog': 'ready'}
    assert 'path' not in status
    assert client.post('/api/catalog/create').json()['code'] == 'CATALOG_EXISTS'


def test_catalog_detects_invalid_database(monkeypatch, tmp_path):
    path = tmp_path / 'bad.gpkg'
    path.write_bytes(b'not a database')
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    response = TestClient(app).get('/api/catalog/status')
    assert response.status_code == 409
    assert response.json()['code'] == 'CATALOG_INVALID'


def test_live_process_reports_busy_catalog_then_recovers(monkeypatch, tmp_path):
    path = tmp_path / 'catalog.gpkg'
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    lock = sqlite3.connect(path)
    try:
        lock.execute('BEGIN EXCLUSIVE')
        assert client.get('/api/health').status_code == 200
        probe = client.get('/api/ready')
        assert probe.status_code == 503 and probe.json()['retryable'] is True
        assert probe.json()['code'] == 'CATALOG_BUSY' and probe.headers['Retry-After'] == '1'
        assert client.get('/api/catalog/status').json()['code'] == 'CATALOG_BUSY'
    finally:
        lock.close()
    assert client.get('/api/ready').json() == {'status': 'ready', 'catalog': 'ready'}


def test_catalog_readiness_distinguishes_schema_and_access_failures(monkeypatch, tmp_path):
    path = tmp_path / 'catalog.gpkg'
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    with sqlite3.connect(path) as conn:
        conn.execute('INSERT INTO catalog_migrations(version) VALUES(999)')
    response = client.get('/api/catalog/status')
    assert response.status_code == 409 and response.json()['code'] == 'CATALOG_SCHEMA_UNSUPPORTED'
    probe = client.get('/api/ready')
    assert probe.status_code == 503 and probe.json()['retryable'] is False

    def inaccessible(*args, **kwargs):
        raise PermissionError('private path')

    monkeypatch.setattr(api, 'connect_catalog', inaccessible)
    response = client.get('/api/catalog/status')
    assert response.status_code == 409 and response.json()['code'] == 'CATALOG_INACCESSIBLE'
    assert 'private path' not in response.text
    probe = client.get('/api/ready').json()
    assert probe['details']['operation'] == 'open_read_only'
    assert probe['details']['exception'] == 'PermissionError'


def test_readiness_checks_read_only_catalog_from_unrelated_cwd(monkeypatch, tmp_path):
    folder = tmp_path / '空间目录 #1'
    folder.mkdir()
    path = folder / 'catalog.gpkg'
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.chdir(tmp_path)
    path.chmod(0o444)
    try:
        assert client.get('/api/ready').json() == {'status': 'ready', 'catalog': 'ready'}
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
        conn = connect_catalog(path, read_only=True)
        try:
            with pytest.raises(sqlite3.OperationalError, match='readonly'):
                conn.execute('DELETE FROM catalog_migrations')
        finally:
            conn.close()
    finally:
        path.chmod(0o644)


def test_dataset_list_rename_and_safe_removal(monkeypatch, tmp_path):
    path = tmp_path / 'catalog.gpkg'
    monkeypatch.setattr(api, 'CATALOG_PATH', path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    conn = connect_catalog(path)
    add_source(conn, source_id='s', name='synthetic', license='test')
    register_dem(conn, dataset_id='d', source_id='s', sha256='a' * 64,
                 relative_path='dem/test.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='EGM2008', resolution_m=30, nodata=None,
                 footprint=box(1, 2, 3, 4))
    with conn:
        conn.execute("INSERT INTO terrain_products (product_id,dataset_id,status,format,vertical_datum) VALUES ('p','d','ready','mesh','ellipsoid')")
    conn.close()
    assert client.get('/api/catalog/datasets').json()['datasets'][0]['dataset_id'] == 'd'
    assert client.patch('/api/catalog/datasets/d', json={'label': '测试数据'}).json()['dataset']['display_name'] == '测试数据'
    assert client.get('/api/catalog/datasets/d').json()['dependencies']['terrain_products'] == 1
    assert client.post('/api/catalog/datasets/d/remove-registration', json={'confirmed': True}).status_code == 409
    conn = connect_catalog(path)
    with conn:
        conn.execute("DELETE FROM terrain_products WHERE product_id='p'")
    conn.close()
    assert client.post('/api/catalog/datasets/d/remove-registration', json={'confirmed': False}).status_code == 409
    assert client.post('/api/catalog/datasets/d/remove-registration', json={'confirmed': True}).json()['removed'] is True


def test_register_local_dem_from_actual_mask_and_reject_path_escape(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    assert client.post('/api/catalog/sources', json={'source_id': 's', 'name': 'fixture', 'license': 'test'}).status_code == 201
    assert client.post('/api/catalog/sources', json={'source_id': 'x', 'name': 'fixture', 'license': 'test', 'url': 'https://example.com/?key=secret'}).status_code == 422
    data_dir = tmp_path / 'data' / 'dem'
    data_dir.mkdir(parents=True)
    path = data_dir / 'example.tif'
    with rasterio.open(path, 'w', driver='GTiff', height=2, width=2, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(0, 2, 1, 1), nodata=-9999) as dst:
        dst.write(np.array([[1, 2], [-9999, 4]], dtype='float32'), 1)
    data = {'source_id': 's', 'relative_path': 'data/dem/example.tif', 'vertical_datum': 'test', 'resolution_m': 30}
    assert client.post('/api/catalog/datasets/register', json={**data, 'relative_path': 'data/dem/../../private.tif'}).status_code == 422
    result = client.post('/api/catalog/datasets/register', json=data)
    assert result.status_code == 201
    assert result.json()['valid_ratio'] == .75
    assert path.is_file()
    dataset = client.get('/api/catalog/datasets').json()['datasets'][0]
    assert dataset['dataset_id'] == result.json()['dataset_id']
    assert dataset['valid_ratio'] == .75 and dataset['nodata'] == -9999
