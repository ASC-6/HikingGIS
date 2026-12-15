"""Minimal GeoPackage catalogue, created explicitly and never silently replaced."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import numpy as np
from pyogrio import raw

APPLICATION_ID = 0x47504B47
SCHEMA_VERSION = 3


class CatalogSchemaError(ValueError):
    """The file is a GeoPackage but its HikingGIS schema is unsupported."""


_V2_SQL = '''
        ALTER TABLE data_sources ADD COLUMN acquired_on TEXT;
        ALTER TABLE data_sources ADD COLUMN restrictions TEXT;
        ALTER TABLE dem_datasets ADD COLUMN display_name TEXT;
        ALTER TABLE dem_datasets ADD COLUMN unit TEXT;
        ALTER TABLE dem_datasets ADD COLUMN valid_ratio REAL;
        ALTER TABLE routes_3d ADD COLUMN length_m REAL;
        ALTER TABLE routes_3d ADD COLUMN ascent_m REAL;
        ALTER TABLE routes_3d ADD COLUMN point_count INTEGER;
        ALTER TABLE routes_3d ADD COLUMN segment_count INTEGER;
        ALTER TABLE routes_3d ADD COLUMN imported_at TEXT;
        ALTER TABLE route_segments ADD COLUMN track_index INTEGER;
        ALTER TABLE route_segments ADD COLUMN segment_index INTEGER;
        ALTER TABLE route_segments ADD COLUMN part_index INTEGER;
        CREATE UNIQUE INDEX route_segment_order ON route_segments(route_id,track_index,segment_index,part_index);
        ALTER TABLE terrain_products ADD COLUMN relative_path TEXT;
        ALTER TABLE terrain_products ADD COLUMN sha256 TEXT;
        ALTER TABLE terrain_products ADD COLUMN resolution_m REAL;
        ALTER TABLE terrain_products ADD COLUMN buffer_m REAL;
        ALTER TABLE terrain_products ADD COLUMN horizontal_crs TEXT;
        ALTER TABLE terrain_products ADD COLUMN product_version TEXT;
        ALTER TABLE tin_models ADD COLUMN relative_path TEXT;
        ALTER TABLE tin_models ADD COLUMN sha256 TEXT;
        ALTER TABLE tin_models ADD COLUMN sampling_interval TEXT;
        ALTER TABLE tin_models ADD COLUMN horizontal_crs TEXT;
        ALTER TABLE terrain_tiles ADD COLUMN relative_path TEXT;
        ALTER TABLE terrain_tiles ADD COLUMN sha256 TEXT;
        ALTER TABLE terrain_tiles ADD COLUMN size_bytes INTEGER;
        ALTER TABLE terrain_tiles ADD COLUMN coverage_ratio REAL;
        ALTER TABLE terrain_tiles ADD COLUMN status TEXT;
        ALTER TABLE processing_jobs ADD COLUMN progress REAL;
        ALTER TABLE processing_jobs ADD COLUMN started_at TEXT;
        ALTER TABLE processing_jobs ADD COLUMN finished_at TEXT;
        ALTER TABLE processing_jobs ADD COLUMN error_message TEXT;
        ALTER TABLE processing_jobs ADD COLUMN output_product_id TEXT REFERENCES terrain_products(product_id);
        ALTER TABLE route_terrain_links ADD COLUMN route_coverage REAL;
        ALTER TABLE route_terrain_links ADD COLUMN aoi_coverage REAL;
        ALTER TABLE route_terrain_links ADD COLUMN selection_reason TEXT;
        CREATE TABLE artifact_dependencies (
          parent_product_id TEXT NOT NULL REFERENCES terrain_products(product_id),
          child_product_id TEXT NOT NULL REFERENCES terrain_products(product_id),
          PRIMARY KEY(parent_product_id,child_product_id),
          CHECK(parent_product_id != child_product_id));
        CREATE TABLE catalog_audit (
          id INTEGER PRIMARY KEY, action TEXT NOT NULL, object_type TEXT NOT NULL,
          object_id TEXT NOT NULL, occurred_at TEXT NOT NULL
          DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        INSERT INTO catalog_migrations(version) VALUES(2);
'''

_V3_SQL = '''
CREATE TABLE imagery_products (
  product_id TEXT NOT NULL PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES data_sources(source_id),
  kind TEXT NOT NULL,
  acquired_on TEXT NOT NULL,
  created_at TEXT NOT NULL,
  relative_path TEXT NOT NULL UNIQUE,
  west REAL NOT NULL CHECK(west >= -180 AND west < east),
  south REAL NOT NULL CHECK(south >= -90 AND south < north),
  east REAL NOT NULL CHECK(east <= 180),
  north REAL NOT NULL CHECK(north <= 90),
  manifest_sha256 TEXT NOT NULL CHECK(length(manifest_sha256) = 64),
  files_json TEXT NOT NULL,
  display_json TEXT NOT NULL,
  route_id TEXT REFERENCES routes_3d(route_id) ON DELETE SET NULL,
  dataset_id TEXT REFERENCES dem_datasets(dataset_id) ON DELETE SET NULL
);
INSERT INTO catalog_migrations(version) VALUES(3);
'''


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name=? AND type='table'", (name,),
    ).fetchone() is not None


def catalog_schema_version(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, 'catalog_migrations'):
        raise CatalogSchemaError('缺少 HikingGIS 目录版本记录')
    version = conn.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0]
    if version not in (1, 2, SCHEMA_VERSION):
        raise CatalogSchemaError('不支持的目录版本')
    if version == SCHEMA_VERSION and not _has_table(conn, 'imagery_products'):
        raise CatalogSchemaError('目录版本 3 缺少影像索引表')
    return version


def _apply_migrations(conn: sqlite3.Connection, version: int) -> None:
    # executescript would commit the transaction before running the schema changes.
    for target, script in ((2, _V2_SQL), (3, _V3_SQL)):
        if version >= target:
            continue
        statement = ''
        for line in script.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                conn.execute(statement)
                statement = ''


def _upgrade_connection(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        _apply_migrations(conn, catalog_schema_version(conn))


def _backup_catalog(path: Path, backup: Path) -> None:
    if backup.exists():
        raise FileExistsError('迁移备份已存在，拒绝覆盖')
    with tempfile.TemporaryDirectory(dir=backup.parent, prefix='.gpkg-backup-') as temporary:
        candidate = Path(temporary) / 'catalog.gpkg'
        with closing(sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(candidate)) as destination:
                source.backup(destination)
        os.link(candidate, backup)


def migrate_catalog(path: Path, backup: Path) -> None:
    """Explicitly back up and upgrade v1/v2; a verified v3 is a no-op."""
    if not path.is_file():
        raise FileNotFoundError('目录数据库不存在')
    with closing(sqlite3.connect(f'{path.resolve().as_uri()}?mode=rw', uri=True)) as conn, conn:
        if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            raise ValueError('不是 GeoPackage 数据库')
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('BEGIN IMMEDIATE')
        current = catalog_schema_version(conn)
        if current == SCHEMA_VERSION:
            return
        # A separate read connection snapshots the database while this transaction
        # holds the writer reservation. Failed DDL keeps the published backup.
        _backup_catalog(path, backup)
        _apply_migrations(conn, current)


def create_catalog(path: Path) -> None:
    """Create a new GeoPackage in an existing directory; refuse existing files."""
    if path.exists():
        raise FileExistsError('目录数据库已存在，拒绝覆盖')
    # OGR creates the standard metadata tables, geometry encoding and RTree.
    # Keep the unfinished database out of its final location until complete.
    temporary = tempfile.TemporaryDirectory(dir=path.parent, prefix='.gpkg-create-')
    candidate = Path(temporary.name) / 'catalog.gpkg'
    raw.write(candidate, np.array([], dtype=object), [np.array([], dtype=object)],
              ['route_id'], layer='route_segments', driver='GPKG', geometry_type='LineString',
              crs='EPSG:4326', layer_options={'SPATIAL_INDEX': 'YES'})
    raw.write(candidate, np.array([], dtype=object), [np.array([], dtype=object)],
              ['dataset_id'], layer='dem_footprints', driver='GPKG', geometry_type='MultiPolygon',
              crs='EPSG:4326', layer_options={'SPATIAL_INDEX': 'YES'})
    conn = sqlite3.connect(candidate)
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.executescript('''
        BEGIN;
        CREATE TABLE catalog_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        INSERT INTO catalog_migrations(version) VALUES(1);
        CREATE TABLE data_sources (source_id TEXT PRIMARY KEY, name TEXT NOT NULL, license TEXT NOT NULL, url TEXT, attribution TEXT, version TEXT);
        CREATE TABLE dem_datasets (dataset_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES data_sources(source_id), sha256 TEXT NOT NULL, relative_path TEXT NOT NULL, horizontal_crs TEXT NOT NULL, vertical_datum TEXT NOT NULL, resolution_m REAL, nodata REAL);
        CREATE TABLE routes_3d (route_id TEXT PRIMARY KEY, name TEXT NOT NULL, source_sha256 TEXT NOT NULL, privacy TEXT NOT NULL);
        CREATE TABLE terrain_products (product_id TEXT PRIMARY KEY, dataset_id TEXT REFERENCES dem_datasets(dataset_id), status TEXT NOT NULL, format TEXT NOT NULL, vertical_datum TEXT NOT NULL);
        CREATE TABLE route_terrain_links (route_id TEXT NOT NULL REFERENCES routes_3d(route_id), product_id TEXT NOT NULL REFERENCES terrain_products(product_id), PRIMARY KEY(route_id,product_id));
        CREATE TABLE processing_jobs (job_id TEXT PRIMARY KEY, route_id TEXT REFERENCES routes_3d(route_id), status TEXT NOT NULL, parameters_json TEXT NOT NULL);
        CREATE TABLE tin_models (tin_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES dem_datasets(dataset_id), vertex_count INTEGER NOT NULL, triangle_count INTEGER NOT NULL, vertical_datum TEXT NOT NULL);
        CREATE TABLE terrain_tiles (product_id TEXT NOT NULL REFERENCES terrain_products(product_id), scheme TEXT NOT NULL, z INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, PRIMARY KEY(product_id,scheme,z,x,y));
        COMMIT;
        ''')
        _upgrade_connection(conn)
    finally:
        conn.close()
    os.link(candidate, path)  # Atomic create; fails rather than replacing an existing file.
    temporary.cleanup()


def connect_catalog(path: Path, *, timeout: float = 5.0, read_only: bool = False) -> sqlite3.Connection:
    """Open only an existing recognised catalogue; never create on access."""
    mode = 'ro' if read_only else 'rw'
    conn = sqlite3.connect(f'{path.resolve().as_uri()}?mode={mode}', uri=True, timeout=timeout)
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            raise ValueError('不是 GeoPackage 数据库')
        if catalog_schema_version(conn) < 2:
            raise CatalogSchemaError('不支持的目录版本')
        return conn
    except Exception:
        conn.close()
        raise
