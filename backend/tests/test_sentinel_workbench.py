from datetime import date
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from threading import Event
from time import monotonic, sleep
from zipfile import ZipFile
from functools import partial
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.shutil import copy as raster_copy
from rasterio.transform import from_origin
from shapely.geometry import box, mapping, shape

from app.sentinel_api import make_router
from app.sentinel_catalog import WUGONGSHAN_AOI_ID, WUGONGSHAN_QUERY_BOUNDS, route_aoi, search
from app.sentinel_jobs import Store, atomic_json
from app.sentinel_processing import safe_members, verify_safe_archive

TRACK = {'segments': [[{'lon': 3, 'lat': .002}, {'lon': 3.002, 'lat': .002}]]}
PRODUCT_ID = str(UUID(int=17))
ASSET_ID = str(UUID(int=19))
QUICKLOOK = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==')
PREFIX = '/api/sentinel'
AOI_BODY = {'track_id': 'test', 'buffer_m': 120}
DATE = {'start': '2025-01-01', 'end': '2025-01-31'}


def safe_zip(extra=None, *, metadata='<Level-2A_User_Product/>', crs='EPSG:32631', origin=(499850, 520),
             safe_name='SAMPLE.SAFE', tile='T'):
    memory = BytesIO()
    with ZipFile(memory, 'w') as archive:
        archive.writestr(f'{safe_name}/MTD_MSIL2A.xml', metadata)
        archive.writestr(f'{safe_name}/manifest.safe', '<xfdu:XFDU xmlns:xfdu="urn:ccsds:schema:xfdu:1"/>')
        archive.writestr(f'{safe_name}/AUX_DATA/quality.txt', 'synthetic-quality-data')
        for band, value, resolution in [('B04', 600, 10), ('B03', 300, 10), ('B02', 20, 10), ('SCL', 4, 20)]:
            data = np.full((64, 64), value, 'uint16')
            if band == 'SCL':
                data[:, :12] = 9
            with MemoryFile() as source, MemoryFile(ext='.jp2') as jp2:
                with source.open(driver='GTiff', width=64, height=64, count=1, dtype='uint16',
                                 crs=crs, transform=from_origin(*origin, resolution, resolution)) as ds:
                    ds.write(data, 1)
                with source.open() as ds:
                    raster_copy(ds, jp2.name, driver='JP2OpenJPEG', REVERSIBLE='YES', QUALITY=100,
                                GeoJP2='YES', GMLJP2='YES')
                archive.writestr(f'{safe_name}/GRANULE/{tile}/IMG_DATA/R{resolution}m/{tile}_{band}_{resolution}m.jp2',
                                 jp2.read())
        if extra:
            archive.writestr(extra, b'bad')
    return memory.getvalue()


def product_row(archive, *, identifier=PRODUCT_ID, bounds=(2.99, -.01, 3.01, .02), cloud=None):
    return {
        'Id': identifier, 'Name': 'S2A_MSIL2A_20250115T025919_N0511_R032_T31NAA_20250115T083919.SAFE',
        'ContentDate': {'Start': '2025-01-15T02:59:19Z'}, 'ContentLength': len(archive),
        'Online': True, 'GeoFootprint': mapping(box(*bounds)),
        'Checksum': [{'Algorithm': 'SHA-256', 'Value': sha256(archive).hexdigest()}],
        'Assets': [{'Type': 'QUICKLOOK', 'Id': ASSET_ID}],
        'Attributes': [] if cloud is None else [{'Name': 'cloudCover', 'Value': cloud}],
    }


def wugongshan_sample():
    from pyproj import Transformer

    name = 'S2B_MSIL2A_20261010T030327_N0511_R032_T50RKR_20261010T075531.SAFE'
    stamp = '2026-10-10T03:03:27Z'
    metadata = (f'<Level-2A_User_Product><PRODUCT_URI>{name}</PRODUCT_URI>'
                '<PROCESSING_LEVEL>Level-2A</PROCESSING_LEVEL><PROCESSING_BASELINE>05.11</PROCESSING_BASELINE>'
                f'<PRODUCT_START_TIME>{stamp}</PRODUCT_START_TIME></Level-2A_User_Product>')
    x, y = Transformer.from_crs(4326, 32650, always_xy=True).transform(114.185, 27.46)
    archive = safe_zip(metadata=metadata, crs='EPSG:32650', origin=(round(x - 320), round(y + 320)),
                       safe_name=name, tile='T50RKR')
    row = product_row(archive, bounds=(114.1, 27.35, 114.32, 27.62), cloud=4)
    return archive, {**row, 'Name': name, 'ContentDate': {'Start': stamp}}


def test_wugongshan_plan_binds_egress_and_single_download(monkeypatch, tmp_path):
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'test-only')
    archive, row = wugongshan_sample()
    calls = []

    def record_download(request, payload):
        calls.append('download')
        return httpx.Response(200, stream=httpx.ByteStream(payload), headers={'Content-Length': str(len(payload))})

    store, provider, _ = setup_fixture(tmp_path, rows=[row], archive=archive, download=record_download)

    def record_search(area, *options):
        assert area['external_bounds'] == [WUGONGSHAN_QUERY_BOUNDS]
        calls.append('catalogue')
        return provider(area, *options)

    def unexpected_preview(_):
        calls.append('preview')
        return httpx.Response(500)

    app = FastAPI()
    app.include_router(make_router({}, store=store, search_products=record_search,
                                   preview_transport=httpx.MockTransport(unexpected_preview)))
    with TestClient(app) as client:
        scope = {'track_id': WUGONGSHAN_AOI_ID}
        area = client.post(PREFIX + '/aoi', json=scope).json()
        query = {**scope, 'aoi_id': area['aoi_id'], 'start': '2026-10-08', 'end': '2026-10-12',
                 'max_cloud': 20, 'min_coverage': 99.9}
        plan = client.post(PREFIX + '/search-plan', json=query).json()
        assert plan['end_utc_exclusive'] == '2026-10-13T00:00:00Z'
        assert client.post(PREFIX + '/search', json=query).status_code == 403
        granted = {**query, 'plan_id': plan['plan_id'], 'authorized': True}
        for changed in ({'max_cloud': 30}, {'end': '2026-10-13'}, {'include_preview': True}):
            assert client.post(PREFIX + '/search', json={**granted, **changed}).status_code == 409
        assert not calls
        found = client.post(PREFIX + '/search', json=granted).json()
        assert client.post(PREFIX + '/search', json=granted).status_code == 409
        assert calls == ['catalogue'] and found['products'][0]['catalogue_coverage_pct'] == pytest.approx(100)
        assert client.get(PREFIX + f"/preview/{found['search_id']}/{PRODUCT_ID}").status_code == 403
        selection = {'search_id': found['search_id'], 'ids': [PRODUCT_ID]}
        quote = client.post(PREFIX + '/download-plan', json=selection).json()
        assert client.post(PREFIX + '/jobs/download', json=selection).status_code == 403
        assert client.post(PREFIX + '/jobs/download', json={**selection, 'confirmed': True}).status_code == 409
        assert client.get(PREFIX + '/jobs').json() == [] and calls == ['catalogue']
        accepted = {**selection, 'confirmed': True, 'plan_id': quote['plan_id']}
        with monkeypatch.context() as isolated:
            isolated.setenv('HIKINGGIS_SENTINEL_RESERVE_MIB', '2048')
            assert client.post(PREFIX + '/jobs/download', json=accepted).status_code == 409
        assert calls == ['catalogue']
        response = client.post(PREFIX + '/jobs/download', json=accepted)
        assert response.status_code == 202
        job = job_result(store, response.json()['id'])
        assert job['status'] == 'verified', job
        assert client.post(PREFIX + '/jobs/download', json=accepted).status_code == 409
        assert calls == ['catalogue', 'download']
        _, verified = store.raw(job['products'][0], verify=True)
        assert set(verified['safe']['band_readability']) == {'B04', 'B03', 'B02', 'SCL'}
    store.pool.shutdown()


def test_wugongshan_refuses_wrong_safe_identity_even_with_valid_crc(tmp_path):
    payload, row = wugongshan_sample()
    expected = {'name': row['Name'].replace('S2B_', 'S2A_'), 'tile': 'T50RKR', 'baseline': '0511',
                'acquired': row['ContentDate']['Start']}
    with ZipFile(BytesIO(payload)) as archive:
        assert archive.testzip() is None
        with pytest.raises(ValueError, match='目录不符'):
            verify_safe_archive(archive, lambda: None, product=expected, stage=tmp_path)


def setup_fixture(root, *, download=None, rows=None, archive=None):
    payload = safe_zip() if archive is None else archive
    records = rows if rows is not None else [product_row(payload)]

    def remote(request):
        if request.url.path.endswith('/Products'):
            assert 'S2MSI2A' in request.url.params['$filter']
            assert 'SRID=4326' in request.url.params['$filter']
            assert 'test' not in request.url.params['$filter']
            return httpx.Response(200, json={'value': records})
        if '/Assets(' in request.url.path:
            return httpx.Response(200, content=QUICKLOOK, headers={'Content-Type': 'image/png'})
        assert request.headers['authorization'] == 'Bearer test-only'
        if download is not None:
            return download(request, payload)
        return httpx.Response(200, stream=httpx.ByteStream(payload), headers={'Content-Length': str(len(payload))})

    transport = httpx.MockTransport(remote)
    store = Store(root, transport=transport)
    return store, partial(search, transport=transport), transport


def job_result(store, job_id):
    deadline = monotonic() + 12
    while job_id in store.running and monotonic() < deadline:
        sleep(.025)
    assert job_id not in store.running
    return store.job(job_id)


def test_aoi_metre_buffer_disjoint_segments_and_antimeridian():
    track = {'segments': [TRACK['segments'][0], [{'lon': 3.1, 'lat': .002}], []]}
    data = route_aoi(track, 250)
    geometry = shape(data['geometry'])
    assert len(geometry.geoms) == 2
    assert 490_000 < data['area_m2'] < 520_000
    assert len(data['external_bounds']) == 2
    dateline = {'segments': [[{'lon': 179.999, 'lat': 5}, {'lon': -179.999, 'lat': 5}]]}
    crossing = route_aoi(dateline, 250)
    assert len(crossing['external_bounds']) == 2
    assert all(x2 - x1 <= .02001 for x1, _, x2, _ in crossing['external_bounds'])
    with pytest.raises(ValueError):
        route_aoi({'segments': [[]]}, 1000)


@pytest.mark.parametrize('status,code', [(401, 'CDSE_AUTH'), (403, 'CDSE_FORBIDDEN'), (404, 'CDSE_MISSING'),
                                         (429, 'CDSE_RATE_LIMIT'), (503, 'CDSE_UPSTREAM')])
def test_provider_statuses_are_not_empty_results(status, code):
    with pytest.raises(HTTPException) as error:
        search(route_aoi(TRACK, 100), date(2025, 1, 1), date(2025, 2, 1), 100, 0,
               transport=httpx.MockTransport(lambda _: httpx.Response(status)))
    assert error.value.detail['code'] == code


def test_catalogue_network_error_is_distinct_from_empty_results():
    def broken(request):
        raise httpx.ConnectError('simulated offline connection', request=request)

    with pytest.raises(HTTPException) as error:
        search(route_aoi(TRACK, 100), date(2025, 1, 1), date(2025, 2, 1), 100, 0,
               transport=httpx.MockTransport(broken))
    assert error.value.detail['code'] == 'CDSE_NETWORK'


def test_search_cloud_date_and_spatial_filter():
    rows = [product_row(b'foo', bounds=(2.99, -.1, 3.001, .1)),
            product_row(b'bar', identifier=str(UUID(int=18)), cloud=98),
            product_row(b'baz', identifier=str(UUID(int=99)), bounds=(4, 0, 5, 1))]
    wrong_date = product_row(b'foo', identifier=str(UUID(int=44)))
    wrong_date['ContentDate']['Start'] = '2025-02-15T00:00:00Z'
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={'value': [*rows, wrong_date]}))
    items, truncated, _ = search(route_aoi(TRACK, 100), date(2025, 1, 1), date(2025, 1, 31), 50, 20,
                                 transport=transport)
    assert not truncated and len(items) == 1
    assert 45 < items[0]['coverage_pct'] < 55
    assert items[0]['cloud_pct'] is None and items[0]['local_cloud_pct'] is None


def test_scope_confirmation_download_process_and_manifest(monkeypatch, tmp_path):
    monkeypatch.delenv('HIKINGGIS_CDSE_ACCESS_TOKEN', raising=False)
    store, provider, transport = setup_fixture(tmp_path)
    app = FastAPI()
    app.include_router(make_router({'test': TRACK}, store=store, search_products=provider, preview_transport=transport))
    with TestClient(app) as client:
        area = client.post(PREFIX + '/aoi', json=AOI_BODY).json()
        query = {**AOI_BODY, **DATE, 'aoi_id': area['aoi_id']}
        assert client.post(PREFIX + '/search', json=query).status_code == 403
        assert client.post(PREFIX + '/search', json={**query, 'authorized': True, 'buffer_m': 125}).status_code == 409
        assert client.post(PREFIX + '/aoi', json={**AOI_BODY, 'track_id': 'missing'}).status_code == 404
        search_id = client.post(PREFIX + '/search', json={**query, 'authorized': True}).json()['search_id']
        selection = {'search_id': search_id, 'ids': [PRODUCT_ID], 'confirmed': True}
        assert client.get(PREFIX + f'/preview/{search_id}/{PRODUCT_ID}').headers['content-type'] == 'image/png'
        assert client.post(PREFIX + '/coverage', json=selection).json()['coverage_pct'] == pytest.approx(100)
        assert client.get(PREFIX + '/status').json()['download_configured'] is False
        assert client.post(PREFIX + '/jobs/download', json=selection).status_code == 503
        monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'test-only')
        download = client.post(PREFIX + '/jobs/download', json=selection)
        assert download.status_code == 202
        source = job_result(store, download.json()['id'])
        assert source['status'] == 'verified', source
        assert source['bytes_done'] == source['bytes_total']
        processing = client.post(PREFIX + f"/jobs/{source['id']}/process", json={'mask_scl': True})
        assert processing.status_code == 202
        result = job_result(store, processing.json()['id'])
        assert result['status'] == 'succeeded', result
        library = client.get(PREFIX + '/library').json()
        product = library['products'][0]
        assert product['crs'] == 'EPSG:4326' and product['track_id'] == 'test'
        assert product['sources'][0]['sha256'] == library['originals'][0]['sha256']
        assert product['sources'][0]['safe']['crc_verified_members'] == 7
        assert product['sources'][0]['safe']['scl_available'] is True
        assert product['sources'][0]['transfer']['http_status'] == 200
        assert product['processing_versions']['gdal']
        assert product['parameters']['mask_scl'] is True
        png = client.get(product['image_url'])
        assert png.status_code == 200
        with MemoryFile(png.content) as memory, memory.open() as ds:
            rgba = ds.read()
            assert (rgba[3] == 255).any() and (rgba[3] == 0).any()
            assert (rgba[2, rgba[3] == 255] == 0).any()
        output = tmp_path / product['local_directory'] / 'display.png'
        output.write_bytes(b'corrupt')
        assert client.get(product['image_url']).status_code == 409
        assert (tmp_path / library['originals'][0]['path']).is_file()
    store.pool.shutdown()


def test_zip_traversal_is_rejected():
    with ZipFile(BytesIO(safe_zip('../outside.jp2'))) as archive, pytest.raises(ValueError, match='不安全'):
        safe_members(archive)


def test_invalid_safe_xml_and_auxiliary_crc_are_rejected():
    from zipfile import BadZipFile

    with ZipFile(BytesIO(safe_zip(metadata='<WrongLevel/>'))) as archive:
        with pytest.raises(ValueError, match='类型不符'):
            verify_safe_archive(archive, lambda: None)
    # This uncompressed member is outside the RGB/SCL set and must still pass CRC.
    broken = safe_zip().replace(b'synthetic-quality-data', b'synthetic-QUALITY-data')
    with ZipFile(BytesIO(broken)) as archive:
        with pytest.raises(BadZipFile, match='CRC'):
            verify_safe_archive(archive, lambda: None)


def test_multi_scene_union(tmp_path):
    archive = b'synthetic metadata only'
    rows = [product_row(archive, bounds=(2.99, -.01, 3.001, .02)),
            product_row(archive, identifier=str(UUID(int=18)), bounds=(3.001, -.01, 3.02, .02))]
    store, provider, _ = setup_fixture(tmp_path, rows=rows)
    app = FastAPI()
    app.include_router(make_router({'test': TRACK}, store=store, search_products=provider))
    with TestClient(app) as client:
        aoi = client.post(PREFIX + '/aoi', json=AOI_BODY).json()
        result = client.post(PREFIX + '/search', json={**AOI_BODY, **DATE, 'aoi_id': aoi['aoi_id'],
                                                      'authorized': True}).json()
        assert len(result['products']) == 2
        assert all(45 < p['coverage_pct'] < 55 for p in result['products'])
        union = client.post(PREFIX + '/coverage', json={'search_id': result['search_id'],
                                                           'ids': [p['id'] for p in result['products']]}).json()
        assert union['coverage_pct'] == pytest.approx(100)
    store.pool.shutdown()


def test_mosaic_uses_compatible_verified_sources(monkeypatch, tmp_path):
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'test-only')
    archive = safe_zip()
    rows = [product_row(archive, cloud=12), product_row(archive, identifier=str(UUID(int=18)), cloud=3)]
    store, provider, _ = setup_fixture(tmp_path, rows=rows, archive=archive)
    aoi = route_aoi(TRACK, 120)
    items, _, _ = provider(aoi, date(2025, 1, 1), date(2025, 1, 31), 100, 0)
    try:
        download = store.schedule('download', items, aoi, 'test')
        assert job_result(store, download['id'])['status'] == 'verified'
        processing = store.schedule('process', items, aoi, 'test', mask_clouds=True)
        assert job_result(store, processing['id'])['status'] == 'succeeded'
        product = store.library()['products'][0]
        assert [row['product']['id'] for row in product['sources']] == [items[1]['id'], items[0]['id']]
        assert product['source_processing'][0]['selected_pixels'] > 0
        assert product['source_processing'][1]['selected_pixels'] == 0
        different_day = {**items[0], 'acquired': '2025-01-16T02:00:00+00:00'}
        job = store.schedule('process', [different_day, items[1]], aoi, 'test')
        assert job_result(store, job['id'])['status'] == 'failed'
        assert len(store.library()['products']) == 1
    finally:
        store.pool.shutdown()


def test_restart_marks_orphaned_jobs_interrupted(tmp_path):
    store = Store(tmp_path)
    job_id = '9' * 32
    path = store.job_path(job_id)
    path.parent.mkdir()
    atomic_json(path, {'id': job_id, 'status': 'downloading', 'created': '2025-01-01T00:00:00Z',
                       'bytes_done': 1024, 'cancel_requested': False})
    recovered = store.list_jobs()[0]
    assert recovered['status'] == 'interrupted'
    assert recovered['bytes_done'] == 1024
    assert store.job(job_id)['status'] == 'interrupted'
    store.pool.shutdown()


@pytest.mark.parametrize('mode', ['cancel', 'interrupt', 'checksum'])
def test_failed_stream_never_publishes_zip(monkeypatch, tmp_path, mode):
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'test-only')
    entered, release = Event(), Event()

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            entered.set()
            assert release.wait(5)
            raise httpx.ReadError('synthetic interruption')
            yield b''

    def download(_, payload):
        if mode == 'checksum':
            return httpx.Response(200, stream=httpx.ByteStream(b'x' * len(payload)))
        return httpx.Response(200, stream=Stream())

    store, provider, _ = setup_fixture(tmp_path, download=download)
    aoi = route_aoi(TRACK, 120)
    items, _, _ = provider(aoi, date(2025, 1, 1), date(2025, 1, 31), 100, 0)
    try:
        result = store.schedule('download', items, aoi, 'test')
        if mode != 'checksum':
            assert entered.wait(5)
            if mode == 'cancel':
                store.cancel(result['id'])
            release.set()
        job = job_result(store, result['id'])
        assert job['status'] == ('cancelled' if mode == 'cancel' else 'failed')
        assert not (tmp_path / 'raw').exists()
        assert not list((tmp_path / '.staging').iterdir())
    finally:
        release.set()
        store.pool.shutdown()
