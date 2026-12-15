import base64
import hashlib
import json

import numpy as np
import pytest
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app import local_geotiff
from app.catalog.imagery import ImageryCatalog
from app.catalog.store import create_catalog
from app.sentinel_api import make_router
from app.sentinel_jobs import Store


META = {
    'source': 'HikingGIS synthetic fixture', 'source_id': 'rgb-test',
    'source_reference': 'Generated in test_local_geotiff.py',
    'acquired_on': '2026-12-01', 'archived_on': '2026-12-02',
    'license': 'CC0-1.0', 'attribution': 'HikingGIS synthetic data',
    'bands': ['red', 'green', 'blue'], 'sample_type': 'archived_dn',
}
URL = '/api/sentinel/library/local-geotiff'


def tiff(*, crs='EPSG:4326', nodata=0, dtype='uint8', width=7, count=3, blank=False):
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=width, height=5, count=count, dtype=dtype, crs=crs,
                         transform=from_origin(10, 20, .001, .001), nodata=nodata) as dataset:
            data = np.zeros((count, 5, width), dtype=dtype)
            if not blank:
                for band, plane in enumerate(data):
                    plane[:] = 40 + band * 50
                data[0, 0, 0] = 0
            dataset.write(data)
        return memory.read()


def client(path):
    store = Store(path)
    app = FastAPI()
    catalog_path = path / 'catalog.gpkg'
    if not catalog_path.exists():
        create_catalog(catalog_path)
    index = ImageryCatalog(path, catalog_path, path / 'products')
    app.include_router(make_router({}, store=store, imagery=index))
    return TestClient(app)


def upload(api, payload, metadata=META, **kwargs):
    headers = {'Content-Type': 'image/tiff', **kwargs}
    if metadata is not None:
        headers['X-HikingGIS-Imagery-Metadata'] = base64.b64encode(json.dumps(metadata).encode()).decode()
    return api.post(URL, content=payload, headers=headers)


def items(api):
    return api.get('/api/sentinel/library').json()['products']


def test_ingest_dedupe_and_reopen(tmp_path):
    data = tiff(dtype='uint16')
    before = hashlib.sha256(data).hexdigest()
    api = client(tmp_path)
    response = upload(api, data)
    assert response.status_code == 200 and response.json()['duplicate'] is False
    identifier = response.json()['id']
    reopened = client(tmp_path)
    assert upload(reopened, data, dict(reversed(list(META.items())))).json() == {'id': identifier, 'duplicate': True}
    [item] = items(reopened)
    assert item['kind'] == 'local_geotiff' and item['files_present']
    assert item['local_source']['license'] == 'CC0-1.0' and item['width'] == 7 and item['height'] == 5
    assert item['files']['source.tif']['sha256'] == before
    assert (tmp_path / 'products' / identifier / 'source.tif').read_bytes() == data
    image = reopened.get(item['image_url'])
    assert image.status_code == 200 and image.headers['content-type'] == 'image/png'
    with MemoryFile(image.content) as memory, memory.open() as dataset:
        alpha = dataset.read(4)
        assert alpha[0, 0] == 0 and alpha[0, 1] == 255
    assert not list((tmp_path / '.staging').iterdir())
    different = upload(reopened, data, {**META, 'source_reference': 'A different documented acquisition'})
    assert different.status_code == 200 and different.json()['id'] != identifier
    assert len(items(reopened)) == 2


def test_rendered_rgb_is_preserved(tmp_path):
    api = client(tmp_path)
    response = upload(api, tiff(), {**META, 'sample_type': 'rendered_rgb'})
    assert response.status_code == 200
    [item] = items(api)
    with rasterio.open(tmp_path / 'products' / item['id'] / 'display.tif') as ds:
        assert ds.read()[:, 0, 1].tolist() == [40, 90, 140, 255]
    assert item['parameters']['display'] == 'rgb8'
    assert upload(api, tiff(dtype='uint16'), {**META, 'sample_type': 'rendered_rgb'}).json()['detail']['code'] == 'LOCAL_IMAGERY_BANDS'


@pytest.mark.parametrize(('case', 'status', 'code'), [
    ('missing_source', 422, 'LOCAL_IMAGERY_METADATA'),
    ('missing_bands', 422, 'LOCAL_IMAGERY_METADATA'),
    ('bad_tiff', 422, 'LOCAL_IMAGERY_TIFF'),
    ('no_crs', 422, 'LOCAL_IMAGERY_CRS'),
    ('no_nodata', 422, 'LOCAL_IMAGERY_NODATA'),
    ('side_limit', 413, 'LOCAL_IMAGERY_PIXELS'),
    ('byte_limit', 413, 'LOCAL_IMAGERY_SIZE'),
    ('empty', 422, 'LOCAL_IMAGERY_EMPTY'),
    ('one_band', 422, 'LOCAL_IMAGERY_BANDS'),
    ('hash_mismatch', 422, 'LOCAL_IMAGERY_CHECKSUM'),
    ('server_path', 422, 'LOCAL_IMAGERY_METADATA'),
    ('url_instead_of_file', 422, 'LOCAL_IMAGERY_TIFF'),
])
def test_invalid_inputs_do_not_register(tmp_path, monkeypatch, case, status, code):
    metadata = META.copy()
    payload = b'not a tiff'
    if case == 'missing_source':
        metadata.pop('source')
    elif case == 'missing_bands':
        metadata.pop('bands')
    elif case == 'no_crs':
        payload = tiff(crs=None)
    elif case == 'no_nodata':
        payload = tiff(nodata=None)
    elif case == 'side_limit':
        payload = tiff(width=4097)
    elif case == 'byte_limit':
        monkeypatch.setattr(local_geotiff, 'MAX_UPLOAD', 8)
        payload = tiff()
    elif case == 'empty':
        payload = tiff(blank=True)
    elif case == 'one_band':
        payload = tiff(count=1)
    elif case == 'hash_mismatch':
        metadata['source_sha256'] = 'a' * 64
        payload = tiff()
    elif case == 'server_path':
        metadata['path'] = 'C:/never-read.tif'
    elif case == 'url_instead_of_file':
        payload = b'https://invalid.example/not-requested.tif'
    api = client(tmp_path)
    response = upload(api, payload, metadata)
    assert response.status_code == status and response.json()['detail']['code'] == code
    assert not items(api) and not list((tmp_path / '.staging').glob('*'))
    assert not list((tmp_path / 'products').glob('*'))


def test_stream_byte_budget_without_content_length(tmp_path, monkeypatch):
    monkeypatch.setattr(local_geotiff, 'MAX_UPLOAD', 8)
    api = client(tmp_path)
    response = upload(api, iter([b'12345678', b'9']))
    assert response.status_code == 413
    assert response.json()['detail']['code'] == 'LOCAL_IMAGERY_SIZE'
    assert not items(api) and not list((tmp_path / '.staging').glob('*'))


def test_render_failure_leaves_no_product(tmp_path, monkeypatch):
    def fail_render(stage, *args, **kwargs):
        (stage / 'display.tif').write_bytes(b'incomplete')
        raise OSError('fixture write failure')

    monkeypatch.setattr(local_geotiff, 'write_rgb_display', fail_render)
    api = client(tmp_path)
    result = upload(api, tiff())
    assert result.status_code == 507 and result.json()['detail']['code'] == 'LOCAL_IMAGERY_STORAGE'
    assert not items(api) and not list((tmp_path / '.staging').glob('*'))
