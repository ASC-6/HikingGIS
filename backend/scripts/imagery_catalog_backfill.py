"""Explicit offline backfill. Run as a module with backend/ on PYTHONPATH."""
import argparse
import json
from pathlib import Path

from fastapi import HTTPException

from app.catalog.imagery import ImageryCatalog
from app.catalog.store import migrate_catalog


def main():
    parser = argparse.ArgumentParser(description='本机 GeoPackage 的影像索引迁移与回填')
    parser.add_argument('--project-root', type=Path, required=True, help='仓库根目录，包含 data/catalog/hikinggis.gpkg')
    parser.add_argument('--backup', type=Path, help='显式迁移，指定不存在的备份路径；省略则仅回填 v3')
    args = parser.parse_args()
    root = args.project_root.resolve(strict=True)
    path = root / 'data/catalog/hikinggis.gpkg'
    if args.backup is not None:
        migrate_catalog(path, args.backup)
    try:
        records = ImageryCatalog(root, path).backfill()
    except HTTPException as exc:
        parser.exit(2, json.dumps(exc.detail, ensure_ascii=False) + '\n')
    print(json.dumps(records, ensure_ascii=False, indent=2))
    return int(any(row['result'] == 'failed' or row['availability'] != 'ready' for row in records))


if __name__ == '__main__':
    raise SystemExit(main())
