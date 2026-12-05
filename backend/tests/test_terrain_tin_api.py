import json
from hashlib import sha256

from fastapi.testclient import TestClient

import app.main as main


def test_tin_endpoints_report_missing_and_invalid(monkeypatch, tmp_path):
    monkeypatch.setattr(main, 'TIN_DIR', tmp_path)
    client = TestClient(main.app)
    assert client.get('/api/terrain/tin').json()['code'] == 'TIN_UNAVAILABLE'
    (tmp_path / 'fabdem_tin.metadata.json').write_text('{broken', encoding='utf-8')
    response = client.get('/api/terrain/tin/metadata')
    assert response.status_code == 404
    assert response.json()['code'] == 'TIN_METADATA_UNAVAILABLE'


def test_tin_endpoints_return_only_public_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(main, 'TIN_DIR', tmp_path)
    (tmp_path / 'fabdem_tin.json').write_text('{"vertices":[]}', encoding='utf-8')
    metadata = dict(vertex_count=3, triangle_count=1, sampling_stride_pixels=6,
                    sampling_interval='example', nominal_source_resolution='example',
                    source='FABDEM', vertical_datum='ellipsoidal', input_sha256='a',
                    output_sha256=sha256(b'{"vertices":[]}').hexdigest(), input_file='private path')
    (tmp_path / 'fabdem_tin.metadata.json').write_text(json.dumps(metadata), encoding='utf-8')
    client = TestClient(main.app)
    assert client.get('/api/terrain/tin').json() == {'vertices': []}
    body = client.get('/api/terrain/tin/metadata').json()
    assert body['vertex_count'] == 3
    assert 'input_file' not in body
    (tmp_path / 'fabdem_tin.json').write_text('tampered', encoding='utf-8')
    assert client.get('/api/terrain/tin').json()['code'] == 'TIN_INTEGRITY_ERROR'
