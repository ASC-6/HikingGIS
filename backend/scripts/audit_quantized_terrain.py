"""Read-only audit of an experimental, local Quantized-Mesh pyramid."""
import argparse
import hashlib
import json
import statistics
from pathlib import Path

from quantized_mesh_tile import decode


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(root, source):
    metadata = json.loads((root / 'build-metadata.json').read_text(encoding='utf-8'))
    layer = json.loads((root / 'layer.json').read_text(encoding='utf-8'))
    if sha256(source) != metadata['source_sha256']:
        raise ValueError('输入 DEM 哈希与瓦片生成记录不一致')
    west_bound, south_bound, east_bound, north_bound = layer['bounds']
    tiles, available, full = {}, {}, {}
    tree = hashlib.sha256()
    listed = {(entry['z'], entry['x'], entry['y']): entry for entry in metadata['tiles']}
    paths = sorted(root.rglob('*.terrain'))
    if len(paths) != len(listed):
        raise ValueError('瓦片数量与生成记录不一致')
    for path in paths:
        level, x, y = int(path.parent.parent.name), int(path.parent.name), int(path.stem)
        record = listed.get((level, x, y))
        digest = sha256(path)
        if record is None or digest != record['sha256']:
            raise ValueError('瓦片哈希与生成记录不一致')
        tree.update((path.relative_to(root).as_posix() + ' ' + digest + '\n').encode())
        size = 180 / 2**level
        west, south = -180 + x * size, -90 + y * size
        tile = decode(str(path), (west, south, west + size, south + size))
        if len(tile.indices) != record['triangles'] * 3 or len(tile.u) != record['vertices']:
            raise ValueError('瓦片解码后的顶点或三角形数量异常')
        low, high = tile.header['minimumHeight'], tile.header['maximumHeight']
        tiles[level, x, y] = {(u, v): low + (high - low) * h / 32767
                              for u, v, h in zip(tile.u, tile.v, tile.h)}
        available.setdefault(level, set()).add((x, y))
        if west >= west_bound and south >= south_bound and west + size <= east_bound and south + size <= north_bound:
            full.setdefault(level, set()).add((x, y))
    missing_parents = sum(1 for z, x, y in tiles if z and (x // 2, y // 2) not in available.get(z - 1, set()))
    max_level = metadata['max_level']
    missing_children = sum(1 for z, coords in full.items() if z < max_level for x, y in coords
                           if any((x * 2 + dx, y * 2 + dy) not in available.get(z + 1, set())
                                  for dx in (0, 1) for dy in (0, 1)))
    differences, pair_count = [], 0
    for (z, x, y), tile in tiles.items():
        if z < 11:
            continue
        for dx, dy in ((1, 0), (0, 1)):
            other = tiles.get((z, x + dx, y + dy))
            if other is None:
                continue
            a = {v if dx else u: h for (u, v), h in tile.items() if (u == 32767 if dx else v == 32767)}
            b = {v if dx else u: h for (u, v), h in other.items() if (u == 0 if dx else v == 0)}
            if not a or a.keys() != b.keys():
                raise ValueError('相邻瓦片的共同边顶点不匹配')
            differences.extend(abs(a[k] - b[k]) for k in a)
            pair_count += 1
    boundary = []
    for z, coords in full.items():
        for x, y in coords:
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                if (x + dx, y + dy) in coords:
                    continue
                boundary.extend(h for (u, v), h in tiles[z, x, y].items()
                                if (u == 0 if dx == -1 else u == 32767 if dx == 1 else v == 0 if dy == -1 else v == 32767))
    if missing_parents or missing_children or not differences:
        raise ValueError('瓦片父子关系或边界验证失败')
    return {'input_sha256': sha256(source), 'tile_count': len(tiles), 'tile_tree_sha256': tree.hexdigest(),
            'layer_sha256': sha256(root / 'layer.json'), 'metadata_sha256': sha256(root / 'build-metadata.json'),
            'tiles_by_level': {str(z): len(coords) for z, coords in sorted(available.items())},
            'fully_covered_by_level': {str(z): len(coords) for z, coords in sorted(full.items())},
            'missing_parents': missing_parents, 'fully_covered_tiles_missing_child': missing_children,
            'adjacent_pairs_checked': pair_count, 'shared_vertex_count': len(differences),
            'shared_height_max_difference_m': max(differences), 'shared_height_mean_difference_m': statistics.mean(differences),
            'full_dem_to_ellipsoid_boundary_min_height_m': min(boundary) if boundary else None,
            'full_dem_to_ellipsoid_boundary_max_height_m': max(boundary) if boundary else None,
            'limitations': 'Vertex checks do not validate rendered seams; ellipsoid transition is discontinuous.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('terrain_directory', type=Path)
    parser.add_argument('source_dem', type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.terrain_directory, args.source_dem), ensure_ascii=False, indent=2))
