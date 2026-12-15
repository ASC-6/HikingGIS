import hashlib

import numpy as np
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.transform import Affine, from_origin
from shapely.geometry import box

from app.catalog import api as catalog_api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog, create_catalog
from app.landscape.api import router


def test_catalog_landscape_capabilities_are_opt_in_and_distinguish_native_analysis(monkeypatch, tmp_path):
    catalogue = tmp_path / 'fixture.gpkg'
    create_catalog(catalogue)
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', catalogue)
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', tmp_path)
    inputs = {
        'north': ('EPSG:4326', from_origin(10, 20, .0001, .0001)),
        'metres': ('EPSG:3857', from_origin(1_000_000, 2_000_000, 15, 15)),
        'rotated': ('EPSG:4326', Affine(.0001, .00002, 10, 0, -.0001, 20)),
        'missing': ('EPSG:4326', from_origin(10, 20, .0001, .0001)),
    }
    conn = connect_catalog(catalogue)
    try:
        add_source(conn, source_id='fixture', name='synthetic', license='fixture')
        for index, (name, (crs, transform)) in enumerate(inputs.items()):
            file = tmp_path / (name + '.tif')
            with rasterio.open(file, 'w', driver='GTiff', width=8, height=8, count=1,
                               dtype='float32', crs=crs, transform=transform) as raster:
                raster.write(np.arange(64, dtype='float32').reshape(8, 8) + index, 1)
            register_dem(conn, dataset_id=name, source_id='fixture', sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                         relative_path=file.name, horizontal_crs=crs, vertical_datum='WGS84 ellipsoidal height, metres',
                         resolution_m=10, nodata=None, footprint=box(10, 19.999, 10.001, 20))
            if name == 'missing':
                file.unlink()
    finally:
        conn.close()
    app = FastAPI()
    app.include_router(catalog_api.router)
    app.include_router(router)
    client = TestClient(app)
    assert all('landscape_capabilities' not in item for item in client.get('/api/catalog/datasets').json()['datasets'])
    rows = client.get('/api/catalog/datasets?landscape_capabilities=true').json()['datasets']
    capabilities = {row['dataset_id']: row['landscape_capabilities'] for row in rows}
    for kind in ('terrain', 'viewshed', 'corridor'):
        assert capabilities['north'][kind]['calculation']['status'] == 'available'
        assert capabilities['north'][kind]['preview']['status'] == 'available'
        assert capabilities['rotated'][kind]['calculation']['status'] == 'unavailable'
        assert '旋转' in capabilities['rotated'][kind]['calculation']['reason']
        assert capabilities['missing'][kind]['calculation']['status'] == 'unverified'
    assert capabilities['metres']['terrain']['calculation']['status'] == 'available'
    assert capabilities['metres']['viewshed']['preview']['status'] == 'unavailable'
    assert capabilities['metres']['corridor']['preview']['status'] == 'available'
    assert client.get('/api/landscape/terrain/metres').status_code == 200
    assert client.get('/api/landscape/terrain/rotated').status_code == 409
