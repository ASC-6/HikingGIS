"""Independent experiments: alpha semantics, edge blocks and HTTP revalidation."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location('imagery_experiment', Path(__file__).parents[1] / 'scripts/imagery_experiment.py')
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)


def test_valid_black_is_opaque_but_source_mask_is_transparent():
    values = np.array([[[0, 10, 20, 30]], [[0, 10, 20, 30]], [[0, 10, 20, 30]]], dtype=np.uint16)
    masks = np.full_like(values, 255, dtype=np.uint8)
    masks[1, 0, 2] = 0
    rgba, valid, _ = experiment.rgb_and_mask(values, masks)
    assert rgba[:, 0, 0].tolist() == [0, 0, 0, 255]
    assert rgba[3, 0, 2] == 0
    assert valid.tolist() == [[True, True, False, True]]


def test_mask_missing_and_nonfinite_cannot_create_fake_image():
    with pytest.raises(ValueError, match='没有有效像元'):
        experiment.rgb_and_mask(np.ones((3, 2, 2)), np.zeros((3, 2, 2), dtype=np.uint8))
    values = np.ones((3, 2, 2))
    values[0, 1, 1] = np.inf
    rgba, valid, _ = experiment.rgb_and_mask(values, np.full((3, 2, 2), 255, dtype=np.uint8))
    assert not valid[1, 1]
    assert rgba[3, 1, 1] == 0


def test_overview_excludes_transparent_black_from_color_and_keeps_coverage():
    rgba = np.zeros((4, 2, 2), dtype=np.uint8)
    rgba[:, 0, 0] = [200, 120, 80, 255]
    result = experiment.reduce_rgba(rgba, 2)
    assert result[:, 0, 0].tolist() == [200, 120, 80, 64]


def test_odd_edges_do_not_invent_padding_or_extra_detail():
    rgba = np.full((4, 3, 3), 255, dtype=np.uint8)
    assert experiment.reduce_rgba(rgba, 2).shape == (4, 2, 2)
    assert (experiment.reduce_rgba(rgba, 2) == 255).all()
    assert np.array_equal(experiment.reduce_rgba(rgba, 1), rgba)
    with pytest.raises(ValueError):
        experiment.reduce_rgba(rgba, 8)


def test_conditional_http_returns_304_without_image_body(tmp_path):
    (tmp_path / 'sample.bin').write_bytes(b'local image test bytes')
    result = experiment.http_benchmark(tmp_path, {'sample': ['sample.bin']})[0]
    assert result['requests'] == 1
    assert result['first_statuses'] == [200]
    assert result['first_body_bytes'] == 22
    assert result['conditional_statuses'] == [304]
    assert result['conditional_body_bytes'] == 0


def test_refuses_output_outside_experiment_root(tmp_path):
    with pytest.raises(ValueError):
        experiment.build(tmp_path / 'source.tif', tmp_path / 'unapproved-output')
