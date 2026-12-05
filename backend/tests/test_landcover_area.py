import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from shapely.geometry import box

from app.landcover_area import area_statistics, corridor_statistics, rgba_preview


def test_geodesic_area_and_transparent_unknowns(tmp_path):
    path = tmp_path / 'landcover.tif'
    values = np.array([[10, 10, 0], [30, 255, 40], [10, 30, 40]], dtype='uint8')
    with rasterio.open(path, 'w', driver='GTiff', width=3, height=3, count=1, dtype='uint8',
                       crs='EPSG:4326', transform=from_origin(110, 30, .001, .001), nodata=0) as out:
        out.write(values, 1)
    before = path.read_bytes()
    result = area_statistics(path, box(110, 29.997, 110.003, 30))
    assert result['available'] and result['nodata_area_m2'] > 0 and result['unknown_area_m2'] > 0
    assert {row['code'] for row in result['classes']} == {10, 30, 40}
    assert abs(sum(row['pct_of_valid'] for row in result['classes']) - 100) < 1e-9
    assert 0 < result['coverage_pct'] < 100
    png, meta = rgba_preview(path, (110, 29.997, 110.003, 30))
    with MemoryFile(png) as memory, memory.open() as image:
        rgba = image.read()
        assert rgba.shape == (4, 3, 3)
        assert rgba[3, 0, 2] == 0 and rgba[3, 1, 1] == 0 and rgba[3, 0, 0] == 255
    assert meta['resampling'] == 'none'
    assert path.read_bytes() == before


def test_corridor_and_outside_fail_closed(tmp_path):
    path = tmp_path / 'fixture.tif'
    with rasterio.open(path, 'w', driver='GTiff', width=5, height=5, count=1, dtype='uint8',
                       crs='EPSG:4326', transform=from_origin(110, 30, .001, .001), nodata=0) as out:
        out.write(np.full((5, 5), 10, dtype='uint8'), 1)
    result = corridor_statistics(path, [[(110.001, 29.998), (110.003, 29.998)]], 100)
    assert result['available'] and result['buffer_m'] == 100 and result['valid_area_m2'] > 0
    assert result['buffer_approximate'] is True
    assert not area_statistics(path, box(120, 30, 121, 31))['available']
