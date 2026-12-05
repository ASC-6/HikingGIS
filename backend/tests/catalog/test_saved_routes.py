import hashlib

from fastapi.testclient import TestClient

from app.catalog import api
from app.catalog.store import connect_catalog
from app.main import app, track_sources, tracks


def test_route_save_is_explicit_preserves_source_segments_and_restores(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    gpx = (b'<gpx><trk><name>fixture</name><trkseg><trkpt lon="1" lat="2"/><trkpt lon="1.001" lat="2"/>'
           b'<trkpt lon="0" lat="99"/><trkpt lon="1.002" lat="2"/><trkpt lon="1.003" lat="2"/>'
           b'</trkseg><trkseg/></trk><trk><trkseg><trkpt lon="3" lat="4"/></trkseg></trk></gpx>')
    imported = client.post('/api/tracks/import', files={'file': ('test.gpx', gpx)})
    track_id = imported.json()['track_id']
    assert client.post(f'/api/tracks/{track_id}/save', json={}).status_code == 409
    assert client.post(f'/api/tracks/{track_id}/save', json={'confirmed': 'true'}).status_code == 409
    assert not (tmp_path / 'data/routes').exists()
    saved = client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True})
    assert saved.status_code == 200 and saved.json()['created'] is True
    route_id = hashlib.sha256(gpx).hexdigest()
    assert saved.json()['route_id'] == route_id and saved.json()['omitted_segments'] == 2
    assert (tmp_path / 'data/routes' / f'{route_id}.gpx').read_bytes() == gpx
    assert client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True}).json()['created'] is False
    conn = connect_catalog(api.CATALOG_PATH)
    assert conn.execute('SELECT count(*) FROM route_segments').fetchone()[0] == 2
    assert conn.execute('SELECT count(*) FROM rtree_route_segments_geom').fetchone()[0] == 2
    assert conn.execute('SELECT track_index,segment_index,part_index FROM route_segments ORDER BY fid').fetchall() == [(0, 0, 0), (0, 0, 1)]
    assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    conn.close()
    tracks.pop(track_id, None)
    track_sources.pop(track_id, None)
    restored = client.post(f'/api/catalog/routes/{route_id}/load')
    assert restored.status_code == 200 and restored.json()['track_id'] == track_id
    assert client.get(f'/api/tracks/{track_id}').json()['metadata']['segment_count'] == 4
    (tmp_path / 'data/routes' / f'{route_id}.gpx').write_bytes(b'tampered')
    assert client.post(f'/api/catalog/routes/{route_id}/load').status_code == 409
    assert client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True}).status_code == 409


def test_dateline_route_is_not_written_or_registered(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    gpx = b'<gpx><trk><trkseg><trkpt lon="179.9" lat="0"/><trkpt lon="-179.9" lat="0"/></trkseg></trk></gpx>'
    track_id = client.post('/api/tracks/import', files={'file': ('test.gpx', gpx)}).json()['track_id']
    result = client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True})
    assert result.status_code == 409 and '日期变更线' in result.json()['message']
    assert client.get('/api/catalog/routes').json()['routes'] == []
    assert not (tmp_path / 'data/routes').exists()


def test_failed_route_registration_keeps_copy_and_retry_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    gpx = b'<gpx><trk><trkseg><trkpt lon="1" lat="1"/><trkpt lon="1.01" lat="1"/></trkseg></trk></gpx>'
    track_id = client.post('/api/tracks/import', files={'file': ('test.gpx', gpx)}).json()['track_id']
    conn = connect_catalog(api.CATALOG_PATH)
    with conn:
        conn.execute("CREATE TRIGGER fail_route_audit BEFORE INSERT ON catalog_audit WHEN NEW.object_type='route' BEGIN SELECT RAISE(ABORT, 'failure'); END")
    conn.close()
    failed = client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True})
    assert failed.status_code == 409
    copy = tmp_path / 'data/routes' / f'{hashlib.sha256(gpx).hexdigest()}.gpx'
    assert copy.read_bytes() == gpx and client.get('/api/catalog/routes').json()['routes'] == []
    conn = connect_catalog(api.CATALOG_PATH)
    with conn:
        conn.execute('DROP TRIGGER fail_route_audit')
    conn.close()
    assert client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True}).json()['created'] is True
    assert copy.read_bytes() == gpx
