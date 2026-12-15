import sqlite3
from contextlib import closing

import pytest

from app.catalog import store


def v2_catalog(path):
    store.create_catalog(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute('DROP TABLE imagery_products')
        conn.execute('DELETE FROM catalog_migrations WHERE version=3')
        conn.execute("INSERT INTO data_sources (source_id,name,license) VALUES('test','合成来源','CC0-1.0')")
        conn.execute("INSERT INTO routes_3d (route_id,name,source_sha256,privacy) VALUES('r','合成路线','hash','private')")
        conn.execute("""INSERT INTO dem_datasets (dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum)
                       VALUES('d','test','hash','data/dem/fixture.tif','EPSG:4326','test')""")
        conn.execute("""INSERT INTO terrain_products (product_id,dataset_id,status,format,vertical_datum)
                       VALUES('dt','d','ready','grid','test')""")
        conn.execute("INSERT INTO catalog_audit (action,object_type,object_id) VALUES('old','terrain_product','dt')")


def test_explicit_v2_backup_upgrade_and_reapply(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    backup = tmp_path / 'backup.gpkg'
    v2_catalog(path)
    before = path.read_bytes()
    with closing(store.connect_catalog(path)) as conn:
        assert store.catalog_schema_version(conn) == 2
        assert conn.execute('SELECT dataset_id FROM dem_datasets').fetchone() == ('d',)
    assert path.read_bytes() == before

    store.migrate_catalog(path, backup)
    with closing(store.connect_catalog(backup, read_only=True)) as conn:
        assert store.catalog_schema_version(conn) == 2
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='imagery_products'").fetchone() is None
    with closing(store.connect_catalog(path, read_only=True)) as conn:
        assert store.catalog_schema_version(conn) == 3
        assert conn.execute('SELECT product_id,dataset_id FROM terrain_products').fetchone() == ('dt', 'd')
        assert conn.execute('SELECT action FROM catalog_audit').fetchone() == ('old',)
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        assert conn.execute('PRAGMA integrity_check').fetchone() == ('ok',)

    migrated = path.read_bytes()
    snapshot = backup.read_bytes()
    store.migrate_catalog(path, backup)
    assert path.read_bytes() == migrated
    assert backup.read_bytes() == snapshot


def test_failing_v3_migration_rolls_back_and_keeps_backup(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    backup = tmp_path / 'backup.gpkg'
    v2_catalog(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute('CREATE TABLE imagery_products (unexpected TEXT)')
        conn.execute("INSERT INTO imagery_products VALUES('untouched')")
    before = path.read_bytes()
    with pytest.raises(sqlite3.OperationalError, match='already exists'):
        store.migrate_catalog(path, backup)
    assert path.read_bytes() == before
    with closing(store.connect_catalog(backup, read_only=True)) as conn:
        assert store.catalog_schema_version(conn) == 2
        assert conn.execute('SELECT unexpected FROM imagery_products').fetchone() == ('untouched',)


def test_v1_upgrades_in_one_transaction_and_preserves_v1_backup(tmp_path, monkeypatch):
    path = tmp_path / 'catalog.gpkg'
    backup = tmp_path / 'backup.gpkg'
    with monkeypatch.context() as patch:
        patch.setattr(store, '_upgrade_connection', lambda conn: None)
        store.create_catalog(path)
    with pytest.raises(store.CatalogSchemaError):
        store.connect_catalog(path)
    store.migrate_catalog(path, backup)
    with closing(sqlite3.connect(backup)) as conn:
        assert store.catalog_schema_version(conn) == 1
    with closing(store.connect_catalog(path)) as conn:
        assert conn.execute('SELECT version FROM catalog_migrations ORDER BY version').fetchall() == [(1,), (2,), (3,)]


def test_v1_failed_v3_rolls_back_v2_ddl(tmp_path, monkeypatch):
    path = tmp_path / 'catalog.gpkg'
    backup = tmp_path / 'backup.gpkg'
    with monkeypatch.context() as patch:
        patch.setattr(store, '_upgrade_connection', lambda conn: None)
        store.create_catalog(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute('CREATE TABLE imagery_products (legacy INTEGER)')
    before = path.read_bytes()
    with pytest.raises(sqlite3.OperationalError, match='already exists'):
        store.migrate_catalog(path, backup)
    assert path.read_bytes() == before
    with closing(sqlite3.connect(path)) as conn:
        assert store.catalog_schema_version(conn) == 1
        columns = {column[1] for column in conn.execute('PRAGMA table_info(data_sources)')}
        assert 'acquired_on' not in columns and 'restrictions' not in columns


def test_v2_backup_is_never_overwritten(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    backup = tmp_path / 'backup.gpkg'
    v2_catalog(path)
    before = path.read_bytes()
    backup.write_bytes(b'preexisting backup')
    with pytest.raises(FileExistsError):
        store.migrate_catalog(path, backup)
    assert path.read_bytes() == before
    assert backup.read_bytes() == b'preexisting backup'


def test_imagery_foreign_keys_are_optional_but_only_reference_valid_registrations(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    v2_catalog(path)
    store.migrate_catalog(path, tmp_path / 'backup.gpkg')
    with closing(store.connect_catalog(path)) as conn, conn:
        fields = """INSERT INTO imagery_products
                    (product_id,source_id,kind,acquired_on,created_at,relative_path,west,south,east,north,
                     manifest_sha256,files_json,display_json,route_id,dataset_id)
                    VALUES(?,'test','local_geotiff','2026-01-02','2026-01-03',?,10,20,11,21,?,'{}','{}',?,?)"""
        with pytest.raises(sqlite3.IntegrityError, match='FOREIGN KEY'):
            conn.execute(fields, ('unproven', 'data/imagery/missing', 'f' * 64, 'missing', None))
        conn.execute(fields, ('none', 'data/imagery/none', 'f' * 64, None, None))
        conn.execute(fields, ('linked', 'data/imagery/linked', 'f' * 64, 'r', 'd'))
        conn.execute("DELETE FROM routes_3d WHERE route_id='r'")
        conn.execute("DELETE FROM terrain_products WHERE product_id='dt'")
        conn.execute("DELETE FROM dem_datasets WHERE dataset_id='d'")
        assert conn.execute("SELECT route_id,dataset_id FROM imagery_products WHERE product_id='linked'").fetchone() == (None, None)
