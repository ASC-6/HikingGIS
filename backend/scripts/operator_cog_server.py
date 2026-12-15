"""Explicit loopback operator startup; normal HikingGIS startup never activates this."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


def configured_application(*, root, grant, digest, state, bbox, frontend_port, backend_port):
    from app import main
    from app.catalog.api import CATALOG_PATH, PROJECT_ROOT
    from app.catalog.imagery import ImageryCatalog, S2_L2A_RGB_V1
    from app.cog_entry import CogEntry, QualifiedBand
    from app.cog_https import OperatorGrant, _unique
    from app.cog_triplet import publish_triplet, render_sentinel_l2a
    from app.local_geotiff import LocalImagerySource
    from app.sentinel_api import make_router
    from app.sentinel_jobs import ROOT, Store
    import rasterio
    from rasterio.enums import ColorInterp
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds

    if root.resolve() != PROJECT_ROOT.resolve() or CATALOG_PATH.resolve() != (root/'data/catalog/hikinggis.gpkg').resolve():
        raise ValueError('operator runtime does not match isolated application')
    if not state.is_file() or state.is_symlink() or state.resolve() != state or not CATALOG_PATH.is_file():
        raise ValueError('a provisioned authorization state and GeoPackage v3 are required')
    if grant.is_symlink() or grant.resolve() != grant:
        raise ValueError('grant must be a local regular path without redirection')
    with grant.open('rb') as inp:
        raw = inp.read(8193)
    if len(raw) > 8192 or sha256(raw).hexdigest() != digest:
        raise ValueError('operator grant digest mismatch')
    plan = json.loads(raw, object_pairs_hook=_unique)
    selected = tuple(QualifiedBand(**a) for a in plan['assets'])
    if any(a.item_id != plan['item_id'] for a in selected):
        raise ValueError('operator item mismatch')
    left, bottom, right, top = bbox
    if (not all(math.isfinite(x) for x in bbox) or not -180 <= left < right <= 180
            or not -89 <= bottom < top <= 89 or right-left > .5 or top-bottom > .5):
        raise ValueError('local render crop must be a small valid WGS84 bounding box')
    store = Store(ROOT)
    index = ImageryCatalog(PROJECT_ROOT, CATALOG_PATH, ROOT / 'products')
    def publish(*, item_id, assets):
        # The original verified staging files in the shared ledger are not altered.
        stage = assets['B04'].path.parent
        with rasterio.open(assets['B04'].path, driver='GTiff') as first:
            west, south, east, north = transform_bounds(first.crs, 'EPSG:4326', *first.bounds)
        if not (west <= left < right <= east and south <= bottom < top <= north):
            raise ValueError('authorized local crop outside original bounding box')
        # At most 800×800; reshaping deliberately limited for local rendering budget.
        shape = (800, 800)
        transform = from_bounds(*bbox, *shape[::-1])
        day = datetime.strptime(item_id.split('_')[2], '%Y%m%dT%H%M%S').date()
        source = LocalImagerySource(
            source='Element 84 Earth Search / Copernicus Sentinel-2',
            source_id=item_id,
            source_reference=f'Earth Search Sentinel-2 C1 L2A: {item_id}',
            acquired_on=day,
            archived_on=datetime.now(timezone.utc).date(),
            license='Copernicus Sentinel data legal notice',
            attribution=f'Contains modified Copernicus Sentinel data ({day.year}); COGs by Element 84.',
            bands=('B04 red', 'B03 green', 'B02 blue'),
            sample_type='rendered_rgb',
        )
        with TemporaryDirectory(prefix='cog-rgb-', dir=stage.parent) as scratch:
            derived=Path(scratch)
            (derived/'originals').mkdir()
            for key,a in assets.items():
                os.link(a.path,derived/'originals'/(key+'.tif'))
            rgb=render_sentinel_l2a(derived,shape,transform)
            if not rgb.any():
                raise ValueError('render crop has no valid common pixels')
            out=derived/'derived-rgb.tif'
            with rasterio.open(out, 'w', driver='GTiff', count=3, width=shape[1], height=shape[0],
                               dtype='uint8', nodata=0, crs='EPSG:4326', transform=transform) as dst:
                dst.write(rgb)
                dst.colorinterp=(ColorInterp.red,ColorInterp.green,ColorInterp.blue)
            with out.open('rb') as rendered:
                source=source.model_copy(update={'source_sha256':sha256(rendered.read()).hexdigest()})
            return publish_triplet(store,index,item_id=item_id,assets=assets,rgb=out,
                                   source=source,radiometric_profile=S2_L2A_RGB_V1)

    entry = CogEntry(store, catalogue=[selected], operator_grant=OperatorGrant(grant,digest,state), publish=publish)
    app=main.app
    app.router.routes[:]=[route for route in app.router.routes if not getattr(route,'path','').startswith('/api/sentinel/')]
    # Don't pass an alternate store/root from the browser. New wrappers are per process only.
    app.include_router(make_router(main.tracks,store=store,imagery=index,cog_entry=entry))
    for mw in app.user_middleware:
        if mw.cls.__name__ == 'CORSMiddleware':
            mw.kwargs['allow_origins'] = [f'http://127.0.0.1:{frontend_port}']
    from fastapi import Request
    from fastapi.responses import JSONResponse

    @app.middleware('http')
    async def protect_local_approval(request: Request, call_next):
        if request.url.path.startswith('/api/sentinel/earth-search/cog/'):
            if request.headers.get('host') != f'127.0.0.1:{backend_port}':
                return JSONResponse(status_code=403,content={'detail': 'Local address required'})
            if request.method == 'POST' and request.headers.get('origin') != f'http://127.0.0.1:{frontend_port}':
                return JSONResponse(status_code=403,content={'detail': 'Local operator UI required'})
        return await call_next(request)

    return app


def main():
    p=ArgumentParser()
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--grant',type=Path,required=True)
    p.add_argument('--grant-sha256',required=True)
    p.add_argument('--state',type=Path,required=True)
    p.add_argument('--crop',type=float,nargs=4,required=True)
    p.add_argument('--port',type=int,required=True)
    p.add_argument('--frontend-port',type=int,required=True)
    p.add_argument('--preflight-only',action='store_true')
    a=p.parse_args()
    if not 1024<=a.port<=65535 or not 1024<=a.frontend_port<=65535 or a.port==a.frontend_port:
        p.error('invalid isolated loopback ports')
    os.environ['PROJ_NETWORK']='OFF'
    os.environ['GDAL_PAM_ENABLED']='NO'
    app=configured_application(root=a.root.resolve(),grant=a.grant.absolute(),digest=a.grant_sha256,
                               state=a.state.absolute(),bbox=a.crop,frontend_port=a.frontend_port,backend_port=a.port)
    if a.preflight_only:
        print('operator application configured without binding a port or consuming the grant')
        return
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=a.port,access_log=False,proxy_headers=False)


if __name__=='__main__':
    main()
