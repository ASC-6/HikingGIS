"""Loopback V2.11 browser fixture, with real local DPAPI and no outbound CDSE traffic."""
from functools import partial
import os
from pathlib import Path
import sys
from time import sleep

import httpx
from pyproj import Transformer
import uvicorn
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/tests'))

from app.main import app, tracks  # noqa: E402
from app.sentinel_api import make_router  # noqa: E402
from app.sentinel_auth import TokenService, WindowsVault  # noqa: E402
from app.sentinel_catalog import WUGONGSHAN_QUERY_BOUNDS, search  # noqa: E402
from app.sentinel_jobs import Store  # noqa: E402
from test_sentinel_workbench import QUICKLOOK, product_row, safe_zip, wugongshan_sample  # noqa: E402

data = Path(os.environ['HIKINGGIS_V211_FIXTURE_ROOT'])
data.mkdir(parents=True, exist_ok=True)
vault = WindowsVault(data / 'fixture.dpapi')
os.environ.pop('HIKINGGIS_CDSE_ACCESS_TOKEN', None)
wugongshan = os.environ.get('HIKINGGIS_V212_FIXTURE') == '1'
if wugongshan:
    archive, row = wugongshan_sample()
    region = WUGONGSHAN_QUERY_BOUNDS
else:
    x, y = Transformer.from_crs(4326, 32632, always_xy=True).transform(11.592, 48.154)
    archive = safe_zip(crs='EPSG:32632', origin=(round(x - 320), round(y + 320)))
    row = product_row(archive, cloud=4, bounds=(11.57, 48.13, 11.62, 48.17))
    region = (11.58, 48.14, 11.61, 48.16)


class FixtureStream(httpx.SyncByteStream):
    def __iter__(self):
        sleep(2.5)
        yield archive


def remote(request):
    path = request.url.path
    if path.endswith('/token'):
        sleep(2.7)
        return httpx.Response(200, json={'access_token': 'only-local-browser-fixture-access', 'expires_in': 360,
                                         'refresh_token': 'only-local-browser-fixture-renewed',
                                         'refresh_expires_in': 7200})
    if path.endswith('/userinfo'):
        return httpx.Response(200, json={'sub': 'synthetic'})
    if path.endswith('/Products'):
        expected = ('SRID=4326', 'S2MSI2A', *map(str, region))
        assert all(value in request.url.params['$filter'] for value in expected)
        return httpx.Response(200, json={'value': [row]})
    if '/Assets(' in path:
        return httpx.Response(200, content=QUICKLOOK, headers={'Content-Type': 'image/png'})
    assert request.headers['authorization'] == 'Bearer only-local-browser-fixture-access'
    return httpx.Response(200, stream=FixtureStream(), headers={'Content-Length': str(len(archive))})


transport = httpx.MockTransport(remote)
store = Store(data, transport=transport, auth=TokenService(vault, transport=transport))
app.router.routes[:] = [route for route in app.router.routes if not getattr(route, 'path', '').startswith('/api/sentinel')]
app.include_router(make_router(tracks, store=store, search_products=partial(search, transport=transport),
                               preview_transport=transport))
app.add_middleware(CORSMiddleware, allow_origins=['http://127.0.0.1:5199'],
                   allow_methods=['GET', 'POST'], allow_headers=['*'])


@app.post('/__fixture__/configure')
def configure():
    with vault.transaction():
        vault.write('only-local-browser-fixture-initial')
    return {'configured': True}


if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8029)
