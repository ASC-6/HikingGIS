"""Synthetic routes and hashes, no personal location data."""
import pytest

from app.terrain.cache import terrain_cache_key


def inputs():
    return dict(segments=[[[0, 0], [1, 1]], [[2, 2]]], source_sha256='a' * 64,
                geoid_sha256='b' * 64, vertical_datum='WGS84 ellipsoidal',
                config={'buffer_m': 1000, 'nodata': 'mask'}, algorithm_version='1', provider_version='v1')


def test_stable_key_and_material_changes_invalidate():
    args = inputs()
    key = terrain_cache_key(**args)
    assert len(key) == 64 and key == terrain_cache_key(**args)
    assert key == terrain_cache_key(**{**args, 'config': {'nodata': 'mask', 'buffer_m': 1000}})
    changes = [dict(segments=[[[0, 0], [1, 1], [2, 2]]]), dict(source_sha256='c' * 64),
               dict(geoid_sha256='c' * 64), dict(vertical_datum='EGM2008'),
               dict(config={'buffer_m': 2000, 'nodata': 'mask'}), dict(algorithm_version='2'),
               dict(provider_version='v2')]
    for change in changes:
        assert terrain_cache_key(**{**args, **change}) != key


def test_invalid_values_fail_closed():
    args = inputs()
    for change in [dict(source_sha256='bad'), dict(vertical_datum=''), dict(segments=[[[181, 0]]]),
                   dict(config={'buffer_m': float('nan')})]:
        with pytest.raises(ValueError):
            terrain_cache_key(**{**args, **change})
