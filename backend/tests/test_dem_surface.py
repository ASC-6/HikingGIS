import numpy as np
import rasterio
from rasterio.transform import from_origin

from app.terrain.dem_surface import build_surface, sample_bilinear, sample_full_resolution_surface


def test_surface_preserves_valid_zero_and_never_bridges_nodata(tmp_path):
    path = tmp_path / 'dem.tif'
    values = np.arange(25, dtype='float32').reshape(5, 5)
    values[2, 2] = -9999
    with rasterio.open(path, 'w', driver='GTiff', width=5, height=5, count=1,
                       dtype='float32', crs='EPSG:4326', transform=from_origin(10, 20, .1, .1), nodata=-9999) as ds:
        ds.write(values, 1)
    datum = 'WGS84 ellipsoidal height, metres'
    full = build_surface(path, vertical_datum=datum)
    assert full['valid_pixels'] == 24
    assert any(v[2] == 0 for v in full['vertices'])
    assert len(full['triangles']) == 24
    coarse = build_surface(path, 2, vertical_datum=datum)
    assert coarse['triangles'] == []
    assert all(v[2] != -9999 for v in coarse['vertices'])
    with rasterio.open(path) as raster:
        assert sample_full_resolution_surface(raster, 10.075, 19.925) == 1.5
        assert sample_full_resolution_surface(raster, 10.25, 19.75) is None
        assert sample_full_resolution_surface(raster, 0, 0) is None
        assert sample_full_resolution_surface(raster, 10.45, 19.55) == 24


def test_bilinear_and_surface_are_distinct_and_mask_aware(tmp_path):
    path = tmp_path / 'interpolation.tif'
    with rasterio.open(path, 'w', driver='GTiff', width=2, height=2, count=1,
                       dtype='float32', crs='EPSG:4326', transform=from_origin(0, 2, 1, 1), nodata=-9999) as ds:
        ds.write(np.array([[0, 0], [0, 4]], dtype='float32'), 1)
    with rasterio.open(path) as ds:
        assert sample_full_resolution_surface(ds, 1, 1) == 0
        assert sample_bilinear(ds, 1, 1) == 1
        assert sample_bilinear(ds, -1, 1) is None
