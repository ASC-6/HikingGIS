import hashlib
import json
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.catalog import api as catalog_api
from app.catalog.imagery import ImageryCatalog
from app.main import app
from app.sentinel_api import make_router
from app.sentinel_jobs import Store
from test_local_geotiff import META, client, items, tiff, upload


def test_recover_after_publish_before_sqlite_commit(tmp_path, monkeypatch):
    api = client(tmp_path)
    data = tiff()
    original = ImageryCatalog.register
    with monkeypatch.context() as patch:
        def fail_register(self, identifier, **kwargs):
            raise HTTPException(503, detail={'code': 'SIMULATED_BUSY', 'message': 'isolated fixture failure'})

        patch.setattr(ImageryCatalog, 'register', fail_register)
        result = upload(api, data)
        assert result.status_code == 503
    assert items(api) == []
    [folder] = list((tmp_path / 'products').iterdir())
    original_bytes = (folder / 'manifest.json').read_bytes()
    assert not list((tmp_path / '.staging').iterdir())
    result = upload(client(tmp_path), data)
    assert result.json() == {'id': folder.name, 'duplicate': True, 'recovered': True}
    assert original is ImageryCatalog.register
    assert len(items(api)) == 1
    assert (folder / 'manifest.json').read_bytes() == original_bytes
    with sqlite3.connect(tmp_path / 'catalog.gpkg') as conn:
        result = conn.execute("SELECT count(*) FROM catalog_audit WHERE object_type='imagery'").fetchone()
        assert result == (1,)


def test_one_query_source_and_unavailable_files(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setattr(catalog_api, 'PROJECT_ROOT', root)
    path = root / 'data/catalog/hikinggis.gpkg'
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', path)
    from app.catalog.store import create_catalog
    path.parent.mkdir(parents=True)
    create_catalog(path)
    isolated = FastAPI()
    isolated.include_router(catalog_api.router)
    isolated.include_router(make_router({}, store=Store(root / 'data/remote_sensing/sentinel-l2a')))
    api = TestClient(isolated)
    data = tiff()
    result = upload(api, data)
    assert result.status_code == 200
    product = result.json()['id']
    [contract] = api.get('/api/catalog/imagery').json()['products']
    assert contract == items(api)[0] == api.get(f'/api/catalog/imagery/{product}').json()
    assert contract['route_id'] is None and contract['dataset_id'] is None
    with sqlite3.connect(path) as conn:
        source, license_text, raw = conn.execute('''
            SELECT s.name,s.license,i.files_json FROM imagery_products i JOIN data_sources s USING(source_id)
            WHERE product_id=?''', (product,)).fetchone()
    assert source == META['source'] and license_text == META['license']
    expected = json.loads(raw)
    assert expected['source.tif']['sha256'] == hashlib.sha256(data).hexdigest()
    assert expected == contract['files']
    folder = root / contract['relative_path']
    layer = folder / 'display.png'
    previous = layer.read_bytes()
    layer.rename(layer.with_suffix('.held'))
    verify = api.get(contract['image_url'])
    assert verify.status_code == 409
    assert api.get(f'/api/catalog/imagery/{product}').json()['availability'] == 'missing'
    assert items(api)[0]['files_present'] is False
    layer.write_bytes(b'\0' * len(previous))
    row = items(api)[0]
    assert row['availability'] == 'checksum_mismatch'
    assert row['id'] == product and row['files'] == expected
    assert api.get(contract['image_url']).status_code == 409
    layer.write_bytes(previous)
    assert items(api)[0]['availability'] == 'ready'
    assert api.get(contract['image_url']).content == previous


def test_backfill_idempotence_and_explicit_conflict(tmp_path):
    index = ImageryCatalog(tmp_path, tmp_path / 'catalog.gpkg', tmp_path / 'products')
    api = client(tmp_path)
    identifier = upload(api, tiff()).json()['id']
    folder = tmp_path / 'products' / identifier
    manifest = folder / 'manifest.json'
    with sqlite3.connect(index.path) as conn:
        conn.execute('DELETE FROM imagery_products')
    assert not items(api)
    assert index.backfill() == [{'id': identifier, 'result': 'registered', 'availability': 'ready'}]
    assert index.backfill() == [{'id': identifier, 'result': 'unchanged', 'availability': 'ready'}]
    before = items(api)[0]['manifest_sha256']
    data = json.loads(manifest.read_bytes())
    data['created'] = '2026-12-10T18:30:09Z'
    modified = json.dumps(data).encode()
    manifest.write_bytes(modified)
    [error] = index.backfill()
    assert error['code'] == 'IMAGERY_CATALOG_CONFLICT'
    assert manifest.read_bytes() == modified
    [preserved] = items(api)
    assert preserved['manifest_sha256'] == before and preserved['availability'] == 'checksum_mismatch'


def test_v2_queries_need_explicit_migration(tmp_path, monkeypatch):
    path = tmp_path / 'catalog.gpkg'
    client(tmp_path)
    monkeypatch.setattr(catalog_api, 'CATALOG_PATH', path)
    with sqlite3.connect(path) as conn:
        conn.execute('DROP TABLE imagery_products')
        conn.execute('DELETE FROM catalog_migrations WHERE version=3')
    api = TestClient(app)
    assert api.get('/api/catalog/status').json()['schema_version'] == 2
    response = api.get('/api/catalog/imagery')
    assert response.status_code == 409
    assert response.json()['code'] == 'IMAGERY_CATALOG_MIGRATION_REQUIRED'
    assert not list(tmp_path.glob('products/*'))
