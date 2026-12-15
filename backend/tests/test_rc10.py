import json
from hashlib import sha256
from os import environ
from pathlib import Path

import httpx
import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from rasterio.transform import from_origin, from_bounds
from rasterio.warp import transform_bounds
from app import main
from app.aligned_imagery import warp_rgba
from app.sentinel_jobs import Store


requires_local_scene = pytest.mark.skipif(
    environ.get('HIKINGGIS_TEST_LOCAL_SCENE') != '1',
    reason='requires the separately provisioned RC10/RC11 local geospatial fixture',
)


@pytest.mark.parametrize("case", ["control", "offset", "partial", "empty", "projected"])
def test_warp(tmp_path, case):
    path=tmp_path/'test.tif'
    t=from_origin(120,32,.001,.001)
    with rasterio.open(path,"w",driver="GTiff",crs="EPSG:4326",transform=t,width=8,height=8,count=1,dtype="float32",nodata=-9999) as dst:
        a=np.ones((8,8),dtype='float32')
        a[2,3]=-9999
        dst.write(a,1)
    src=np.full((4,16,16),255,dtype='uint8')
    src[0]=np.arange(16)*10
    src[1]=np.arange(16)[:,None]*10
    src[3,8:10,8:10]=0
    dx=dict(control=0,offset=.00023,partial=.004,empty=.05,projected=0)[case]
    crs='EPSG:3857' if case=='projected' else 'EPSG:4326'
    with rasterio.open(path) as dem:
        aff=from_bounds(*transform_bounds('EPSG:4326',crs,120+dx,31.992,120.008+dx,32),16,16)
        out,n=warp_rgba(src,aff,crs,dem)
    assert n==63 and out.shape==(4,8,8)
    assert out[3,2,3]==0
    if case=='empty':
        assert not out.any()
    elif case=='partial':
        assert not out[:,:,:4].any() and out[3,:,4:].all()
    else:
        assert out[3,4,4]==0
        assert out[3,0,:].all() and out[3,-1,:].all() and out[3,:,0].all() and out[3,:,-1].all()
        assert abs(int(out[0,3,3])-(60 if dx else 65))<=2
        assert out[0,0,0]<12 and out[1,0,0]<12 and out[0,-1,-1]>135 and out[1,-1,-1]>135


@requires_local_scene
def test_readonly_alignment_and_api(tmp_path,monkeypatch):
    monkeypatch.setattr(main,'DERIVATIVES',tmp_path)
    client=TestClient(main.app)
    product=client.get('/api/sentinel/library').json()['products'][0]
    db=main.catalog_api._connection(read_only=True)
    dem=main.list_datasets(db)[0]
    db.close()
    base=main.catalog_api.PROJECT_ROOT
    files=[base/dem['relative_path'],base/product['relative_path']/'source.tif']
    before=[sha256(p.read_bytes()).hexdigest() for p in files]
    for source in [product['id'],'legacy']:
        resp=client.post('/api/imagery/aligned/'+dem['dataset_id']+'/'+source)
        assert resp.status_code==200
        info=resp.json()
        assert 0<info['coverage_pct']<100
        key=Path(info['image_url']).stem
        assert client.get(info['image_url']).status_code==200
        with rasterio.open(files[0]) as a, rasterio.open(tmp_path/(key+'.tif')) as b:
            assert (a.bounds,a.crs,a.transform,a.shape)==(b.bounds,b.crs,b.transform,b.shape)
            assert np.count_nonzero(b.read(4))==info['intersection_pixels']
        assert json.loads((tmp_path/(key+'.json')).read_bytes())['dem_sha256']==before[0]
    assert before==[sha256(p.read_bytes()).hexdigest() for p in files]
    assert client.get('/api/imagery/aligned/bad.png').status_code==404
    inspect=client.post('/api/sentinel/library/inspect',content=files[1].read_bytes())
    assert inspect.status_code==200 and inspect.json()['crs']=='EPSG:4326'
    assert client.post('/api/sentinel/search',json=dict(track_id='qa',aoi_id='x',start='2026-01-01',end='2026-01-05')).status_code==403
    assert client.post('/api/sentinel/jobs/download',json=dict(search_id='x',ids=['qa'])).status_code==403
    assert client.get('/api/sentinel/status').json()['download_configured'] is False


def test_verified_download_chains_process(tmp_path,monkeypatch):
    from types import SimpleNamespace
    import time
    store=Store(root=tmp_path,transport=httpx.MockTransport(lambda req: httpx.Response(500)),auth=SimpleNamespace(status=lambda:dict(state='authenticated')))
    monkeypatch.setattr(store,'download',lambda *a:dict(size_bytes=7))
    monkeypatch.setattr(store,'process',lambda job,stage: store.update(job['id'],status='succeeded',output_id='simulated'))
    job=store.schedule('download',[dict(id='sample',size_bytes=7)],dict(aoi_id='qa'),'synthetic',auto_process=True,mask_clouds=True)
    for _ in range(200):
        if not store.running: break
        time.sleep(.02)
    parent=store.job(job['id'])
    assert parent['status']=='verified'
    child=store.job(parent['process_id'])
    assert child['status']=='succeeded' and child['mask_scl']


def test_authorized_synthetic_chain(tmp_path,monkeypatch):
    """Stub catalogue, archive transfer and spectral reader. Exercise actual workbench from AOI to index."""
    import time
    from types import SimpleNamespace
    from zipfile import ZipFile
    from fastapi import FastAPI
    from app.catalog.store import create_catalog
    from app.catalog.imagery import ImageryCatalog
    from app.sentinel_api import make_router
    from app.sentinel_processing import process_rgb

    catalogue=tmp_path/'qa.gpkg'
    create_catalog(catalogue)
    index=ImageryCatalog(tmp_path,catalogue)
    def band(path,grid,*args,spectral):
        w,h,_=grid
        yy,xx=np.mgrid[:h,:w]
        values=(xx+yy+50).astype('uint16') if spectral else np.where(xx<w//2,9,4).astype('uint8')
        return values,np.ones_like(values,dtype=bool),'EPSG:4326',0
    def processor(*a,**kw):
        return process_rgb(*a,**kw,read_band=band)
    store=Store(root=tmp_path/'data/remote_sensing/sentinel-l2a',processor=processor,
                transport=httpx.MockTransport(lambda r: httpx.Response(500)),
                auth=SimpleNamespace(status=lambda:dict(state='authenticated')))
    def synthetic(product,*args):
        folder=store.root/'raw'/product['id']
        folder.mkdir(parents=True)
        path=folder/'product.zip'
        with ZipFile(path,'w') as z:
            z.writestr('test.SAFE/MTD_MSIL2A.xml','<test/>')
            for key,size in [('B02',10),('B03',10),('B04',10),('SCL',20)]:
                z.writestr(f'test.SAFE/GRANULE/tile/IMG_DATA/R{size}m/test_{key}_{size}m.jp2',b'simulated')
        meta=dict(size_bytes=path.stat().st_size,sha256=sha256(path.read_bytes()).hexdigest(),
                  product=product,downloaded='2026-12-14')
        (folder/'manifest.json').write_text(json.dumps(meta))
        return meta
    monkeypatch.setattr(store,'download',synthetic)
    calls=[]
    def search(area,*args):
        calls.append(True)
        return [dict(id='mock',cloud_pct=20,acquired='2026-12-01',platform='fixture',baseline='qa',
                     online=True,size_bytes=4096,footprint=area['geometry'])],False,0
    routes={'qa':dict(segments=[[dict(lon=120,lat=32),dict(lon=120.01,lat=32.01)]])}
    app=FastAPI()
    app.include_router(make_router(routes,store=store,imagery=index,search_products=search))
    client=TestClient(app)
    def send(path,**kw):
        return client.post('/api/sentinel/'+path,json=kw)
    area=send('aoi',track_id='qa').json()
    query=dict(track_id='qa',aoi_id=area['aoi_id'],start='2026-10-01',end='2026-12-14')
    assert send('search',**query).status_code==403 and not calls
    found=send('search',**query,authorized=True).json()
    selection=dict(search_id=found['search_id'],ids=['mock'])
    assert send('download-plan',**selection).json()['required_bytes']==4096
    assert send('jobs/download',**selection).status_code==403
    result=send('jobs/download',**selection,confirmed=True,auto_process=True,mask_scl=True)
    assert result.status_code==202,result.text
    for _ in range(250):
        if not store.running: break
        time.sleep(.02)
    assert {job['status'] for job in store.list_jobs()}=={'verified','succeeded'},store.list_jobs()
    lib=client.get('/api/sentinel/library').json()
    assert len(lib['originals'])==1 and len(lib['products'])==1
    product=lib['products'][0]
    assert 0<product['valid_pct']<100 and product['parameters']['mask_scl']
    assert product['availability']=='ready' and client.get(product['image_url']).status_code==200


@requires_local_scene
def test_projected_template_and_changed_dem(tmp_path):
    from app.aligned_imagery import derive
    index=main.catalog_api.imagery_catalog()
    product=index.list()[0]
    bounds=product['bounds']
    target=transform_bounds('EPSG:4326','EPSG:3857',*(bounds[k] for k in ('west','south','east','north')))
    path=tmp_path/'dem.tif'
    outputs=set()
    for dx in [0,200]:
        t=from_bounds(target[0]+dx,target[1],target[2]+dx,target[3],80,60)
        with rasterio.open(path,'w',driver='GTiff',crs='EPSG:3857',transform=t,
                           width=80,height=60,count=1,dtype='float32') as dem:
            dem.write(np.ones((60,80),dtype='float32'),1)
        info=derive(index,product['id'],dict(dataset_id='qa',sha256=sha256(path.read_bytes()).hexdigest()),path,tmp_path)
        assert info['crs']=='EPSG:3857' and info['display_crs']=='EPSG:4326'
        outputs.add(info['image_url'])
        with rasterio.open(tmp_path/(Path(info['image_url']).stem+'.tif')) as tif:
            assert tif.transform==t and tif.crs.to_epsg()==3857 and tif.shape==(60,80)
    assert len(outputs)==2
