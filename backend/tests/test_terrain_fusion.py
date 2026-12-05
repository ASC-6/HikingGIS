"""Synthetic arrays only: not real terrain and not a rendering acceptance test."""
import numpy as np
import pytest

from app.terrain.fusion import GridReference, fuse_aligned

GRID = GridReference('EPSG:4326', 'WGS84 ellipsoidal', 'm', (1, 0, 0, 0, -1, 0))


def test_synthetic_overlap_and_missing_never_fabricate_zero():
    local = np.array([[100., 200.], [np.nan, np.nan]])
    global_height = np.array([[80., np.nan], [50., np.nan]])
    lv = np.array([[True, True], [False, False]])
    gv = np.array([[True, False], [True, False]])
    out, valid, source, stats = fuse_aligned(local, global_height, lv, gv, np.full((2, 2), .25), local_grid=GRID, global_grid=GRID)
    assert np.allclose(out[valid], [85, 200, 50])
    assert np.isnan(out[1, 1]) and source.tolist() == [[3, 2], [1, 0]]
    assert stats['count'] == 1 and stats['mean_m'] == -20 and stats['rmse_m'] == 20


def test_reject_incompatible_datum_alignment_and_weights():
    a = np.ones((2, 2))
    valid = np.ones((2, 2), dtype=bool)
    for other in [GridReference('EPSG:4326', 'EGM2008', 'm', GRID.transform), GridReference('EPSG:4326', GRID.vertical_datum, 'm', (1, 0, 1, 0, -1, 0))]:
        with pytest.raises(ValueError):
            fuse_aligned(a, a, valid, valid, a, local_grid=GRID, global_grid=other)
    with pytest.raises(ValueError):
        fuse_aligned(a, a, valid, valid, a * 2, local_grid=GRID, global_grid=GRID)
