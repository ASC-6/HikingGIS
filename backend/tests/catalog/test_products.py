import hashlib
import json

from fastapi.testclient import TestClient
from shapely.geometry import box

from app.catalog import api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog
from app.main import app


def test_existing_mesh_registration_jobs_and_safe_removal(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    data = tmp_path / 'data'
    (data / 'dem').mkdir(parents=True)
    (data / 'terrain').mkdir()
    source = data / 'dem' / 'fixture.tif'
    source.write_bytes(b'isolated test source')
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    conn = connect_catalog(api.CATALOG_PATH)
    add_source(conn, source_id='s', name='fixture', license='test')
    register_dem(conn, dataset_id='d', source_id='s', sha256=source_sha,
                 relative_path='data/dem/fixture.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=30,
                 nodata=None, footprint=box(1, 2, 3, 4))
    conn.close()

    mesh = {'format': 'hikinggis-dem-grid-v1', 'source_sha256': source_sha,
            'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84 ellipsoidal height, metres',
            'stride_pixels': 1, 'vertices': [[1, 2, 0], [2, 2, 1], [1, 3, 2]], 'triangles': [[0, 1, 2]]}
    path = data / 'terrain' / 'mesh.json'
    payload = json.dumps(mesh).encode()
    path.write_bytes(payload)
    manifest = {'artifact': path.name, 'sha256': hashlib.sha256(payload).hexdigest(),
                'size_bytes': len(payload), 'source_sha256': source_sha, 'format': mesh['format'],
                'horizontal_crs': mesh['horizontal_crs'], 'vertical_datum': mesh['vertical_datum'],
                'stride_pixels': 1, 'vertices': 3, 'triangles': 1}
    (data / 'terrain' / 'mesh.json.manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    request = {'product_id': 'p', 'dataset_id': 'd', 'relative_path': 'data/terrain/mesh.json', 'product_version': '1'}
    assert client.post('/api/catalog/products/register', json={**request, 'relative_path': '../mesh.json'}).status_code == 409
    response = client.post('/api/catalog/products/register', json=request)
    assert response.status_code == 201
    assert response.json()['product']['sha256'] == manifest['sha256']
    assert 'relative_path' not in client.get('/api/catalog/products').json()['products'][0]
    assert client.post('/api/catalog/products/register', json={**request, 'product_id': 'p2'}).status_code == 409
    assert client.get('/api/catalog/products/p/verify').json()['valid'] is True
    mesh_response = client.get('/api/catalog/products/p/mesh')
    assert mesh_response.content == payload
    assert mesh_response.headers['x-product-sha256'] == manifest['sha256']
    report = client.get('/api/catalog/reconciliation').json()['reconciliation']
    assert report['manifest_invalid'] == [] and report['unregistered'] == []
    assert client.post('/api/catalog/datasets/d/remove-registration', json={'confirmed': True}).status_code == 409
    tin_data = {'format': 'hikinggis-tin-v1', 'vertices_lon_lat_ellipsoidal_m': mesh['vertices'],
                'triangles': mesh['triangles']}
    tin_bytes = json.dumps(tin_data).encode()
    tin_path = data / 'dem' / 'fixture-tin.json'
    tin_path.write_bytes(tin_bytes)
    tin_meta = {'input_sha256': source_sha, 'output_sha256': hashlib.sha256(tin_bytes).hexdigest(),
                'source_crs': 'EPSG:4326', 'vertical_datum': mesh['vertical_datum'],
                'vertex_count': 3, 'triangle_count': 1, 'sampling_interval': '6 pixels'}
    tin_path.with_suffix('.metadata.json').write_text(json.dumps(tin_meta), encoding='utf-8')
    tin_request = {'tin_id': 'tin', 'dataset_id': 'd', 'relative_path': 'data/dem/fixture-tin.json'}
    assert client.post('/api/catalog/tins/register', json=tin_request).status_code == 201
    assert client.get('/api/catalog/tins/tin').json()['tin']['vertex_count'] == 3
    assert client.post('/api/catalog/tins/register', json={**tin_request, 'tin_id': 'duplicate'}).status_code == 409
    assert client.get('/api/catalog/datasets/d').json()['dependencies']['tin_models'] == 1
    assert client.post('/api/catalog/jobs', json={'job_id': 'j', 'parameters': {'method': 'surface'}}).status_code == 201
    assert client.post('/api/catalog/jobs/j/transition', json={'status': 'succeeded', 'output_product_id': 'p'}).status_code == 409
    assert client.post('/api/catalog/jobs/j/transition', json={'status': 'running', 'progress': 10}).status_code == 200
    assert client.post('/api/catalog/jobs/j/transition', json={'status': 'running', 'progress': 5}).status_code == 409
    assert client.post('/api/catalog/jobs/j/transition', json={'status': 'succeeded', 'output_product_id': 'missing'}).status_code == 409
    assert client.post('/api/catalog/jobs/j/transition', json={'status': 'succeeded', 'output_product_id': 'p'}).json()['job']['progress'] == 100
    assert client.get('/api/catalog/jobs/j').json()['job']['status'] == 'succeeded'
    assert client.get('/api/catalog/jobs/j').json()['job']['created_at']
    assert [event['action'] for event in client.get('/api/catalog/jobs/j/events').json()['events']] == ['create', 'running', 'succeeded']
    assert client.post('/api/catalog/products/p/remove-registration', json={'confirmed': True}).status_code == 409
    # A changed artifact must be detected, never silently repaired.
    path.write_bytes(payload + b' ')
    assert client.get('/api/catalog/products/p/verify').json()['valid'] is False
    assert client.get('/api/catalog/products/p/mesh').status_code == 409
    assert client.get('/api/catalog/reconciliation').json()['reconciliation']['hash_mismatch'] == ['data/terrain/mesh.json']
    assert source.read_bytes() == b'isolated test source'
    assert path.read_bytes() == payload + b' '
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    assert conn.execute("SELECT count(*) FROM catalog_audit WHERE object_type='job'").fetchone()[0] == 3
    conn.close()

def test_recover_orphan_requires_confirmation_integrity_and_atomic_audit(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    dem_dir, product_dir = tmp_path / 'data/dem', tmp_path / 'data/terrain'
    dem_dir.mkdir(parents=True)
    product_dir.mkdir(parents=True)
    source = dem_dir / 'source.tif'
    source.write_bytes(b'isolated recovery source')
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    conn = connect_catalog(api.CATALOG_PATH)
    add_source(conn, source_id='src', name='test', license='test')
    register_dem(conn, dataset_id='dem', source_id='src', sha256=source_hash,
                 relative_path='data/dem/source.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=30,
                 nodata=None, footprint=box(0, 0, 1, 1))
    conn.close()
    mesh = {'format': 'hikinggis-dem-grid-v1', 'source_sha256': source_hash,
            'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84 ellipsoidal height, metres',
            'stride_pixels': 1, 'vertices': [[0, 0, 0], [1, 0, 1], [0, 1, 2]], 'triangles': [[0, 1, 2]]}
    payload = json.dumps(mesh).encode()
    path = product_dir / 'orphan.json'
    path.write_bytes(payload)
    manifest = {'artifact': path.name, 'sha256': '0' * 64, 'size_bytes': len(payload),
                'source_sha256': source_hash, 'format': mesh['format'], 'horizontal_crs': mesh['horizontal_crs'],
                'vertical_datum': mesh['vertical_datum'], 'stride_pixels': 1, 'vertices': 3, 'triangles': 1}
    manifest_path = product_dir / 'orphan.json.manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    request = {'product_id': 'recovered', 'dataset_id': 'dem', 'relative_path': 'data/terrain/orphan.json',
               'product_version': 'v1'}
    url = '/api/catalog/products/recover-registration'
    assert client.post(url, json=request).status_code == 409
    assert client.post(url, json={**request, 'confirmed': 'true'}).status_code == 422
    assert client.post(url, json={**request, 'confirmed': True}).status_code == 409
    assert client.get('/api/catalog/products').json()['products'] == []
    manifest['sha256'] = hashlib.sha256(payload).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    manifest_before = manifest_path.read_bytes()
    # A simulated audit failure must roll back the metadata insertion as well.
    conn = connect_catalog(api.CATALOG_PATH)
    with conn:
        conn.execute("CREATE TRIGGER fail_recovery BEFORE INSERT ON catalog_audit WHEN NEW.action='recover' BEGIN SELECT RAISE(ABORT, 'test'); END")
    conn.close()
    assert client.post(url, json={**request, 'confirmed': True}).status_code == 409
    assert client.get('/api/catalog/products').json()['products'] == []
    conn = connect_catalog(api.CATALOG_PATH)
    with conn:
        conn.execute('DROP TRIGGER fail_recovery')
    conn.close()
    assert client.post(url, json={**request, 'confirmed': True}).status_code == 201
    assert client.get('/api/catalog/products/recovered/verify').json()['valid'] is True
    assert client.post(url, json={**request, 'product_id': 'duplicate', 'confirmed': True}).status_code == 409
    assert client.get('/api/catalog/datasets/dem').json()['dependencies']['terrain_products'] == 1
    assert client.post('/api/catalog/datasets/dem/remove-registration', json={'confirmed': True}).status_code == 409
    assert client.post('/api/catalog/jobs', json={'job_id': 'j_recovery'}).status_code == 201
    assert client.post('/api/catalog/jobs/j_recovery/transition', json={'status': 'running'}).status_code == 200
    assert client.post('/api/catalog/jobs/j_recovery/transition', json={'status': 'succeeded',
                       'output_product_id': 'recovered'}).status_code == 200
    assert client.post('/api/catalog/products/recovered/remove-registration', json={'confirmed': True}).status_code == 409
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute("SELECT action FROM catalog_audit WHERE object_type='terrain' AND object_id='recovered'").fetchall() == [('recover',)]
    assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    conn.close()
    assert path.read_bytes() == payload
    assert manifest_path.read_bytes() == manifest_before
    assert source.read_bytes() == b'isolated recovery source'


def test_real_verification_job_persists_success_and_detects_corruption(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    dem_dir, product_dir = tmp_path / 'data/dem', tmp_path / 'data/terrain'
    dem_dir.mkdir(parents=True)
    product_dir.mkdir(parents=True)
    source = dem_dir / 'source.tif'
    source.write_bytes(b'fixture source')
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    conn = connect_catalog(api.CATALOG_PATH)
    add_source(conn, source_id='source', name='fixture', license='test')
    register_dem(conn, dataset_id='dem', source_id='source', sha256=source_hash,
                 relative_path='data/dem/source.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=30,
                 nodata=None, footprint=box(0, 0, 1, 1))
    conn.close()
    mesh = {'format': 'hikinggis-dem-grid-v1', 'source_sha256': source_hash,
            'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84 ellipsoidal height, metres',
            'stride_pixels': 1, 'vertices': [[0, 0, 0], [1, 0, 1], [0, 1, 2]], 'triangles': [[0, 1, 2]]}
    payload = json.dumps(mesh).encode()
    path = product_dir / 'mesh.json'
    path.write_bytes(payload)
    manifest = {'artifact': path.name, 'sha256': hashlib.sha256(payload).hexdigest(),
                'size_bytes': len(payload), 'source_sha256': source_hash, 'format': mesh['format'],
                'horizontal_crs': mesh['horizontal_crs'], 'vertical_datum': mesh['vertical_datum'],
                'stride_pixels': 1, 'vertices': 3, 'triangles': 1}
    path.with_name(path.name + '.manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    assert client.post('/api/catalog/products/register', json={'product_id': 'p', 'dataset_id': 'dem',
                       'relative_path': 'data/terrain/mesh.json', 'product_version': 'v1'}).status_code == 201
    url = '/api/catalog/jobs/verify-product'
    success = client.post(url, json={'job_id': 'verify-ok', 'product_id': 'p'})
    assert success.status_code == 201
    job = success.json()['job']
    assert job['status'] == 'succeeded' and json.loads(job['parameters_json'])['verification_result']['valid']
    assert [e['action'] for e in client.get('/api/catalog/jobs/verify-ok/events').json()['events']] == ['create', 'running', 'succeeded']
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute("SELECT status FROM processing_jobs WHERE job_id='verify-ok'").fetchone()[0] == 'succeeded'
    conn.close()
    path.write_bytes(payload + b'corrupt')
    failure = client.post(url, json={'job_id': 'verify-bad', 'product_id': 'p'}).json()['job']
    assert failure['status'] == 'failed' and not json.loads(failure['parameters_json'])['verification_result']['valid']
    assert failure['error_message'] and source.read_bytes() == b'fixture source'
    assert [e['action'] for e in client.get('/api/catalog/jobs/verify-bad/events').json()['events']] == ['create', 'running', 'failed']
    retry = '/api/catalog/jobs/verify-bad/retry-verification'
    assert client.post(retry, json={'job_id': 'verify-retry'}).status_code == 409
    assert client.post(retry, json={'job_id': 'verify-retry', 'confirmed': 'true'}).status_code == 422
    path.write_bytes(payload)
    retried = client.post(retry, json={'job_id': 'verify-retry', 'confirmed': True})
    assert retried.status_code == 201 and retried.json()['job']['status'] == 'succeeded'
    assert json.loads(retried.json()['job']['parameters_json'])['retry_of'] == 'verify-bad'
    assert client.get('/api/catalog/jobs/verify-bad').json()['job']['status'] == 'failed'
    assert client.post('/api/catalog/jobs/verify-ok/retry-verification', json={'job_id': 'another', 'confirmed': True}).status_code == 409
    assert client.post('/api/catalog/jobs', json={'job_id': 'verify-forged', 'parameters': {'kind': 'verify_existing_mesh'}}).status_code == 201
    assert client.post('/api/catalog/jobs/verify-forged/transition', json={'status': 'running'}).status_code == 200
    assert client.post('/api/catalog/jobs/verify-forged/transition', json={'status': 'succeeded', 'output_product_id': 'p'}).status_code == 409

