import hashlib
import json

import numpy as np
import rasterio
import pytest
from rasterio.transform import from_origin

from app.terrain import chunked_surface
from app.terrain.dem_surface import build_surface


def _fixture(tmp_path):
    source = tmp_path / 'data/dem/fixture.tif'
    source.parent.mkdir(parents=True)
    values = np.arange(35, dtype='float32').reshape(5, 7)
    values[2, 3] = -9999
    with rasterio.open(source, 'w', driver='GTiff', width=7, height=5, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_origin(110, 30, .01, .01), nodata=-9999) as dst:
        dst.write(values, 1)
    return source, hashlib.sha256(source.read_bytes()).hexdigest()


def _build(tmp_path, source, digest, **kwargs):
    return chunked_surface.build_chunked_surface(tmp_path, source, dataset_id='fixture', source_sha256=digest,
        vertical_datum='WGS84 ellipsoidal height, metres', output_relative='data/terrain/products/test',
        chunk_cells=2, **kwargs)


def _triangles(grid):
    return {tuple(sorted(tuple(grid['vertices'][i]) for i in face)) for face in grid['triangles']}


def test_chunk_seams_nodata_and_reuse(tmp_path):
    source, digest = _fixture(tmp_path)
    progress = []
    first = _build(tmp_path, source, digest, progress=lambda done, total: progress.append((done, total)))
    assert first['status'] == 'complete' and first['total_chunks'] == 6 and first['reused_chunks'] == 0
    assert progress[-1] == (6, 6)
    tiles = [json.loads((tmp_path / tile['relative_path']).read_text(encoding='utf-8')) for tile in first['chunks']]
    actual = set()
    for tile in tiles:
        tris = _triangles(tile)
        assert actual.isdisjoint(tris)
        actual.update(tris)
    full = build_surface(source, vertical_datum='WGS84 ellipsoidal height, metres')
    assert actual == _triangles(full)
    assert any(v[2] == 0 for tile in tiles for v in tile['vertices'])
    # Adjacent windows own separate cells but use exactly the same edge vertices.
    left, right = tiles[0], tiles[1]
    left_edge = {tuple(v) for v in left['vertices'] if abs(v[0] - 110.025) < 1e-8}
    right_edge = {tuple(v) for v in right['vertices'] if abs(v[0] - 110.025) < 1e-8}
    assert left_edge and left_edge == right_edge
    again = _build(tmp_path, source, digest)
    assert again['status'] == 'complete' and again['reused_chunks'] == 6
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest


def test_partial_retry_preserves_chunks_and_rejects_corruption(tmp_path, monkeypatch):
    source, digest = _fixture(tmp_path)
    original = chunked_surface._window_grid
    calls = 0
    def fail_once(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError('simulated failure')
        return original(*args)
    monkeypatch.setattr(chunked_surface, '_window_grid', fail_once)
    first = _build(tmp_path, source, digest)
    assert first['status'] == 'partial' and len(first['failed_chunks']) == 1
    assert json.loads((tmp_path / first['manifest_relative_path']).read_text(encoding='utf-8'))['status'] == 'partial'
    monkeypatch.setattr(chunked_surface, '_window_grid', original)
    second = _build(tmp_path, source, digest)
    assert second['status'] == 'complete' and second['reused_chunks'] == 5
    target = tmp_path / second['chunks'][0]['relative_path']
    target.write_bytes(b'changed')
    third = _build(tmp_path, source, digest)
    assert third['status'] == 'partial' and target.read_bytes() == b'changed'
    source.write_bytes(b'changed source')
    with pytest.raises(ValueError, match='哈希'):
        _build(tmp_path, source, digest)


def test_interrupted_sidecar_can_recover_only_identical_chunk(tmp_path, monkeypatch):
    source, digest = _fixture(tmp_path)
    original = chunked_surface._publish_identical
    failed = False
    def fail_sidecar_once(root, relative, payload):
        nonlocal failed
        if relative.endswith('.manifest.json') and not failed:
            failed = True
            raise OSError('simulated interrupted sidecar')
        return original(root, relative, payload)
    monkeypatch.setattr(chunked_surface, '_publish_identical', fail_sidecar_once)
    first = _build(tmp_path, source, digest)
    assert first['status'] == 'partial'
    partial = next(item for item in first['chunks'] if item['status'] == 'needs_review')
    saved = (tmp_path / partial['relative_path']).read_bytes()
    monkeypatch.setattr(chunked_surface, '_publish_identical', original)
    second = _build(tmp_path, source, digest)
    assert second['status'] == 'complete' and second['reused_chunks'] == 5
    assert (tmp_path / partial['relative_path']).read_bytes() == saved


def test_former_500k_pixel_limit_is_exceeded_in_isolation(tmp_path):
    source = tmp_path / 'data/dem/large-fixture.tif'
    source.parent.mkdir(parents=True)
    with rasterio.open(source, 'w', driver='GTiff', width=708, height=708, count=1, dtype='int16',
                       crs='EPSG:4326', transform=from_origin(110, 30, .0001, .0001), nodata=-9999) as dst:
        dst.write(np.zeros((708, 708), dtype='int16'), 1)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    result = chunked_surface.build_chunked_surface(tmp_path, source, dataset_id='large-fixture', source_sha256=digest,
        vertical_datum='WGS84 ellipsoidal height, metres', output_relative='data/terrain/products/large', chunk_cells=256)
    assert result['status'] == 'complete' and result['total_chunks'] == 9
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
