import pytest

from shapely.geometry import Point, shape

from app.terrain.aoi import buffered_chunks, sample_segments
from app.terrain.match import route_coverage


def test_dateline_and_segment_breaks():
    samples = sample_segments([[(179.9, 0), (-179.9, 0)], [(10, 0), (10.01, 0)]], 1000)
    assert all(abs(lon) > 179 or 9 < lon < 11 for lon, _, _ in samples)
    assert sum(length for _, _, length in samples) < 25000


def test_coverage_counts_valid_data_not_zero_as_height():
    samples = [(0, 0, 100), (1, 0, 100), (2, 0, 100)]
    result = route_coverage(samples, lambda lon, lat: {0: True, 1: False, 2: None}[lon])
    assert result['route_coverage_ratio'] == pytest.approx(1 / 3)
    assert result['buffer_area_coverage_ratio'] is None
    assert route_coverage([], lambda *_: True)['route_coverage_ratio'] is None


def test_invalid_coordinate_rejected():
    with pytest.raises(ValueError):
        sample_segments([[(0, 91)]])
    with pytest.raises(ValueError, match='预算'):
        sample_segments([[(0, 0), (0.01, 0), (0.02, 0)]], 1000, max_samples=2)


def test_buffer_date_line_splits_without_bridging_segments():
    result = buffered_chunks([[(179.99, 0), (-179.99, 0)], [(20, 0)]], 1000)
    geoms = [shape(feature['geometry']) for feature in result['features']]
    assert result['approximate'] is True
    assert all(g.bounds[2] - g.bounds[0] < 1 for g in geoms)
    assert any(g.covers(Point(179.99, 0)) for g in geoms)
    assert any(g.covers(Point(-179.99, 0)) for g in geoms)
    assert any(g.covers(Point(20, 0)) for g in geoms)
    assert not any(g.covers(Point(100, 0)) for g in geoms)


def test_buffer_chunks_and_budgets():
    result = buffered_chunks([[(0, 0), (0.5, 0)]], 500, max_chunk_m=10000)
    assert len(result['features']) >= 5
    with pytest.raises(ValueError, match='预算'):
        buffered_chunks([[(0, 0), (0.5, 0)]], 500, max_points=10)
    with pytest.raises(ValueError, match='极区'):
        buffered_chunks([[(0, 89)]], 500)
