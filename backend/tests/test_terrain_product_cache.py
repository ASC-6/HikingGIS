"""Synthetic cache fixtures only; no real route or elevation data."""
import hashlib

import pytest

from app.catalog.store import connect_catalog, create_catalog
from app.terrain.product_cache import (grid_route_cache_key, lookup_product, lookup_shared_tile, lookup_tile,
                                       register_cache_entry, registered_grid_recipe, reuse_registered_grid)


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def catalog(tmp_path):
    path = tmp_path / 'fixture.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    (tmp_path / 'products').mkdir()
    (tmp_path / 'products' / 'manifest.json').write_bytes(b'product')
    (tmp_path / 'products' / 'tile.terrain').write_bytes(b'tile')
    with conn:
        conn.execute("INSERT INTO data_sources(source_id,name,license,version) VALUES ('src','test','test','v1')")
        conn.execute("INSERT INTO dem_datasets(dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum,resolution_m) VALUES ('dem','src',?,'source/test.tif','EPSG:4326','ellipsoid',30)", ('a' * 64,))
        conn.execute("INSERT INTO terrain_products(product_id,dataset_id,status,format,vertical_datum,relative_path,sha256,product_version,horizontal_crs) VALUES ('prod','dem','ready','mesh','ellipsoid','products/manifest.json',?,'v2','EPSG:4326')", (digest(b'product'),))
        conn.execute("INSERT INTO terrain_tiles(product_id,scheme,z,x,y,relative_path,sha256,status) VALUES ('prod','tms',1,2,3,'products/tile.terrain',?,'ready')", (digest(b'tile'),))
    yield conn, tmp_path
    conn.close()


def recipe():
    return dict(dataset_id='dem', source_sha256='a' * 64, source_version='v1', vertical_datum='ellipsoid',
                horizontal_crs='EPSG:4326', provider_version='local-only', product_version='v2',
                format='mesh', tile_scheme='tms', algorithm_version='alg1', recipe_sha256='b' * 64)


def test_product_and_shared_tile_hit_survive_reopen(catalog):
    conn, root = catalog
    key = 'c' * 64
    register_cache_entry(conn, root, key, 'prod', recipe())
    register_cache_entry(conn, root, key, 'prod', recipe())  # safe retry
    assert lookup_product(conn, root, key, recipe()) == 'prod'
    assert lookup_tile(conn, root, key, recipe(), 1, 2, 3) == 'products/tile.terrain'
    # Independent of a second route's own cache key, but only with identical recipe.
    assert lookup_shared_tile(conn, root, recipe(), 1, 2, 3) == 'products/tile.terrain'
    other = connect_catalog(root / 'fixture.gpkg')
    assert lookup_product(other, root, key, recipe()) == 'prod'
    other.close()


def test_version_recipe_or_hash_changes_are_misses_and_never_delete(catalog):
    conn, root = catalog
    key = 'c' * 64
    register_cache_entry(conn, root, key, 'prod', recipe())
    for change in ({'source_version': 'v2'}, {'vertical_datum': 'EGM2008'},
                   {'provider_version': 'other'}, {'recipe_sha256': 'd' * 64}, {'tile_scheme': 'xyz'}):
        assert lookup_product(conn, root, key, {**recipe(), **change}) is None
        assert lookup_shared_tile(conn, root, {**recipe(), **change}, 1, 2, 3) is None
    (root / 'products' / 'tile.terrain').write_bytes(b'changed')
    assert lookup_shared_tile(conn, root, recipe(), 1, 2, 3) is None
    assert (root / 'products' / 'tile.terrain').read_bytes() == b'changed'
    (root / 'products' / 'manifest.json').write_bytes(b'changed')
    assert lookup_product(conn, root, key, recipe()) is None
    assert conn.execute('SELECT count(*) FROM terrain_products').fetchone()[0] == 1


def test_reject_missing_recipe_unknown_product_and_unready_product(catalog):
    conn, root = catalog
    with pytest.raises(ValueError):
        register_cache_entry(conn, root, 'c' * 64, 'prod', {k: v for k, v in recipe().items() if k != 'recipe_sha256'})
    with pytest.raises(ValueError):
        register_cache_entry(conn, root, 'c' * 64, 'unknown', recipe())
    with conn:
        conn.execute("UPDATE terrain_products SET status='failed' WHERE product_id='prod'")
    with pytest.raises(ValueError):
        register_cache_entry(conn, root, 'c' * 64, 'prod', recipe())
    assert conn.execute('SELECT count(*) FROM terrain_products').fetchone()[0] == 1


def test_registered_full_grid_cache_validates_manifest_source_and_restarts(tmp_path):
    import json

    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    from app.catalog.products import register_mesh
    from app.terrain.dem_surface import build_surface

    db = tmp_path / 'catalog.gpkg'
    create_catalog(db)
    conn = connect_catalog(db)
    source = tmp_path / 'data/dem/source.tif'
    source.parent.mkdir(parents=True)
    with rasterio.open(source, 'w', driver='GTiff', width=3, height=3, count=1,
                       dtype='float32', crs='EPSG:4326', transform=from_origin(1, 2, .01, .01), nodata=-9999) as raster:
        raster.write(np.zeros((3, 3), dtype='float32'), 1)
    datum = 'WGS84 ellipsoidal height, metres'
    surface = build_surface(source, vertical_datum=datum)
    output = tmp_path / 'data/terrain/product.json'
    output.parent.mkdir(parents=True)
    payload = json.dumps(surface).encode()
    output.write_bytes(payload)
    manifest = {k: surface[k] for k in ('format', 'source_sha256', 'horizontal_crs', 'vertical_datum',
                                         'stride_pixels', 'nodata', 'valid_pixels', 'sampling')}
    manifest.update(artifact=output.name, sha256=digest(payload), size_bytes=len(payload),
                    vertices=len(surface['vertices']), triangles=len(surface['triangles']), generator_version='v1')
    manifest_path = output.with_name(output.name + '.manifest.json')
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    with conn:
        conn.execute("INSERT INTO data_sources(source_id,name,license,version) VALUES('s','fixture','test','v1')")
        conn.execute("INSERT INTO dem_datasets(dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum,resolution_m) VALUES('dem','s',?,'data/dem/source.tif','EPSG:4326',?,30)", (surface['source_sha256'], datum))
    register_mesh(conn, tmp_path, product_id='grid', dataset_id='dem',
                  relative_path='data/terrain/product.json', product_version='v1')
    options = {'buffer_m': 3000, 'target_resolution_m': 30, 'nodata_policy': 'exclude'}
    route = [[(1.001, 1.999), (1.002, 1.998)]]
    recipe = registered_grid_recipe(conn, tmp_path, 'grid', parameters=options)
    key = grid_route_cache_key(route, recipe)
    first = reuse_registered_grid(conn, tmp_path, output.parent, key, 'grid', parameters=options)
    assert first['cache_hit'] is False
    assert reuse_registered_grid(conn, tmp_path, output.parent, key, 'grid', parameters=options)['cache_hit'] is True
    conn.close()
    conn = connect_catalog(db)
    assert reuse_registered_grid(conn, tmp_path, output.parent, key, 'grid', parameters=options)['cache_hit'] is True
    changed_recipe = registered_grid_recipe(conn, tmp_path, 'grid', parameters={**options, 'buffer_m': 2000})
    assert grid_route_cache_key(route, changed_recipe) != key
    assert grid_route_cache_key([[(1.003, 1.997)]], recipe) != key
    manifest_path.write_text('{}', encoding='utf-8')
    assert lookup_product(conn, tmp_path, key, recipe, index_root=output.parent) is None
    with pytest.raises(ValueError, match='校验失败'):
        reuse_registered_grid(conn, tmp_path, output.parent, key, 'grid', parameters=options)
    assert source.is_file() and output.is_file()  # no data are removed
    conn.close()
