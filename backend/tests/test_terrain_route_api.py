from fastapi.testclient import TestClient
import numpy as np
import rasterio
from rasterio.transform import from_origin

from app.catalog import api as catalog_api
from app.main import app

client = TestClient(app)


def test_route_area_uses_current_track_and_preserves_segments():
    gpx = (b'<gpx><trk><trkseg><trkpt lon="179.99" lat="0"/>'
           b'<trkpt lon="-179.99" lat="0"/></trkseg><trkseg>'
           b'<trkpt lon="10" lat="1"/></trkseg></trk></gpx>')
    track_id = client.post('/api/tracks/import', files={'file': ('fixture.gpx', gpx)}).json()['track_id']
    response = client.post('/api/terrain/route-area', json={'track_id': track_id, 'buffer_m': 300})
    assert response.status_code == 200
    result = response.json()
    assert result['elevation_status'] == 'not_generated'
    assert 2000 < result['route_length_m'] < 2500
    assert {f['properties']['segment_index'] for f in result['corridor']['features']} == {0, 1}
    assert result['corridor']['approximate'] is True


def test_route_area_reports_missing_track_and_invalid_parameters():
    assert client.post('/api/terrain/route-area', json={'track_id': 'missing'}).status_code == 404
    assert client.post('/api/terrain/route-area', json={'track_id': []}).status_code == 422
    gpx = b'<gpx><trk><trkseg><trkpt lon="1" lat="2"/></trkseg></trk></gpx>'
    track_id = client.post('/api/tracks/import', files={'file': ('fixture.gpx', gpx)}).json()['track_id']
    assert client.post('/api/terrain/route-area', json={'track_id': track_id, 'buffer_m': 0}).status_code == 422
    assert client.post('/api/terrain/route-area', json={'track_id': track_id, 'buffer_m': True}).status_code == 422


def test_candidates_use_registered_raster_mask_and_verify_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', tmp_path)
    assert client.post('/api/catalog/create').status_code == 201
    assert client.post('/api/catalog/sources', json={'source_id': 's', 'name': 'fixture', 'license': 'test'}).status_code == 201
    dem_dir = tmp_path / 'data' / 'dem'
    dem_dir.mkdir(parents=True)
    path = dem_dir / 'fixture.tif'
    with rasterio.open(path, 'w', driver='GTiff', height=10, width=10, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(0, .01, .001, .001), nodata=-9999) as dst:
        dst.write(np.ones((10, 10), dtype='float32'), 1)
    payload = {'source_id': 's', 'relative_path': 'data/dem/fixture.tif', 'vertical_datum': 'test', 'resolution_m': 100}
    assert client.post('/api/catalog/datasets/register', json=payload).status_code == 201
    gpx = b'<gpx><trk><trkseg><trkpt lon="0.002" lat="0.005"/><trkpt lon="0.008" lat="0.005"/></trkseg></trk></gpx>'
    track_id = client.post('/api/tracks/import', files={'file': ('fixture.gpx', gpx)}).json()['track_id']
    response = client.post('/api/terrain/dem-candidates', json={'track_id': track_id, 'buffer_m': 100, 'area_sample_m': 50})
    assert response.status_code == 200
    candidate = response.json()['candidates'][0]
    assert candidate['coverage']['route_coverage_ratio'] == 1
    assert 0 < candidate['coverage']['aoi_coverage_ratio'] <= 1
    assert candidate['coverage_status'] in ('full', 'partial')
    assert candidate['selection_status'] == 'license_and_transform_unverified'
    outside = b'<gpx><trk><trkseg><trkpt lon="1" lat="1"/><trkpt lon="1.01" lat="1"/></trkseg></trk></gpx>'
    outside_id = client.post('/api/tracks/import', files={'file': ('outside.gpx', outside)}).json()['track_id']
    empty = client.post('/api/terrain/dem-candidates', json={'track_id': outside_id, 'buffer_m': 100, 'area_sample_m': 50}).json()
    assert empty['candidates'] == []
    assert '尚未配置' in empty['message']
    path.write_bytes(b'changed')
    response = client.post('/api/terrain/dem-candidates', json={'track_id': track_id, 'buffer_m': 100, 'area_sample_m': 50})
    assert response.json()['candidates'][0]['status'] == 'unavailable'
