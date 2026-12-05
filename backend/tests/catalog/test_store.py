import sqlite3

import pytest
import numpy as np
from pyogrio import raw
from shapely.geometry import LineString
from shapely import from_wkb, to_wkb

from app.catalog.store import APPLICATION_ID, SCHEMA_VERSION, connect_catalog, create_catalog, migrate_catalog
from app.catalog.footprints import (dataset_dependencies, delete_dataset, find_dems, get_dataset,
                                    list_datasets, register_dem, update_dataset_label)


def test_create_and_reopen_without_overwrite(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    assert conn.execute('PRAGMA application_id').fetchone()[0] == APPLICATION_ID
    assert conn.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0] == SCHEMA_VERSION
    conn.close()
    with pytest.raises(FileExistsError):
        create_catalog(path)


def test_foreign_keys_and_missing_file(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    with pytest.raises(sqlite3.OperationalError):
        connect_catalog(path)
    create_catalog(path)
    conn = connect_catalog(path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO dem_datasets(dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum,resolution_m,nodata) VALUES ('d','missing','hash','path','EPSG:4326','unknown',30,NULL)")
    conn.close()


def test_ogr_geometry_roundtrip_and_spatial_index(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    geometry = LineString([(0, 0), (0.01, 0.01)])
    raw.write(path, np.array([to_wkb(geometry)], dtype=object),
              [np.array(['test-route'], dtype=object)], ['route_id'],
              layer='route_segments', driver='GPKG', geometry_type='LineString',
              crs='EPSG:4326', append=True)
    meta, _, geoms, fields = raw.read(path, layer='route_segments', bbox=(-1, -1, 1, 1))
    assert meta['crs'] == 'EPSG:4326'
    assert from_wkb(geoms[0]).equals(geometry)
    assert fields[0][0] == 'test-route'
    conn = connect_catalog(path)
    assert conn.execute('SELECT count(*) FROM rtree_route_segments_geom').fetchone()[0] == 1
    conn.close()


def test_dem_registration_is_atomic_and_ogr_readable(tmp_path):
    from shapely.geometry import box
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    conn.execute("INSERT INTO data_sources(source_id,name,license) VALUES ('s','synthetic','test')")
    conn.commit()
    args = dict(dataset_id='d', source_id='s', sha256='a' * 64, relative_path='data/a.tif',
                horizontal_crs='EPSG:4326', vertical_datum='EGM2008', resolution_m=30,
                nodata=None, footprint=box(1, 2, 3, 4))
    register_dem(conn, **args)
    assert find_dems(conn, (2, 3, 4, 5)) == ['d']
    assert find_dems(conn, (10, 10, 11, 11)) == []
    with pytest.raises(sqlite3.IntegrityError):
        register_dem(conn, **args)
    assert conn.execute('SELECT count(*) FROM dem_footprints').fetchone()[0] == 1
    for changes in ({'dataset_id': 'bad', 'relative_path': '../secret'},
                    {'dataset_id': 'bad', 'sha256': 'bad'},
                    {'dataset_id': 'bad', 'vertical_datum': ''},
                    {'dataset_id': 'bad', 'source_id': 'unknown'}):
        with pytest.raises(ValueError):
            register_dem(conn, **{**args, **changes})
    assert conn.execute('SELECT count(*) FROM dem_datasets').fetchone()[0] == 1
    conn.close()
    _, _, geometries, _ = raw.read(path, layer='dem_footprints')
    assert from_wkb(geometries[0]).equals(args['footprint'])


def test_catalog_v1_migration_preserves_records_and_requires_fresh_backup(tmp_path, monkeypatch):
    import app.catalog.store as store
    path, backup = tmp_path / 'catalog.gpkg', tmp_path / 'before.gpkg'
    upgrade = store._upgrade_connection
    monkeypatch.setattr(store, '_upgrade_connection', lambda _conn: None)
    create_catalog(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO data_sources(source_id,name,license) VALUES ('s','before','test')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(store, '_upgrade_connection', upgrade)
    migrate_catalog(path, backup)
    conn = connect_catalog(path)
    assert conn.execute("SELECT name FROM data_sources WHERE source_id='s'").fetchone() == ('before',)
    assert conn.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0] == SCHEMA_VERSION
    conn.close()
    old = sqlite3.connect(backup)
    assert old.execute('SELECT max(version) FROM catalog_migrations').fetchone()[0] == 1
    old.close()
    with pytest.raises(FileExistsError):
        migrate_catalog(path, backup)
    migrate_catalog(path, tmp_path / 'again.gpkg')
    conn = connect_catalog(path)
    assert conn.execute('SELECT count(*) FROM catalog_migrations WHERE version=2').fetchone()[0] == 1
    conn.close()


def test_dem_metadata_and_reference_protection_survive_reopen(tmp_path):
    from shapely.geometry import box
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    conn.execute("INSERT INTO data_sources(source_id,name,license) VALUES ('s','source','test')")
    conn.commit()
    register_dem(conn, dataset_id='d', source_id='s', sha256='a' * 64, relative_path='data/a.tif',
                 horizontal_crs='EPSG:4326', vertical_datum='EGM2008', resolution_m=30,
                 nodata=None, footprint=box(1, 2, 3, 4))
    update_dataset_label(conn, 'd', '测试 DEM')
    conn.execute("INSERT INTO terrain_products(product_id,dataset_id,status,format,vertical_datum) VALUES ('p','d','ready','mesh','EGM2008')")
    conn.commit()
    conn.close()
    conn = connect_catalog(path)
    assert get_dataset(conn, 'd')['display_name'] == '测试 DEM'
    assert len(list_datasets(conn)) == 1
    assert dataset_dependencies(conn, 'd')['terrain_products'] == 1
    with pytest.raises(ValueError, match='引用'):
        delete_dataset(conn, 'd', confirmed=True)
    conn.execute("DELETE FROM terrain_products WHERE product_id='p'")
    conn.commit()
    with pytest.raises(ValueError, match='确认'):
        delete_dataset(conn, 'd')
    delete_dataset(conn, 'd', confirmed=True)
    assert list_datasets(conn) == []
    assert find_dems(conn, (1, 2, 3, 4)) == []
    assert conn.execute('SELECT count(*) FROM catalog_audit').fetchone()[0] == 2
    conn.close()
