"""RC11 shared-grid checks on synthetic masks and the isolated local sample."""
from hashlib import sha256
from json import loads
from os import environ
from pathlib import Path

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin, from_bounds
from rasterio.warp import transform_bounds

from app import main, landcover_area
from app.aligned_imagery import warp_codes, derive_cover, derive, common_coverage, validate_template
from app.landcover import CLASSES


requires_local_scene = pytest.mark.skipif(
    environ.get('HIKINGGIS_TEST_LOCAL_SCENE') != '1',
    reason='requires the separately provisioned RC10/RC11 local geospatial fixture',
)


def write(path, data, transform, crs='EPSG:4326', nodata=0):
    with rasterio.open(path, 'w', driver='GTiff', width=data.shape[1], height=data.shape[0],
                       crs=crs, count=1, transform=transform, dtype=data.dtype, nodata=nodata) as dst:
        dst.write(data, 1)


def test_nearest_code_gaps_and_budget(tmp_path, monkeypatch):
    dem, cover = tmp_path/'dem.tif', tmp_path/'cover.tif'
    data = np.array([[10, 0, 255, 20, 95, 70], [90, 100, 30, 40, 50, 60]], dtype='uint8')
    write(cover, data, from_origin(10, 40, .01, .01))
    heights = np.full((4, 14), 800, dtype='float32')
    heights[0, 0] = -9999
    heights[2, 1] = np.nan
    write(dem, heights, from_origin(10, 40, .005, .005), nodata=-9999)
    with rasterio.open(cover) as src, rasterio.open(dem) as dst:
        codes, rgba, valid, _ = warp_codes(src, dst)
        expected = np.pad(np.kron(data, np.ones((2,2), dtype='uint8')), ((0,0),(0,2)))
        expected[0,0] = expected[2,1] = 0
        expected[expected==255] = 0
        assert np.array_equal(codes, expected)
        assert valid == 54 and not rgba[:, codes == 0].any()
        for code in np.unique(codes[codes>0]):
            color = [*bytes.fromhex(CLASSES[code][1][1:]), 255]
            assert np.all(rgba[:,codes==code].T == color)
        monkeypatch.setattr(landcover_area, '_MAX_PIXELS', 5)
        with pytest.raises(ValueError, match='预算'):
            warp_codes(src, dst)
    write(dem, heights, from_origin(13, 40, .005, .005))
    with rasterio.open(cover) as src, rasterio.open(dem) as dst:
        with pytest.raises(ValueError, match='未覆盖'):
            warp_codes(src, dst)
    with pytest.raises(ValueError, match='4096'):
        validate_template(type('Budget', (), dict(width=4097, height=2, shape=(2,4097)))())


def local():
    conn = main.catalog_api._connection(read_only=True)
    try:
        item = main.list_datasets(conn)[0]
    finally:
        conn.close()
    return item, main.catalog_api.PROJECT_ROOT/item['relative_path'], main.catalog_api.imagery_catalog()


@requires_local_scene
def test_common_grid_api_and_all_centres(tmp_path, monkeypatch):
    monkeypatch.setattr(main, 'DERIVATIVES', tmp_path)
    client = TestClient(main.app)
    item, path, index = local()
    product = index.list()[0]['id']
    source = landcover_area.WORLD_COVER
    rgb_res = client.post('/api/imagery/aligned/'+item['dataset_id']+'/'+product)
    cover_res = client.post('/api/imagery/classified/'+item['dataset_id'])
    assert rgb_res.status_code == cover_res.status_code == 200, cover_res.text[:160]
    rgb, cover = rgb_res.json(), cover_res.json()
    for name in ('crs', 'transform', 'edge_origin', 'centre_origin', 'width', 'height', 'bounds',
                 'grid_sha256', 'dem_sha256', 'valid_dem_pixels', 'display_bounds', 'display_transform'):
        assert rgb[name] == cover[name]
    assert cover['source_sha256'] == landcover_area.worldcover_metadata()['sha256']
    with (rasterio.open(path) as dem, rasterio.open(source) as src,
          rasterio.open(tmp_path/(rgb['key']+'.tif')) as img,
          rasterio.open(tmp_path/(cover['key']+'.tif')) as codes):
        for raster in (img, codes):
            assert (dem.bounds, dem.transform, dem.crs, dem.shape) == (raster.bounds, raster.transform, raster.crs, raster.shape)
        data = codes.read(1)
        assert codes.nodata == 0 and set(np.unique(data)).issubset({0, *CLASSES})
        # Independent inverse source transform at every DEM pixel centre.
        win = landcover_area._window(src, dem.bounds)
        rows, cols = np.indices(dem.shape)
        xx, yy = dem.transform * (cols + .5, rows + .5)
        cc, rr = (~src.window_transform(win)) * (xx, yy)
        ref = src.read(1, window=win, masked=True).filled(0)[np.floor(rr).astype(int), np.floor(cc).astype(int)]
        ref[~np.isin(ref, tuple(CLASSES)) | ~dem.read_masks(1).astype(bool)] = 0
        assert not np.any(ref != data), int((ref != data).sum())
        mask = (data > 0) & (img.read(4)>0)
        assert int(np.count_nonzero(data)) == cover['intersection_pixels']
        assert int(np.count_nonzero(img.read(4))) == rgb['intersection_pixels']
        url = '/api/imagery/common/'+rgb['key']+'/'+cover['key']
        common = client.get(url).json()
        assert common['shared_pixels'] == mask.sum()
        rows, cols = np.where(mask)
        assert list(common['bounds'].values()) == pytest.approx([
            dem.xy(rows.max(), cols.min(), offset='ll')[0], dem.xy(rows.max(), cols.min(), offset='ll')[1],
            dem.xy(rows.min(), cols.max(), offset='ur')[0], dem.xy(rows.min(), cols.max(), offset='ur')[1]])
        for raster, meta in [(codes,cover),(img,rgb)]:
            png = client.get(meta['image_url'])
            assert png.status_code == 200
            with MemoryFile(png.content) as mem, mem.open() as display:
                rgba = display.read()
                assert display.shape == dem.shape
                if raster == img:
                    assert np.array_equal(rgba, img.read())
                else:
                    assert np.array_equal(rgba[3] != 0, data != 0)
                    for code, (_, color) in CLASSES.items():
                        assert np.all(rgba[:3, data==code].T == list(bytes.fromhex(color[1:])))
    assert client.get('/api/imagery/common/no/no').status_code == 409
    assert client.post('/api/imagery/classified/absent').status_code == 404
    assert client.get('/api/imagery/common/'+cover['key']+'/'+rgb['key']).status_code == 409
    for ext in ('.tif','.json','.png'):
        p = tmp_path/(cover['key']+ext)
        original = p.read_bytes()
        p.write_bytes(original+b'wrong')
        if ext=='.png':
            assert client.get(cover['image_url']).status_code == 404
        else:
            assert client.get(url).status_code == 409
        p.write_bytes(original)
    assert sha256(path.read_bytes()).hexdigest() == item['sha256']


@requires_local_scene
def test_projected_and_mismatched_templates(tmp_path):
    _, _, index = local()
    product = index.list()[0]
    b = product['bounds']
    x1,y1,x2,y2 = transform_bounds('EPSG:4326','EPSG:3857',*[b[k] for k in ('west','south','east','north')])
    path = tmp_path/'dem.tif'
    cover = None
    for dx in (0, 20):
        h = np.ones((50, 68), dtype='float32')
        h[21:31, 9:19] = -9999
        write(path, h, from_bounds(x1+dx, y1, x2+dx, y2, 68, 50), 'EPSG:3857', -9999)
        dataset = dict(dataset_id='fixture', sha256=sha256(path.read_bytes()).hexdigest())
        rgb = derive(index, product['id'], dataset, path, tmp_path)
        if cover:
            with pytest.raises(ValueError, match='网格'):
                common_coverage(tmp_path, rgb['key'], cover['key'])
        cover = derive_cover(dataset, path, tmp_path)
        assert cover['grid_sha256'] == rgb['grid_sha256']
        assert cover['display_crs'] == 'EPSG:4326' and cover['crs'] == 'EPSG:3857'
        assert cover['display_transform'] == rgb['display_transform']
        assert cover['valid_dem_pixels'] == h.size-100
        assert common_coverage(tmp_path,rgb['key'],cover['key'])['shared_pixels'] > 0
        with rasterio.open(tmp_path/(cover['key']+'.tif')) as codes:
            assert not codes.read(1)[21:31,9:19].any()
        assert loads((tmp_path/(cover['key']+'.json')).read_bytes())['dem_sha256'] == dataset['sha256']
