from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from app.imagery_layer import router as imagery
from app.sentinel_api import make_router
from app.sentinel_catalog import PUBLIC_AOI_ID
from app.sentinel_jobs import Store
from scripts.earth_search_g4_live_probe import launch
from scripts.earth_search_g4_probe import ProbeError
from test_earth_search_g4_live_probe import NOW, make_plan, make_review


def test_old_live_callback_cannot_construct_connector(tmp_path):
    plan = make_plan()
    review = make_review(plan, synthetic=False)
    with pytest.raises(ProbeError, match='BLOCKED_TRANSPORT_UNPROVEN'):
        launch(plan, review, live=True, confirm=lambda *_: True, revoked=lambda _: False,
               store=tmp_path, runtime_verified=lambda _: True, wall=lambda: NOW)
    assert not list(tmp_path.iterdir())


def test_no_remote_cdse_asset_without_authority_and_real_local_imagery_available(tmp_path):
    product_id = '00000000-0000-0000-0000-000000000009'
    item = {'id': product_id, 'quicklook_id': 'fixture-preview', 'size_bytes': 42, 'online': True}
    store = Store(tmp_path)
    app = FastAPI()
    app.include_router(make_router({}, store=store, search_products=lambda *_: ([item], False, 0)))
    app.include_router(imagery)
    with TestClient(app) as client:
        prefix = '/api/sentinel'
        initial = client.get(prefix + '/status').json()
        assert initial['download_configured'] is False
        assert initial['protected_asset_access'] == 'blocked_pending_authority'
        area = client.post(prefix + '/aoi', json={'track_id': PUBLIC_AOI_ID}).json()
        search = client.post(prefix + '/search', json={'track_id': PUBLIC_AOI_ID, 'aoi_id': area['aoi_id'],
                             'start': '2026-10-01', 'end': '2026-10-11', 'authorized': True}).json()
        assert search['products'] == [item]
        preview = client.get(prefix + f"/preview/{search['search_id']}/{product_id}")
        assert preview.status_code == 503 and preview.json()['detail']['code'] == 'ASSET_AUTHORITY_UNAVAILABLE'
        download = client.post(prefix + '/jobs/download', json={'search_id': search['search_id'],
                               'ids': [product_id], 'confirmed': True})
        assert download.status_code == 503 and download.json()['detail']['code'] == 'ASSET_AUTHORITY_UNAVAILABLE'
        response = client.get('/api/imagery/local/status')
        assert response.status_code == 200
        image = client.get('/api/imagery/local/image')
        assert image.status_code == 200 and image.content.startswith(b'\x89PNG\r\n\x1a\n')
    assert not (tmp_path / 'jobs').exists()
    with pytest.raises(HTTPException) as error:
        store.download(item, {'id': 'unused'}, tmp_path, 0)
    assert error.value.detail['code'] == 'ASSET_AUTHORITY_UNAVAILABLE'
