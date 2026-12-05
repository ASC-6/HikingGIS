import hashlib
import json

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.transform import from_origin

from app.catalog import api as catalog_api
from app.main import app
from app.terrain.dem_surface import build_surface


def test_surface_reuse_elevation_and_integrity(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', tmp_path / 'catalog.gpkg')
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', tmp_path)
    client = TestClient(app)
    assert client.post('/api/catalog/create').status_code == 201
    client.post('/api/catalog/sources', json={'source_id': 's', 'name': 'fixture', 'license': 'test', 'version': 'v1'})
    dem = tmp_path / 'data/dem/fixture.tif'
    dem.parent.mkdir(parents=True)
    with rasterio.open(dem, 'w', driver='GTiff', width=4, height=4, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(10, 20, .1, .1), nodata=-9999) as raster:
        raster.write(np.zeros((4, 4), dtype='float32'), 1)
    datum = 'WGS84 ellipsoidal height, metres'
    result = client.post('/api/catalog/datasets/register', json={'source_id': 's', 'relative_path': 'data/dem/fixture.tif',
                                                                 'vertical_datum': datum, 'resolution_m': 100})
    dataset_id = result.json()['dataset_id']
    assert client.get(f'/api/terrain/surface/{dataset_id}').status_code == 404
    surface_dir = tmp_path / 'data/terrain/surfaces'
    surface_dir.mkdir(parents=True)
    grid = build_surface(dem, vertical_datum=datum)
    content = json.dumps(grid).encode()
    name = 'surface.json'
    (surface_dir / name).write_bytes(content)
    manifest = {**{key: grid[key] for key in ('source_sha256', 'stride_pixels', 'format', 'vertical_datum', 'horizontal_crs', 'nodata', 'valid_pixels', 'sampling')},
                'artifact': name, 'sha256': hashlib.sha256(content).hexdigest(), 'size_bytes': len(content),
                'vertices': len(grid['vertices']), 'triangles': len(grid['triangles']), 'generator_version': 'v1'}
    (surface_dir / (name + '.manifest.json')).write_text(json.dumps(manifest))
    registered = client.post('/api/catalog/products/register', json={'product_id': 'fixture-grid', 'dataset_id': dataset_id,
                             'relative_path': 'data/terrain/surfaces/surface.json', 'product_version': 'v1'})
    assert registered.status_code == 201
    response = client.get(f'/api/terrain/surface/{dataset_id}')
    assert response.status_code == 200
    assert response.json()['grid']['source_sha256'] == grid['source_sha256']
    valid = client.get(f'/api/terrain/elevation/{dataset_id}', params={'longitude': 10.1, 'latitude': 19.9}).json()
    assert valid['valid'] is True and valid['elevation_m'] == 0
    for method in ('triangle', 'bilinear', 'nearest'):
        result = client.get(f'/api/terrain/elevation/{dataset_id}', params={'longitude': 10.1, 'latitude': 19.9, 'method': method}).json()
        assert result['valid'] is True and result['elevation_m'] == 0
    assert client.get(f'/api/terrain/elevation/{dataset_id}', params={'longitude': 10.1, 'latitude': 19.9, 'method': 'unknown'}).status_code == 422
    outside = client.get(f'/api/terrain/elevation/{dataset_id}', params={'longitude': 11, 'latitude': 19.9}).json()
    assert outside['valid'] is False and outside['elevation_m'] is None
    gpx = b'<gpx><trk><trkseg><trkpt lon="10.1" lat="19.9"/><trkpt lon="10.1001" lat="19.9"/></trkseg></trk></gpx>'
    track_id = client.post('/api/tracks/import', files={'file': ('route.gpx', gpx)}).json()['track_id']
    read_only = client.post('/api/terrain/drape', json={'track_id': track_id, 'dataset_id': dataset_id, 'register_cache': False})
    assert read_only.status_code == 200
    assert read_only.json()['cache_hit'] is None and read_only.json()['start'][2] == 0
    assert client.get('/api/terrain/cache-indexes').json()['indexes'] == []
    draped = client.post('/api/terrain/drape', json={'track_id': track_id, 'dataset_id': dataset_id})
    assert draped.status_code == 200
    assert draped.json()['start'][2] == 0 and draped.json()['end'][2] == 0
    assert draped.json()['cache_hit'] is False
    again = client.post('/api/terrain/drape', json={'track_id': track_id, 'dataset_id': dataset_id})
    assert again.json()['cache_hit'] is True
    changed = client.post('/api/terrain/drape', json={'track_id': track_id, 'dataset_id': dataset_id, 'buffer_m': 500})
    assert changed.json()['cache_hit'] is False
    link_url = f'/api/tracks/{track_id}/link-product'
    assert client.post(link_url, json={'product_id': 'fixture-grid', 'confirmed': True}).status_code == 409
    assert client.post(f'/api/tracks/{track_id}/save', json={'confirmed': True}).status_code == 200
    assert client.post(link_url, json={'product_id': 'fixture-grid'}).status_code == 422
    linked = client.post(link_url, json={'product_id': 'fixture-grid', 'confirmed': True})
    assert linked.status_code == 200 and linked.json()['created'] is True
    assert client.post(link_url, json={'product_id': 'fixture-grid', 'confirmed': True}).json()['created'] is False
    assert client.get('/api/catalog/products/fixture-grid').json()['dependencies']['routes'] == 1
    assert client.post('/api/catalog/products/fixture-grid/remove-registration', json={'confirmed': True}).status_code == 409
    other_gpx = b'<gpx><trk><trkseg><trkpt lon="10.10005" lat="19.9"/><trkpt lon="10.10015" lat="19.9"/></trkseg></trk></gpx>'
    other_id = client.post('/api/tracks/import', files={'file': ('other.gpx', other_gpx)}).json()['track_id']
    other_request = {'track_id': other_id, 'dataset_id': dataset_id}
    assert client.post('/api/terrain/drape', json=other_request).json()['cache_hit'] is False
    assert client.post('/api/terrain/drape', json=other_request).json()['cache_hit'] is True
    assert len(client.get('/api/catalog/products').json()['products']) == 1
    (surface_dir / name).write_bytes(b'corrupt')
    assert client.get(f'/api/terrain/surface/{dataset_id}').status_code == 409
    assert client.post('/api/terrain/drape', json={'track_id': track_id, 'dataset_id': dataset_id}).status_code == 409
