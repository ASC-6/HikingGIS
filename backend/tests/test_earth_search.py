from datetime import date
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest
from shapely.geometry import box, mapping

from app.earth_search import API, COLLECTION, EarthSearchAdapter, earth_search_router
from app.sentinel_catalog import WUGONGSHAN_QUERY_BOUNDS


def catalog(*extensions):
    return {'id': 'earth-search-test', 'stac_version': '1.0.0', 'links': [], 'conformsTo': list(extensions)}


QUERY = 'https://api.stacspec.org/v1.0.0/item-search#query'
FILTER = 'https://api.stacspec.org/v1.0.0/item-search#filter'
CQL2 = 'http://www.opengis.net/spec/cql2/1.0/conf/cql2-json'
TERMS = {'start': '2026-10-11', 'end': '2026-10-20'}


def collection():
    return {'id': COLLECTION, 'type': 'Collection', 'stac_version': '1.0.0', 'license': 'proprietary',
            'item_assets': {'red': {'raster:bands': [{'scale': .0001, 'offset': -.1}]}},
            'links': [{'rel': 'license', 'href': 'https://example.org/terms'}]}


def item(identifier, cloud=None):
    stamp = '2026-10-15T01:02:03Z'
    return {'type': 'Feature', 'id': identifier, 'collection': COLLECTION,
            'geometry': mapping(box(*WUGONGSHAN_QUERY_BOUNDS)),
            'properties': {'datetime': stamp, 'proj:epsg': 32650, 'eo:cloud_cover': cloud, 'platform': 'sentinel-2b'},
            'assets': {'red': {'href': 'https://example.org/b04.tif', 'roles': ['data'], 'gsd': 10},
                       'green': {'href': 'https://example.org/b03.tif?example-signed-parameter=synthetic'}}}


def harness(handler, pause=lambda _: None, local_items=None):
    app = FastAPI()
    adapter = EarthSearchAdapter(transport=httpx.MockTransport(handler), pause=pause)
    app.include_router(earth_search_router(adapter, local_items=local_items))
    return TestClient(app), adapter


def test_status_is_local_and_probe_is_anonymous(monkeypatch):
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'isolated-fixture-value')
    requests = []

    def handler(req):
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        assert not req.url.query and req.method == 'GET'
        requests.append(str(req.url))
        return httpx.Response(200, json=catalog() if str(req.url) == API else collection(),
                              headers={'Set-Cookie': 'fixture=synthetic'})

    client, _ = harness(handler)
    assert client.get('/earth-search/collection').json()['observation'] is None and not requests
    received = client.post('/earth-search/collection/check').json()
    assert received['anonymous'] and received['observation']['item_asset_keys'] == ['red']
    assert requests == [API, f'{API}/collections/{COLLECTION}']
    assert client.post('/earth-search/collection/check').json() == received and len(requests) == 2


def test_search_requires_two_confirmations_and_restricts_page_fields():
    outbound = []

    def handler(req):
        if req.method == 'GET':
            assert str(req.url) in {API, f'{API}/collections/{COLLECTION}'}
            return httpx.Response(200, json=catalog(QUERY) if str(req.url) == API else collection())
        assert not {'authorization', 'cookie', 'range'}.intersection(req.headers)
        query = json.loads(req.content)
        outbound.append(query)
        assert req.url == f'{API}/search'
        assert query['bbox'] == list(WUGONGSHAN_QUERY_BOUNDS)
        assert query['datetime'] == '2026-10-11T00:00:00Z/2026-10-20T23:59:59.999Z'
        assert query['query'] == {'eo:cloud_cover': {'lte': 20}} and query['limit'] == 20
        if 'token' in query:
            return httpx.Response(200, json={'type': 'FeatureCollection', 'features': [item('second', 4), item('first', 20), item('excluded', 71)]})
        return httpx.Response(200, json={'type': 'FeatureCollection', 'features': [item('first', 20), item('unknown'), item('bad-cloud', '5')], 'links': [
            {'rel': 'next', 'href': f'{API}/search', 'method': 'POST', 'body': {'token': 'fixture-page-two'}, 'merge': True},
        ]})

    registered = {'first'}
    client, _ = harness(handler, local_items=lambda: registered)
    terms = {'start': '2026-10-11', 'end': '2026-10-20'}
    assert client.post('/earth-search/search-plan', json={**terms, 'bbox': [1, 2, 3, 4]}).status_code == 422
    for change in ({'start': '2026-10-10'}, {'end': '2026-10-21'}, {'max_cloud': 21}, {'asset_access': True}):
        assert client.post('/earth-search/search-plan', json={**terms, **change}).status_code == 422
    prepared = client.post('/earth-search/search-plan', json=terms).json()
    assert prepared['max_items_total'] == 40 and prepared['bbox_crs'] == 'EPSG:4326'
    assert prepared['metadata_only'] and not prepared['asset_access'] and not prepared['download']
    plan = prepared['plan_id']
    for missing in ('confirm_aoi', 'confirm_dates'):
        submitted = {'plan_id': plan, 'confirm_aoi': True, 'confirm_dates': True, missing: False}
        assert client.post('/earth-search/search', json=submitted).status_code == 403
    cancelled = client.post('/earth-search/search-plan', json=terms).json()['plan_id']
    assert client.post(f'/earth-search/search/{cancelled}/cancel').json()['cancelled']
    approved = {'confirm_aoi': True, 'confirm_dates': True}
    assert client.post('/earth-search/search', json={**approved, 'plan_id': cancelled}).status_code == 409
    assert client.post('/earth-search/search', json={**approved, 'plan_id': plan, 'start': '2025-01-01'}).status_code == 422
    assert not outbound
    result = client.post('/earth-search/search', json={**approved, 'plan_id': plan}).json()
    assert result['data_nature'] == 'fixture' and len(outbound) == 2
    assert [row['item_id'] for row in result['products']] == ['second', 'first']
    assert result['counts'] == dict(received=6, qualified=2, cloud_unknown=2, excluded=1, duplicate=1, invalid=0)
    assert all(row['cloud_cover'] is None for row in result['cloud_unknown_products'])
    assert [row['already_local'] for row in result['products']] == [False, True]
    assert 'href' not in result['products'][0]['assets']['green']
    assert 'example-signed-parameter' not in json.dumps(result)
    assert result['products'][0]['assets']['red']['raster_bands'][0]['offset'] == -.1
    assert client.post('/earth-search/search', json={**approved, 'plan_id': plan}).status_code == 409
    repeated = client.post('/earth-search/search-plan', json=terms).json()['plan_id']
    registered.add('second')
    cached = client.post('/earth-search/search', json={**approved, 'plan_id': repeated}).json()
    assert cached['cached'] and all(row['already_local'] for row in cached['products'])
    assert len(outbound) == 2


@pytest.mark.parametrize('foreign', [True, False])
def test_empty_catalogue_and_untrusted_pagination_report_truncated(foreign):
    calls = []

    def handler(req):
        if req.method == 'GET':
            return httpx.Response(200, json=catalog() if str(req.url) == API else collection())
        calls.append(req)
        next_link = {'rel': 'next', 'method': 'POST', 'href': 'https://example.org/search' if foreign else f'{API}/search',
                     'body': {'token': 'another-page', 'bbox': [0, 0, 1, 1]}}
        return httpx.Response(200, json={'type': 'FeatureCollection', 'features': [], 'links': [next_link]})

    client, _ = harness(handler)
    plan = client.post('/earth-search/search-plan', json={'start': str(date(2026, 10, 11)), 'end': '2026-10-20'}).json()
    result = client.post('/earth-search/search', json={'plan_id': plan['plan_id'], 'confirm_aoi': True, 'confirm_dates': True})
    assert result.json()['products'] == [] and result.json()['truncated'] and len(calls) == 1


@pytest.mark.parametrize('status,outcome,attempts', [
    (400, 400, 1), (401, 401, 1), (403, 403, 1), (404, 404, 1), (429, 429, 1), (503, 502, 3), (None, 502, 3),
])
def test_remote_errors_are_distinct_from_empty_results(status, outcome, attempts):
    calls = []

    def handler(req):
        calls.append(req)
        if status is None:
            raise httpx.ConnectTimeout('simulated transport timeout', request=req)
        return httpx.Response(status, json={'message': 'invalid https://example.org/?token=mock-secret', 'cookie': 'secret'},
                              headers={'Retry-After': '30'})

    _, adapter = harness(handler)
    with pytest.raises(HTTPException) as failure:
        adapter.inspect_collection()
    assert failure.value.status_code == outcome and len(calls) == attempts
    assert failure.value.detail['details']['request']['status'] == status
    if status == 400:
        assert failure.value.detail['details']['request']['response'] == {'message': 'invalid [已脱敏]'}


@pytest.mark.parametrize('conformance,mode', [((QUERY, FILTER, CQL2), 'cql2-json'), ((), 'local')])
def test_dynamic_quota_and_utc_boundaries(conformance, mode):
    page_sizes, limits = [19, 20, 1], []

    def handler(req):
        if str(req.url) in {API, f'{API}/collections/{COLLECTION}'}:
            return httpx.Response(200, json=catalog(*conformance) if str(req.url) == API else collection())
        assert req.url.host == 'earth-search.aws.element84.com' and req.url.path == '/v1/search'
        index = len(limits)
        payload = json.loads(req.content) if req.method == 'POST' else dict(req.url.params)
        limits.append(int(payload['limit']))
        if mode == 'cql2-json':
            assert payload['filter-lang'] == 'cql2-json'
            assert 'eo:cloud_cover' in json.dumps(payload['filter'])
        else:
            assert 'query' not in payload and 'filter' not in payload
        features = [item(f'p{index}-{n}', 20) for n in range(page_sizes[index])]
        if index == 0:
            features[0]['properties']['datetime'] = '2026-10-11T00:00:00Z'
            features[1]['properties']['datetime'] = '2026-10-10T23:59:59.999Z'
            features[2]['properties']['datetime'] = '2026-10-20T23:59:59.999Z'
            features[3]['properties']['datetime'] = '2026-10-21T00:00:00Z'
        return httpx.Response(200, json={'type': 'FeatureCollection', 'features': features,
                                         'links': [{'rel': 'next', 'href': f'{API}/search?token=page-{index + 1}'}]})

    client, _ = harness(handler)
    plan = client.post('/earth-search/search-plan', json=TERMS).json()
    result = client.post('/earth-search/search', json={'plan_id': plan['plan_id'], 'confirm_aoi': True, 'confirm_dates': True}).json()
    assert limits == [20, 20, 1] and result['cloud_filter'] == mode
    assert [page['received_total'] for page in result['requests']] == [19, 39, 40]
    assert result['truncated_by_user_limit'] and len(result['products']) == 38
    ids = {product['item_id'] for product in result['products']}
    assert {'p0-0', 'p0-2'} <= ids and not {'p0-1', 'p0-3'}.intersection(ids)


def test_cancellation_while_fetching_stops_pagination_and_asset_routes_are_absent():
    started, cancelled = Event(), Event()

    def handler(req):
        if req.method == 'GET':
            return httpx.Response(200, json=catalog(QUERY) if str(req.url) == API else collection())
        started.set()
        assert cancelled.wait(5)
        return httpx.Response(200, json={'type': 'FeatureCollection', 'features': [item('fixture', 5)],
                                         'links': [{'rel': 'next', 'href': f'{API}/search?token=next'}]})

    client, _ = harness(handler)
    plan = client.post('/earth-search/search-plan', json=TERMS).json()['plan_id']
    payload = {'plan_id': plan, 'confirm_aoi': True, 'confirm_dates': True}
    for path in ('/earth-search/assets/probe', '/earth-search/download'):
        assert client.post(path, json=payload).status_code == 404
    with ThreadPoolExecutor() as thread:
        pending = thread.submit(client.post, '/earth-search/search', json=payload)
        try:
            assert started.wait(5)
            assert client.post(f'/earth-search/search/{plan}/cancel').json()['cancelled']
        finally:
            cancelled.set()
        assert pending.result().status_code == 409
