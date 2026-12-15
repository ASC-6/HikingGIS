import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app.landscape.terrain import LineOfSightError, line_of_sight, terrain_factors, viewshed


def make_dem(values, nodata=-9999):
    memory = MemoryFile()
    out = memory.open(driver='GTiff', width=values.shape[1], height=values.shape[0], count=1,
                      dtype='float32', crs='EPSG:3857', transform=from_origin(0, 70, 10, 10), nodata=nodata)
    out.write(values.astype('float32'), 1)
    return memory, out


def test_terrain_plane_flat_and_nodata_neighbour():
    # One metre rise per metre east: slope 45 degrees, downhill due west.
    values = np.tile(np.arange(7) * 10, (7, 1))
    memory, raster = make_dem(values)
    factors = terrain_factors(raster)
    assert factors['slope_deg'][3, 3] == pytest.approx(45)
    assert factors['aspect_deg'][3, 3] == pytest.approx(270)
    assert factors['relief_m'][3, 3] == pytest.approx(20)
    assert 0 <= factors['hillshade'][3, 3] <= 255
    assert np.isnan(factors['slope_deg'][0, 0])
    raster.close()
    memory.close()
    values[2, 2] = -9999
    memory, raster = make_dem(values)
    factors = terrain_factors(raster)
    assert np.isnan(factors['slope_deg'][3, 3])
    assert np.isfinite(factors['slope_deg'][5, 5])
    raster.close()
    memory.close()
    memory, raster = make_dem(np.zeros((7, 7)))
    flat = terrain_factors(raster)
    assert flat['slope_deg'][3, 3] == 0
    assert np.isnan(flat['aspect_deg'][3, 3])
    raster.close()
    memory.close()


def test_viewshed_occlusion_unknown_and_zero_height():
    # Observer at centre of lower-left cell, target along the same row.
    from pyproj import Transformer
    to_wgs = Transformer.from_crs('EPSG:3857', 'EPSG:4326', always_xy=True)
    lon, lat = to_wgs.transform(5, 35)
    values = np.zeros((7, 7))
    values[3, 2] = 10  # 10 m wall blocks the 0 m target behind it.
    memory, raster = make_dem(values)
    cells, area, observer = viewshed(raster, lon, lat, observer_height_m=1, radius_m=60)
    assert observer == (3, 0)
    assert cells[3, 0] == 1 and cells[3, 1] == 1
    assert cells[3, 2] == 1 and cells[3, 3] == 0
    assert area['valid_m2'] == area['visible_m2'] + area['hidden_m2']
    assert area['hidden_m2'] > 0
    raster.close()
    memory.close()
    values[3, 2] = -9999
    memory, raster = make_dem(values)
    cells, area, _ = viewshed(raster, lon, lat, observer_height_m=1, radius_m=60)
    assert cells[3, 2] == -2 and cells[3, 3] == -2
    assert area['unknown_m2'] > 0
    with pytest.raises(ValueError, match='范围外'):
        viewshed(raster, -60, 0)
    raster.close()
    memory.close()


def test_geographic_pixel_area_and_invalid_parameters():
    mem = MemoryFile()
    with mem.open(driver='GTiff', width=7, height=7, count=1, dtype='float32', crs='EPSG:4326',
                  transform=from_origin(114, 28, .0001, .0001), nodata=-9999) as raster:
        raster.write(np.zeros((7, 7), dtype='float32'), 1)
        cells, area, _ = viewshed(raster, 114.00035, 27.99965, radius_m=25)
        assert cells[3, 3] == 1
        assert 100 < area['visible_m2'] < 10000
        with pytest.raises(ValueError):
            viewshed(raster, 114, 28, radius_m=float('nan'))
    mem.close()


def test_line_of_sight_flat_wall_and_raised_observer():
    from pyproj import Transformer

    to_wgs = Transformer.from_crs('EPSG:3857', 'EPSG:4326', always_xy=True)
    a, b = to_wgs.transform(15, 35), to_wgs.transform(55, 35)
    cells = np.zeros((7, 7))
    mem, raster = make_dem(cells)
    with mem, raster:
        flat = line_of_sight(raster, (*a, 1.7), (*b, 0))
        assert flat['visible'] is True and flat['first_obstruction'] is None
        assert flat['height_difference_m'] == pytest.approx(-1.7)
        assert flat['spacing_m'] <= flat['dem_resolution_m']
        assert flat['samples'][0]['terrain_m'] == flat['samples'][-1]['terrain_m'] == 0
    cells[:, 3] = 8
    mem, raster = make_dem(cells)
    with mem, raster:
        blocked = line_of_sight(raster, (*a, 1.7), (*b, 0), 4)
        assert blocked['visible'] is False
        assert blocked['spacing_m'] <= 4
        assert blocked['first_obstruction']['distance_m'] == pytest.approx(12, abs=blocked['spacing_m'])
        high = line_of_sight(raster, (*a, 35), (*b, 0), 4)
        assert high['visible'] is True and high['first_obstruction'] is None


def test_line_of_sight_nodata_after_wall_and_endpoint_validation():
    from pyproj import Transformer

    to_wgs = Transformer.from_crs('EPSG:3857', 'EPSG:4326', always_xy=True)
    a, b, hole = (to_wgs.transform(x, 35) for x in [5, 65, 45])
    cells = np.zeros((7, 7))
    cells[:, 2] = 12
    cells[:, 4] = -9999
    mem, raster = make_dem(cells)
    with mem, raster:
        result = line_of_sight(raster, (*a, 1.7), (*b, 0.0), 3)
        assert result['visible'] is None and result['first_obstruction'] is None
        assert any(p['terrain_m'] is None and p['status'] == 'unknown' for p in result['samples'])
        with pytest.raises(LineOfSightError, match='B 点'):
            line_of_sight(raster, (*a, 1.7), (*hole, 0))
        with pytest.raises(LineOfSightError, match='20 km'):
            line_of_sight(raster, (*a, 1.7), (1, 1, 0))
