from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.gpx import GPXError, parse_gpx
from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_route_session_presence_is_separate_from_track_resource(monkeypatch):
    from app.main import tracks

    monkeypatch.setitem(tracks, 'active-test', {})
    active = client.get('/api/route-session', params={'track_id': 'active-test'})
    assert active.json() == {'active': True}
    assert active.headers['Cache-Control'] == 'no-store'
    assert client.get('/api/route-session', params={'track_id': 'expired-test'}).json() == {'active': False}
    assert client.get('/api/tracks/expired-test').status_code == 404
    assert client.get('/api/tracks/expired-test/analysis').status_code == 404


@pytest.mark.real_data
def test_real_gpx_segments():
    path = Path(__file__).resolve().parents[2] / "data/raw/wugongshan-original.gpx"
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        pytest.skip('未提供私有武功山 GPX，仅此真实数据回归跳过')
    response = client.post("/api/tracks/import", files={"file": ("route.gpx", data, "application/gpx+xml")})
    assert response.status_code == 200
    info = response.json()
    assert info["segments"] == 5
    assert info["point_count"] == 17368
    result = client.get(f"/api/tracks/{info['track_id']}").json()
    assert len(result["features"]) == 5
    assert sum(f["properties"]["point_count"] for f in result["features"]) == 17368


def test_invalid_coordinates_and_missing_elevation():
    result = parse_gpx(b'<gpx><trk><trkseg><trkpt lat="91" lon="1"/><trkpt lat="1" lon="2"/></trkseg><trkseg><trkpt lat="3" lon="4"/></trkseg></trk></gpx>')
    assert len(result["segments"]) == 2
    assert result["point_count"] == 2
    assert "无效坐标" in result["warnings"][0]


def test_xml_entity_rejected():
    try:
        parse_gpx(b'<!DOCTYPE gpx [<!ENTITY x "abc">]><gpx><trk><trkseg><trkpt lat="1" lon="2"/></trkseg></trk></gpx>')
        assert False
    except GPXError:
        pass


def test_file_limit():
    response = client.post("/api/tracks/import", files={"file": ("big.gpx", b"x" * (10 * 1024 * 1024 + 1))})
    assert response.status_code == 413


def test_gpx_xml_suffix_still_requires_valid_gpx():
    valid = b'<gpx><trk><trkseg><trkpt lat="1" lon="2"/><trkpt lat="1.001" lon="2"/></trkseg></trk></gpx>'
    assert client.post('/api/tracks/import', files={'file': ('route.gpx+xml', valid)}).status_code == 200
    assert client.post('/api/tracks/import', files={'file': ('route.gpx+xml', b'not xml')}).status_code == 422
    assert client.post('/api/tracks/import', files={'file': ('route.gpx+xml.txt', valid)}).status_code == 400


def test_current_track_contract_and_expired_id():
    from app.main import tracks
    first = b'<gpx><trk><name>Other region</name><trkseg><trkpt lat="40" lon="116"><ele>30</ele></trkpt><trkpt lat="40" lon="116.001"><ele>50</ele></trkpt></trkseg></trk></gpx>'
    info = client.post('/api/tracks/import', files={'file': ('other.gpx', first)}).json()
    track_id = info['track_id']
    geometry = client.get(f'/api/tracks/{track_id}').json()
    analysis = client.get(f'/api/tracks/{track_id}/analysis').json()
    assert geometry['metadata']['name'] == 'Other region'
    assert geometry['track_id'] == analysis['track_id'] == track_id
    assert geometry['features'][0]['geometry']['coordinates'][0][:2] == [116, 40]
    assert 80 < analysis['distance_m'] < 90
    assert 'slope_summary' in analysis
    del tracks[track_id]
    for suffix in ('', '/analysis'):
        response = client.get(f'/api/tracks/{track_id}{suffix}')
        assert response.status_code == 404
        assert response.json()['code'] == 'TRACK_NOT_FOUND'


def test_unnamed_track_uses_file_name():
    data = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"/></trkseg></trk></gpx>'
    info = client.post('/api/tracks/import', files={'file': ('independent.gpx', data)}).json()
    assert client.get(f"/api/tracks/{info['track_id']}").json()['metadata']['name'] == 'independent'


def test_invalid_interior_coordinate_breaks_geometry():
    data = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"/><trkpt lat="99" lon="0.01"/><trkpt lat="0" lon="0.02"/></trkseg></trk></gpx>'
    result = parse_gpx(data)
    assert len(result['segments']) == 2
    assert all(len(segment) == 1 for segment in result['segments'])
    from app.analysis import analyze
    assert analyze(result)['distance_m'] == 0


def test_invalid_imagery_metadata_has_understandable_fallback(tmp_path, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, 'IMAGERY_DIR', tmp_path)
    (tmp_path / 'autumn-rgb.png').write_bytes(b'placeholder')
    (tmp_path / 'autumn-rgb.json').write_text('{broken', encoding='utf-8')
    response = client.get('/api/route-imagery')
    assert response.status_code == 409
    assert response.json()['code'] == 'IMAGERY_METADATA_INVALID'


def test_empty_single_and_multiple_points_use_valid_geometry_and_keep_segments():
    data = b'<gpx><trk><trkseg/><trkseg><trkpt lat="0" lon="0"><ele>100</ele></trkpt></trkseg><trkseg><trkpt lat="1" lon="1"/><trkpt lat="1" lon="1.001"/></trkseg></trk></gpx>'
    info = client.post('/api/tracks/import', files={'file': ('mixed.gpx', data)}).json()
    assert info['segments'] == 3
    result = client.get(f"/api/tracks/{info['track_id']}").json()
    features = result['features']
    assert [f['properties']['segment_index'] for f in features] == [0, 1, 2]
    assert [f['properties']['point_count'] for f in features] == [0, 1, 2]
    assert features[0]['geometry'] is None
    assert features[1]['geometry'] == {'type': 'Point', 'coordinates': [0, 0, 100]}
    assert features[2]['geometry'] == {'type': 'LineString', 'coordinates': [[1, 1], [1.001, 1]]}
    analysis = client.get(f"/api/tracks/{info['track_id']}/analysis").json()
    assert 110 < analysis['distance_m'] < 112
    assert {p['segment_index'] for p in analysis['profile']} == {1, 2}


def test_invalid_coordinate_split_returns_points_without_a_false_line():
    data = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"/><trkpt lat="99" lon="1"/><trkpt lat="0" lon="2"/></trkseg></trk></gpx>'
    info = client.post('/api/tracks/import', files={'file': ('broken.gpx', data)}).json()
    result = client.get(f"/api/tracks/{info['track_id']}").json()
    assert [f['geometry']['type'] for f in result['features']] == ['Point', 'Point']
    assert client.get(f"/api/tracks/{info['track_id']}/analysis").json()['distance_m'] == 0
