"""Only isolated temporary GeoPackages and synthetic index files are touched."""
import hashlib
import json

import pytest

from app.catalog.store import connect_catalog, create_catalog
from app.terrain.product_cache import cleanup_unreferenced_indexes, inspect_cache_indexes


def _entry(root, key, product, *, valid=True):
    recipe = {'dataset_id': 'd', 'source_sha256': 'a' * 64, 'source_version': 'v1',
              'vertical_datum': 'ellipsoid', 'horizontal_crs': 'EPSG:4326', 'provider_version': 'local',
              'product_version': 'v1', 'format': 'mesh', 'tile_scheme': 'whole_mesh',
              'algorithm_version': 'v1', 'recipe_sha256': 'b' * 64}
    path = root / 'cache' / 'product-index' / key / f'{product}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'schema': 1, 'cache_key': key, 'product_id': product, 'recipe': recipe}
    path.write_text(json.dumps(data) if valid else '{', encoding='utf-8')
    return path


def test_explicit_selection_hash_recheck_protection_and_audit(tmp_path):
    create_catalog(tmp_path / 'catalog.gpkg')
    conn = connect_catalog(tmp_path / 'catalog.gpkg')
    with conn:
        conn.execute("INSERT INTO terrain_products(product_id,status,format,vertical_datum) VALUES('kept','ready','mesh','ellipsoid')")
        conn.execute("INSERT INTO processing_jobs(job_id,status,parameters_json) VALUES('j','failed',?)",
                     (json.dumps({'nested': {'product_id': 'jobref'}}),))
    referenced = _entry(tmp_path, 'c' * 64, 'kept')
    jobref = _entry(tmp_path, 'd' * 64, 'jobref')
    stale = _entry(tmp_path, 'e' * 64, 'stale')
    malformed = _entry(tmp_path, 'f' * 64, 'unknown', valid=False)
    sentinel = tmp_path / 'source.tif'
    sentinel.write_bytes(b'original source')
    status = inspect_cache_indexes(conn, tmp_path)
    assert status['counts'] == {'referenced': 2, 'unreferenced': 1, 'needs_review': 1}
    wanted = next(item for item in status['indexes'] if item['status'] == 'unreferenced')
    selection = {'index_id': wanted['index_id'], 'sha256': wanted['sha256']}
    with pytest.raises(ValueError):
        cleanup_unreferenced_indexes(conn, tmp_path, [selection], confirmed=False)
    protected = next(item for item in status['indexes'] if item['status'] == 'referenced')
    with pytest.raises(ValueError):
        cleanup_unreferenced_indexes(conn, tmp_path,
            [{'index_id': protected['index_id'], 'sha256': protected['sha256']}], confirmed=True)
    original = stale.read_bytes()
    stale.write_bytes(original + b' ')
    with pytest.raises(ValueError, match='已变化'):
        cleanup_unreferenced_indexes(conn, tmp_path, [selection], confirmed=True)
    stale.write_bytes(original)
    result = cleanup_unreferenced_indexes(conn, tmp_path, [selection], confirmed=True)
    assert result['removed'] == 1 and result['failed_index_ids'] == [] and not stale.exists()
    assert all(path.exists() for path in (referenced, jobref, malformed, sentinel))
    assert sentinel.read_bytes() == b'original source'
    assert [r[0] for r in conn.execute("SELECT action FROM catalog_audit WHERE object_type='cache_index' ORDER BY id")] == ['cleanup_intent', 'cleanup_complete']
    assert conn.execute('SELECT count(*) FROM terrain_products').fetchone()[0] == 1
    conn.close()


def test_unknown_job_state_and_invalid_root_fail_closed(tmp_path):
    create_catalog(tmp_path / 'catalog.gpkg')
    conn = connect_catalog(tmp_path / 'catalog.gpkg')
    item = _entry(tmp_path, 'c' * 64, 'orphan')
    with conn:
        conn.execute("INSERT INTO processing_jobs(job_id,status,parameters_json) VALUES('j','running','{')")
    status = inspect_cache_indexes(conn, tmp_path)
    assert status['counts']['needs_review'] == 1
    with pytest.raises(ValueError):
        cleanup_unreferenced_indexes(conn, tmp_path,
            [{'index_id': status['indexes'][0]['index_id'], 'sha256': hashlib.sha256(item.read_bytes()).hexdigest()}], confirmed=True)
    other = tmp_path / 'elsewhere'
    other.mkdir()
    with pytest.raises(ValueError):
        inspect_cache_indexes(conn, tmp_path, index_root=other)
    assert item.exists()
    conn.close()


def test_directory_path_reference_protects_even_with_different_product_id(tmp_path):
    create_catalog(tmp_path / 'catalog.gpkg')
    conn = connect_catalog(tmp_path / 'catalog.gpkg')
    item = _entry(tmp_path, 'c' * 64, 'orphan')
    relative = item.relative_to(tmp_path).as_posix()
    with conn:
        conn.execute("INSERT INTO terrain_products(product_id,status,format,vertical_datum,relative_path) VALUES('actual','ready','mesh','ellipsoid',?)", (relative,))
    result = inspect_cache_indexes(conn, tmp_path)
    assert result['counts']['referenced'] == 1
    with pytest.raises(ValueError):
        cleanup_unreferenced_indexes(conn, tmp_path, [{'index_id': relative, 'sha256': hashlib.sha256(item.read_bytes()).hexdigest()}], confirmed=True)
    assert item.exists()
    conn.close()
