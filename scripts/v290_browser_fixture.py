"""Loopback-only Sentinel browser fixture. Outbound requests are fully mocked."""
import os
from pathlib import Path
import sys
from uuid import UUID, uuid4

import uvicorn
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/tests'))

from app.main import app, tracks  # noqa: E402
from app.sentinel_api import make_router  # noqa: E402
from test_sentinel_workbench import product_row, safe_zip, setup_fixture  # noqa: E402

version = 'v291' if '--v291' in sys.argv[1:] else 'v290'
data = Path(os.environ.get('HIKINGGIS_BROWSER_FIXTURE_ROOT', ROOT / f'backend/storage/{version}-browser-fixture'))
data.mkdir(parents=True, exist_ok=True)
track = data / 'synthetic.gpx'
track.write_text(
    '<gpx version="1.1" creator="HikingGIS test"><trk><name>合成测试路线</name><trkseg>'
    '<trkpt lat="0.002" lon="3.000"><ele>15</ele></trkpt>'
    '<trkpt lat="0.002" lon="3.002"><ele>18</ele></trkpt>'
    '</trkseg></trk></gpx>', encoding='utf-8')

# The token and confirmed requests exist only in this process and are never sent online.
os.environ['HIKINGGIS_CDSE_ACCESS_TOKEN'] = 'test-only'
archive = safe_zip()
rows = [product_row(archive, cloud=2, bounds=(2.99, -.01, 3.001, .02)),
        product_row(archive, identifier=str(UUID(int=18)), bounds=(3.001, -.01, 3.02, .02))]
store, provider, transport = setup_fixture(data / uuid4().hex, rows=rows, archive=archive)
app.router.routes[:] = [r for r in app.router.routes if not getattr(r, 'path', '').startswith('/api/sentinel')]
app.include_router(make_router(tracks, store=store, search_products=provider, preview_transport=transport))
app.add_middleware(CORSMiddleware, allow_origins=['http://127.0.0.1:5198'],
                   allow_methods=['GET', 'POST'], allow_headers=['*'])

if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8030)
