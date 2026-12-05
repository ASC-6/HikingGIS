"""Synthetic coverage tests; only the optional last test reads private local data."""
from pathlib import Path

import numpy as np
import pytest
from pyproj import Transformer
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from shapely import transform
from shapely.geometry import box, mapping

from app.gpx import parse_gpx
from app.terrain.aoi import buffered_chunks
from app.terrain.coverage import evaluate_dem_coverage


def collection(geometry):
    return {'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'geometry': mapping(geometry), 'properties': {}}]}


def test_actual_mask_route_and_equal_area_are_distinct():
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=4, height=4, count=1, dtype='float32',
                         crs='EPSG:6933', transform=from_origin(0, 400, 100, 100), nodata=-9999) as raster:
            pixels = np.ones((4, 4), dtype='float32')
            pixels[0, 1] = -9999
            pixels[0, 0] = 0  # zero is a valid elevation when not masked
            raster.write(pixels, 1)
            to_geo = Transformer.from_crs('EPSG:6933', 'EPSG:4326', always_xy=True).transform
            aoi = transform(box(0, 0, 400, 400), to_geo, interleaved=False)
            start = to_geo(50, 350)
            end = to_geo(350, 350)
            result = evaluate_dem_coverage(raster, [[start, end]], collection(aoi),
                                           route_spacing_m=100, area_sample_m=100)
            assert result['aoi_sample_count'] == 16
            assert result['aoi_coverage_ratio'] == pytest.approx(15 / 16)
            assert result['route_coverage_ratio'] < 1
            assert result['aoi_area_m2_estimate'] == 160000


def test_overlap_is_not_double_counted_and_fail_closed():
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=4, height=4, count=1, dtype='float32',
                         crs='EPSG:6933', transform=from_origin(0, 400, 100, 100)) as raster:
            raster.write(np.ones((4, 4), dtype='float32'), 1)
            to_geo = Transformer.from_crs('EPSG:6933', 'EPSG:4326', always_xy=True).transform
            area = transform(box(0, 0, 400, 400), to_geo, interleaved=False)
            aoi = collection(area)
            aoi['features'].append(aoi['features'][0])
            result = evaluate_dem_coverage(raster, [[to_geo(50, 50)]], aoi, area_sample_m=100)
            assert result['route_coverage_ratio'] is None
            assert result['aoi_sample_count'] == 16
            assert result['aoi_coverage_ratio'] == 1
            larger = transform(box(0, 0, 800, 400), to_geo, interleaved=False)
            outside = evaluate_dem_coverage(raster, [], collection(larger), area_sample_m=100)
            assert outside['aoi_coverage_ratio'] == pytest.approx(.5)
            with pytest.raises(ValueError, match='预算'):
                evaluate_dem_coverage(raster, [], aoi, area_sample_m=100, max_area_cells=1)
            with pytest.raises(ValueError, match='跨日期'):
                evaluate_dem_coverage(raster, [], collection(box(-179, 1, 179, 2)))


def test_split_antimeridian_does_not_scan_entire_world():
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=4, height=4, count=1, dtype='float32',
                         crs='EPSG:6933', transform=from_origin(0, 400, 100, 100)) as raster:
            raster.write(np.ones((4, 4), dtype='float32'), 1)
            aoi = collection(box(178, -1, 180, 1))
            aoi['features'].append(collection(box(-180, -1, -178, 1))['features'][0])
            result = evaluate_dem_coverage(raster, [[(179, 0), (-179, 0)]], aoi,
                                           area_sample_m=50000, max_area_cells=100)
            assert result['route_length_m'] < 230000
            assert result['aoi_sample_count'] < 100
            assert result['aoi_coverage_ratio'] == 0


def test_real_local_dem_coverage_read_only():
    import rasterio

    root = Path(__file__).resolve().parents[2]
    dem = root / 'data/dem/processed/wugongshan/fabdem_wgs84_ellipsoidal.tif'
    gpx = root / 'data/raw/wugongshan-original.gpx'
    if not dem.is_file() or not gpx.is_file():
        pytest.skip('仅当本地私有路线与 DEM 可用时验证')
    parsed = parse_gpx(gpx.read_bytes())
    segments = [[(p['lon'], p['lat']) for p in segment] for segment in parsed['segments']]
    aoi = buffered_chunks(segments, 3000)
    with rasterio.open(dem) as raster:
        result = evaluate_dem_coverage(raster, segments, aoi, area_sample_m=200)
    assert result['route_coverage_ratio'] == pytest.approx(1)
    assert 0 <= result['aoi_coverage_ratio'] <= 1
    assert result['route_sample_count'] > 0 and result['aoi_sample_count'] > 0
