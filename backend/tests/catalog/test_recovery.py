import hashlib
import json

from fastapi.testclient import TestClient

from app.catalog import api
from app.catalog.products import transition_job
from app.catalog.store import connect_catalog
from app.main import app


def test_recovery_inspection_is_read_only_and_conservative(monkeypatch, tmp_path):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    product = 'grid-' + 'a' * 32
    build = {'kind': 'build_dem_grid', 'product_id': product, 'source_sha256': 'a' * 64}
    verify = {'kind': 'verify_existing_mesh', 'product_id': 'missing'}
    assert client.post('/api/catalog/jobs', json={'job_id': 'build', 'parameters': build}).status_code == 201
    assert client.post('/api/catalog/jobs', json={'job_id': 'verify', 'parameters': verify}).status_code == 201
    assert client.post('/api/catalog/jobs/build/transition', json={'status': 'running'}).status_code == 409
    conn = connect_catalog(api.CATALOG_PATH)
    transition_job(conn, 'build', status='running')
    before = conn.execute('SELECT * FROM processing_jobs ORDER BY job_id').fetchall()
    audit_before = conn.execute('SELECT count(*) FROM catalog_audit').fetchone()[0]
    conn.close()
    result = {item['job_id']: item for item in client.get('/api/catalog/jobs/recovery').json()['jobs']}
    assert result['build']['assessment'] == 'needs_review'
    assert result['build']['retry_verification'] is False
    assert result['verify']['assessment'] == 'verification_retry_available'
    assert result['verify']['retry_verification'] is True
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)
    path = tmp_path / 'data' / 'terrain' / 'products' / product / 'mesh.json'
    path.parent.mkdir(parents=True)
    payload = b'partial test mesh'
    path.write_bytes(payload)
    partial = client.get('/api/catalog/jobs/recovery').json()['jobs']
    assert '部分输出' in next(i for i in partial if i['job_id'] == 'build')['message']
    manifest = {'sha256': hashlib.sha256(payload).hexdigest(), 'source_sha256': 'a' * 64}
    path.with_name('mesh.json.manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    assessed = client.get('/api/catalog/jobs/recovery').json()['jobs']
    assert '尚未登记' in next(i for i in assessed if i['job_id'] == 'build')['message']
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute('SELECT * FROM processing_jobs ORDER BY job_id').fetchall() == before
    assert conn.execute('SELECT count(*) FROM catalog_audit').fetchone()[0] == audit_before
    assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    conn.close()
    assert path.read_bytes() == payload
