import hashlib
import sqlite3

import pytest

from app.catalog.files import publish_bytes, publish_product, reconcile_products, resolve_relative


def test_publication_validates_and_never_overwrites(tmp_path):
    result = publish_bytes(tmp_path, 'products/demo.bin', b'abc', lambda p: p.read_bytes() == b'abc' or pytest.fail())
    assert result['sha256'] == hashlib.sha256(b'abc').hexdigest()
    with pytest.raises(FileExistsError):
        publish_bytes(tmp_path, 'products/demo.bin', b'other')
    assert (tmp_path / 'products/demo.bin').read_bytes() == b'abc'
    assert not list((tmp_path / 'products').glob('.hikinggis-*.tmp'))


def test_invalid_paths_and_failed_validation_leave_no_artifact(tmp_path):
    with pytest.raises(ValueError):
        resolve_relative(tmp_path, '../outside')
    with pytest.raises(ValueError):
        resolve_relative(tmp_path, str(tmp_path / 'absolute'))
    def fail(_path):
        raise ValueError('invalid product')
    with pytest.raises(ValueError):
        publish_bytes(tmp_path, 'products/bad.bin', b'bad', fail)
    assert not (tmp_path / 'products/bad.bin').exists()
    assert not list((tmp_path / 'products').glob('.hikinggis-*.tmp'))


def test_product_manifest_and_registration_failure_recoverable(tmp_path):
    metadata = {'kind': 'tin', 'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84 ellipsoidal',
                'unit': 'm', 'nodata': None, 'source_sha256': 'a' * 64}
    registered = []
    manifest = publish_product(tmp_path, 'products/tin.json', b'{}', metadata, registered.append)
    assert registered == [manifest]
    assert (tmp_path / 'products/tin.json.manifest.json').is_file()
    with pytest.raises(FileExistsError):
        publish_product(tmp_path, 'products/tin.json', b'changed', metadata, registered.append)
    with pytest.raises(ValueError, match='元数据'):
        publish_product(tmp_path, 'products/no.json', b'{}', {}, registered.append)

    def fail(_record):
        raise RuntimeError('database failed')

    with pytest.raises(RuntimeError):
        publish_product(tmp_path, 'products/orphan.json', b'{}', metadata, fail)
    assert (tmp_path / 'products/orphan.json').read_bytes() == b'{}'
    assert (tmp_path / 'products/orphan.json.manifest.json').is_file()
    assert 'registration' in (tmp_path / '.hikinggis-recovery.jsonl').read_text(encoding='utf-8')
    result = reconcile_products(tmp_path, [manifest['artifact']], 'products')
    assert result == {'missing': [], 'hash_mismatch': [], 'unregistered': ['products/orphan.json'],
                      'manifest_missing': [], 'manifest_invalid': [], 'manifest_orphan': []}


def test_reconcile_finds_missing_and_changed_without_removal(tmp_path):
    original = publish_bytes(tmp_path, 'products/existing', b'original')
    missing = {'relative_path': 'products/missing', 'sha256': 'b' * 64}
    (tmp_path / 'products/existing').write_bytes(b'changed')
    result = reconcile_products(tmp_path, [original, missing], 'products')
    assert result['missing'] == ['products/missing']
    assert result['hash_mismatch'] == ['products/existing']
    assert result['manifest_missing'] == ['products/existing', 'products/missing']
    assert (tmp_path / 'products/existing').read_bytes() == b'changed'
    with pytest.raises(ValueError):
        reconcile_products(tmp_path, [{'relative_path': '../elsewhere', 'sha256': 'b' * 64}], 'products')


def test_reconcile_identifies_invalid_and_orphan_manifests(tmp_path):
    metadata = {'kind': 'tin', 'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84',
                'unit': 'm', 'nodata': None, 'source_sha256': 'c' * 64}
    record = publish_product(tmp_path, 'products/data', b'data', metadata, lambda _: None)['artifact']
    (tmp_path / 'products/data.manifest.json').write_text('{}', encoding='utf-8')
    (tmp_path / 'products/lost.manifest.json').write_text('{}', encoding='utf-8')
    result = reconcile_products(tmp_path, [record], 'products')
    assert result['manifest_invalid'] == ['products/data']
    assert result['manifest_orphan'] == ['products/lost.manifest.json']


def test_failed_database_transaction_retains_product_for_recovery(tmp_path):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE artifacts (relative_path TEXT NOT NULL, sha256 TEXT NOT NULL)')
    metadata = {'kind': 'tin', 'horizontal_crs': 'EPSG:4326', 'vertical_datum': 'WGS84',
                'unit': 'm', 'nodata': None, 'source_sha256': 'c' * 64}

    def register_then_fail(manifest):
        with db:
            artifact = manifest['artifact']
            db.execute('INSERT INTO artifacts VALUES (?,?)', (artifact['relative_path'], artifact['sha256']))
            raise RuntimeError('transaction failed')

    with pytest.raises(RuntimeError):
        publish_product(tmp_path, 'products/output', b'data', metadata, register_then_fail)
    assert db.execute('SELECT count(*) FROM artifacts').fetchone()[0] == 0
    assert reconcile_products(tmp_path, [], 'products')['unregistered'] == ['products/output']
    assert (tmp_path / 'products/output').read_bytes() == b'data'
    db.close()


def test_reconcile_ignores_cache_indexes_and_temp_but_reports_orphan_mesh(tmp_path):
    product_dir = tmp_path / 'data/terrain'
    for relative in ('cache/product-index/key/id.json', 'cache/tile-index/recipe/id.json',
                     '.hikinggis-part.tmp', 'pending.tmp', 'surface-poc/grid.json'):
        target = product_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'{}')
    result = reconcile_products(tmp_path, [], 'data/terrain')
    assert result['unregistered'] == ['data/terrain/surface-poc/grid.json']
    assert (product_dir / 'cache/product-index/key/id.json').exists()
