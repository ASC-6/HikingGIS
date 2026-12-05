import pytest

from app.terrain.match import classify_sampled_coverage, rank_dem_candidates


def candidate(name, **changes):
    value = dict(dataset_id=name, source='official', license='documented', acquired_on='2026-11-18',
                 horizontal_crs='EPSG:4326', vertical_datum='EGM2008', license_permits_use=True,
                 vertical_transform_available=True, coverage_method='valid_mask_verified',
                 route_coverage_ratio=.9, quality_score=.8, native_resolution_m=30)
    value.update(changes)
    return value


def test_candidates_rank_coverage_quality_and_resolution():
    result = rank_dem_candidates([candidate('poor', route_coverage_ratio=.2, native_resolution_m=1),
                                  candidate('good'), candidate('medium', route_coverage_ratio=.6)])
    assert [row['dataset_id'] for row in result] == ['good', 'medium', 'poor']
    assert result[0]['eligible'] and result[0]['reasons']


@pytest.mark.parametrize('change', [dict(license_permits_use=False), dict(vertical_transform_available=None),
                                     dict(coverage_method='bounding_box'), dict(route_coverage_ratio=None),
                                     dict(native_resolution_m=float('nan')), dict(source=''),
                                     dict(route_coverage_ratio=0)])
def test_unknown_or_unverified_inputs_are_rejected(change):
    result = rank_dem_candidates([candidate('x', **change)])[0]
    assert result['eligible'] is False and result['score'] is None and result['reasons']


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError, match='重复'):
        rank_dem_candidates([candidate('x'), candidate('x')])


@pytest.mark.parametrize(('route', 'area', 'expected'), [
    (1, 1, 'full'), (.5, 1, 'partial'), (1, .5, 'partial'),
    (0, 0, 'none'), (0, .5, 'partial'), (None, 1, 'undetermined'),
])
def test_estimated_route_and_aoi_coverages_are_not_conflated(route, area, expected):
    assert classify_sampled_coverage({'route_coverage_ratio': route, 'aoi_coverage_ratio': area}) == expected


@pytest.mark.parametrize('invalid', [float('nan'), -0.1, 1.01, True])
def test_invalid_sampled_coverage_is_rejected(invalid):
    with pytest.raises(ValueError):
        classify_sampled_coverage({'route_coverage_ratio': invalid, 'aoi_coverage_ratio': 1})
