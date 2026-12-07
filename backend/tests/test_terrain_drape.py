import math

import numpy as np
import pytest
import rasterio
from pyproj import Geod
from rasterio.transform import from_origin

from app.terrain import drape


def point(lon, lat=0):
    return {'lon': lon, 'lat': lat, 'elevation_m': 99999}


def test_drape_preserves_segments_uses_dem_zero_and_breaks_nodata(monkeypatch):
    monkeypatch.setattr(drape, 'sample_full_resolution_surface',
                        lambda _r, lon, _lat: None if .0008 < lon < .0012 else (0 if lon <= .0008 else 10))
    track = [[point(0), point(.002)], [], [point(.004), point(.004), point(.0041)]]
    result = drape.drape_track(None, track, spacing_m=10)
    assert [run['segment_index'] for run in result['segments']] == [0, 0, 2]
    assert result['start'] == [0.0, 0.0, 0.0]
    assert result['end'] == [.0041, 0.0, 10.0]
    assert result['missing_count'] > 0
    assert all(v[2] in (0, 10) for run in result['segments'] for v in run['coordinates'])
    geod = Geod(ellps='WGS84')
    for run in result['segments']:
        segment_start = track[run['segment_index']][0]
        distances = run['segment_distances_m']
        assert distances == pytest.approx([
            geod.inv(segment_start['lon'], segment_start['lat'], lon, lat)[2]
            for lon, lat, _ in run['coordinates']
        ])
        assert all(a < b for a, b in zip(distances, distances[1:]))
        for a, b in zip(run['coordinates'], run['coordinates'][1:]):
            assert geod.inv(a[0], a[1], b[0], b[1])[2] <= 10.00001
    first, after_gap, next_segment = result['segments']
    assert after_gap['segment_distances_m'][0] > first['segment_distances_m'][-1]
    assert next_segment['segment_distances_m'][0] == 0


def test_segment_distance_follows_source_edges_on_a_return_trip(monkeypatch):
    monkeypatch.setattr(drape, 'sample_full_resolution_surface', lambda *_: 5)
    start, turn = point(0), point(.001)
    result = drape.drape_track(None, [[start, turn, turn, start]], spacing_m=1000)
    run, = result['segments']
    edge_m = Geod(ellps='WGS84').inv(0, 0, .001, 0)[2]
    assert run['coordinates'][0] == run['coordinates'][-1]
    assert run['segment_distances_m'] == pytest.approx([0, edge_m, 2 * edge_m])


def test_invalid_endpoints_are_null_and_budget_is_enforced(monkeypatch):
    monkeypatch.setattr(drape, 'sample_full_resolution_surface', lambda _r, lon, _lat: None if lon == 0 else 5)
    result = drape.drape_track(None, [[], [point(0), point(.0001)], [point(0)]], spacing_m=15)
    assert result['start'] is None and result['end'] is None
    assert result['missing_count'] == 2
    with pytest.raises(ValueError, match='预算'):
        drape.drape_track(None, [[point(0), point(1)]], spacing_m=1, max_samples=3)
    with pytest.raises(ValueError, match='采样间距'):
        drape.drape_track(None, [[point(0)]], spacing_m=math.nan)
    with pytest.raises(ValueError, match='坐标'):
        drape.drape_track(None, [[point(181)]])


def test_drape_real_raster_mask_and_zero_in_isolated_fixture(tmp_path):
    path = tmp_path / 'masked.tif'
    values = np.zeros((5, 8), dtype='float32')
    values[:, 3] = -9999
    with rasterio.open(path, 'w', driver='GTiff', width=8, height=5, count=1,
                       dtype='float32', crs='EPSG:4326',
                       transform=from_origin(0, .005, .001, .001), nodata=-9999) as raster:
        raster.write(values, 1)
    with rasterio.open(path) as raster:
        result = drape.drape_track(raster, [[point(.001, .003), point(.006, .003)]], spacing_m=15)
        sparse = drape.drape_track(raster, [[point(.001, .003), point(.006, .003)]], spacing_m=1000)
    assert len(result['segments']) == 2
    assert result['missing_count'] > 0
    assert all(v[2] == 0 for run in result['segments'] for v in run['coordinates'])
    assert sparse['missing_count'] == 0 and sparse['guarded_break_count'] == 1
    assert len(sparse['segments']) == 2
    first, after_gap = sparse['segments']
    assert first['segment_distances_m'] == [0]
    assert after_gap['segment_distances_m'] == pytest.approx([
        Geod(ellps='WGS84').inv(.001, .003, .006, .003)[2],
    ])


def test_antimeridian_uses_short_geodesic(monkeypatch):
    monkeypatch.setattr(drape, 'sample_full_resolution_surface', lambda _r, _lon, _lat: 3)
    result = drape.drape_track(None, [[point(179.999), point(-179.999)]], spacing_m=100)
    assert result['sample_count'] < 10


def test_cell_guard_handles_outer_edges_and_internal_grid_line_roundoff():
    mask = np.ones((5, 5), dtype=bool)
    # All four outer pixel-centre edges belong to their adjacent valid cells.
    for first, second in [((0, 0), (4, 0)), ((0, 4), (4, 4)),
                          ((0, 0), (0, 4)), ((4, 0), (4, 4))]:
        assert drape._line_cells_valid(first, second, mask)
    # A line along an internal boundary touches both sides, including if
    # projection puts it infinitesimally below the integer grid line.
    mask[0, 1] = False
    assert not drape._line_cells_valid((1 - 1e-12, 1), (3 - 1e-12, 1), mask)


def test_single_points_and_outer_boundary_remain_separate(tmp_path):
    path = tmp_path / 'edge.tif'
    with rasterio.open(path, 'w', driver='GTiff', width=5, height=5, count=1,
                       dtype='float32', crs='EPSG:4326',
                       transform=from_origin(0, .005, .001, .001), nodata=-9999) as raster:
        raster.write(np.zeros((5, 5), dtype='float32'), 1)
    with rasterio.open(path) as raster:
        result = drape.drape_track(raster, [[point(.0005, .0045), point(.0045, .0045)],
                                            [], [point(.0025, .0025)]], spacing_m=1000)
    assert [run['segment_index'] for run in result['segments']] == [0, 2]
    assert result['guarded_break_count'] == 0
    assert result['missing_count'] == 0
    assert result['segments'][1]['coordinates'] == [[.0025, .0025, 0.0]]
