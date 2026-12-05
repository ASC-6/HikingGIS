"""Validate shared vertices in the local, experimental terrain pyramid."""
from pathlib import Path

import pytest

quantized_mesh_tile = pytest.importorskip('quantized_mesh_tile')


@pytest.mark.parametrize('directory,levels', [
    ('terrain_experimental', (11, 12)),
    ('terrain_experimental_z14', (11, 12, 13, 14)),
])
def test_local_quantized_tiles_share_boundary_heights(directory, levels):
    root = Path(__file__).resolve().parents[2] / 'data/dem/processed/wugongshan' / directory
    if not (root / 'layer.json').exists():
        pytest.skip('Local experimental terrain is not available')
    differences = []
    pairs = 0
    for level in levels:
        tiles = {}
        for path in (root / str(level)).glob('*/*.terrain'):
            x, y = int(path.parent.name), int(path.stem)
            size = 180 / (2 ** level)
            west, south = -180 + x * size, -90 + y * size
            tile = quantized_mesh_tile.decode(str(path), (west, south, west + size, south + size))
            low, high = tile.header['minimumHeight'], tile.header['maximumHeight']
            tiles[(x, y)] = {(u, v): low + (high - low) * h / 32767
                             for u, v, h in zip(tile.u, tile.v, tile.h)}
        for (x, y), tile in tiles.items():
            for dx, dy in ((1, 0), (0, 1)):
                other = tiles.get((x + dx, y + dy))
                if other is None:
                    continue
                left = {v if dx else u: h for (u, v), h in tile.items()
                        if (u == 32767 if dx else v == 32767)}
                right = {v if dx else u: h for (u, v), h in other.items()
                         if (u == 0 if dx else v == 0)}
                assert left and left.keys() == right.keys()
                differences.extend(abs(left[k] - right[k]) for k in left)
                pairs += 1
    assert pairs > 0
    assert max(differences) < 0.1  # metres; includes independent height quantization
