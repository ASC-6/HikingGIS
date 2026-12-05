"""Create immutable local DEM mesh experiments; no source data is modified."""
import argparse
import json
import time
from pathlib import Path

from app.catalog.files import publish_bytes
from app.terrain.dem_surface import build_surface


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('output_root', type=Path)
    parser.add_argument('--stride', type=int, required=True)
    parser.add_argument('--vertical-datum', required=True)
    args = parser.parse_args()
    started = time.perf_counter()
    surface = build_surface(args.source, args.stride, vertical_datum=args.vertical_datum)
    payload = json.dumps(surface, separators=(',', ':'), allow_nan=False).encode()
    args.output_root.mkdir(parents=True, exist_ok=True)
    artifact = publish_bytes(args.output_root, f'dem-grid-stride-{args.stride}.json', payload)
    print(json.dumps({'artifact': artifact, 'vertices': len(surface['vertices']),
                      'triangles': len(surface['triangles']), 'elapsed_s': round(time.perf_counter() - started, 3),
                      'source_sha256': surface['source_sha256']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
