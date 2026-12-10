"""Minimal GeoPackage catalogue, created explicitly and never silently replaced."""
from __future__ import annotations

import sqlite3
import tempfile
import os
from pathlib import Path

import numpy as np
from pyogrio import raw

APPLICATION_ID = 0x47504B47
SCHEMA_VERSION = 2


class CatalogSchemaError(ValueError):
    """The file is a GeoPackage but its HikingGIS schema is unsupported."""


def _upgrade_connection(conn: sqlite3.Connection) -> None:
    """Apply the v1-to-v2 migration in a single explicit transaction."""
    version = conn.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version != 1:
        raise ValueError('不支持的目录版本')
    try:
        conn.executescript('''
        BEGIN IMMEDIATE;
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
        COMMIT;
        ''')
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def migrate_catalog(path: Path, backup: Path) -> None:
    """Explicitly back up and migrate a v1 catalogue without replacing files."""
    if not path.is_file():
        raise FileNotFoundError('目录数据库不存在')
    # Exclusive create prevents overwriting existing backups, including on failure.
    with backup.open('xb'):
        pass
    source = sqlite3.connect(f'{path.resolve().as_uri()}?mode=rw', uri=True)
    destination = None
    try:
        if source.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            raise ValueError('不是 GeoPackage 数据库')
        destination = sqlite3.connect(backup)
        source.backup(destination)
        destination.close()
        destination = None
        source.execute('PRAGMA foreign_keys=ON')
        _upgrade_connection(source)
    finally:
        if destination is not None:
            destination.close()
        source.close()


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
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_migrations' AND type='table'").fetchone():
            raise CatalogSchemaError('缺少 HikingGIS 目录版本记录')
        version = conn.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0]
        if version != SCHEMA_VERSION:
            raise CatalogSchemaError('不支持的目录版本')
        return conn
    except Exception:
        conn.close()
        raise
