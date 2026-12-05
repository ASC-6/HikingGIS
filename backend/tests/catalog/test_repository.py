import sqlite3

import pytest
from shapely.geometry import box

from app.catalog.footprints import find_dems, register_dem
from app.catalog.repository import add_route, add_source, delete_dataset, link_route_product, list_datasets, list_sources
from app.catalog.store import connect_catalog, create_catalog


def test_catalog_links_and_reference_protection(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    add_source(conn, source_id='source', name='fixture', license='test')
    register_dem(conn, dataset_id='dem', source_id='source', sha256='a' * 64,
                 relative_path='dem/a.tif', horizontal_crs='EPSG:4326',
                 vertical_datum='EGM2008', resolution_m=30, nodata=None,
                 footprint=box(1, 2, 3, 4))
    assert list_sources(conn)[0]['license'] == 'test'
    assert list_datasets(conn)[0]['dataset_id'] == 'dem'
    add_route(conn, route_id='route', name='fixture', source_sha256='b' * 64, privacy='private')
    with conn:
        conn.execute("INSERT INTO terrain_products (product_id,dataset_id,status,format,vertical_datum) VALUES ('product','dem','ready','mesh','ellipsoid')")
    link_route_product(conn, 'route', 'product')
    with pytest.raises(ValueError, match='引用'):
        delete_dataset(conn, 'dem')
    assert find_dems(conn, (1, 2, 3, 4)) == ['dem']
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM routes_3d WHERE route_id='route'")
    conn.rollback()
    with conn:
        conn.execute("DELETE FROM route_terrain_links WHERE route_id='route'")
        conn.execute("DELETE FROM terrain_products WHERE product_id='product'")
    delete_dataset(conn, 'dem')
    assert not list_datasets(conn)
    assert not find_dems(conn, (1, 2, 3, 4))
    conn.close()


def test_sources_require_license(tmp_path):
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    with pytest.raises(ValueError):
        add_source(conn, source_id='source', name='fixture', license=' ')
    assert not list_sources(conn)
    conn.close()
