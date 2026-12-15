import json
import sqlite3
from dataclasses import replace

import pytest
import rasterio
from fastapi import HTTPException
from rasterio.shutil import copy as copy_raster

from app.catalog.imagery import COG_BANDS, COG_FILES, ImageryCatalog, digest
from app.cog_triplet import CogAsset, publish_triplet
from app.local_geotiff import LocalImagerySource
from app.sentinel_jobs import Store
from test_local_geotiff import META, client, items, tiff, upload


@pytest.fixture
def scene(tmp_path):
    api = client(tmp_path)
    store = Store(tmp_path)
    index = ImageryCatalog(tmp_path, tmp_path / 'catalog.gpkg', tmp_path / 'products')
    rgb = tmp_path / 'rgb.tif'
    rgb.write_bytes(tiff())
    assets = {}
    with rasterio.open(rgb) as grid:
        for i, band in enumerate(COG_BANDS, 1):
            path = tmp_path / f'{band}.tif'
            raw = tmp_path / 'plane.tif'
            with rasterio.open(raw, 'w', **dict(grid.profile, count=1)) as dst:
                dst.write(grid.read(i), 1)
            copy_raster(raw, path, driver='COG', BLOCKSIZE=128)
            assets[band] = CogAsset(path, 'synthetic', band, 'fixture-1', path.stat().st_size, digest(path))
    source = LocalImagerySource(**META, source_sha256=digest(rgb))
    return api, store, index, dict(item_id='synthetic', assets=assets, rgb=rgb, source=source)


@pytest.mark.parametrize('name', [*COG_FILES.values(), 'source.tif', 'display.png', 'display.tif'])
@pytest.mark.parametrize('fault', ['missing', 'checksum_mismatch'])
def test_each_file_blocks_display_and_registration(scene, name, fault):
    api, store, index, args = scene
    product = publish_triplet(store, index, **args)['id']
    [entry] = items(api)
    assert entry['schema'] == 2 and entry['id'] == product and len(entry['files']) == 6
    path = index.products / product / name
    content = path.read_bytes()
    if fault == 'missing':
        path.unlink()
    else:
        path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    [current] = index.list()
    assert current['availability'] == fault and not current['files_present']
    assert items(api) == [current] and api.get(entry['image_url']).status_code == 409
    assert index.backfill()[0]['code'] == 'IMAGERY_FILES_UNVERIFIED'
    path.write_bytes(content)
    assert items(api) == [entry] and api.get(entry['image_url']).status_code == 200


def test_reconcile_original_manifest_only(scene):
    api, store, index, args = scene
    with sqlite3.connect(index.path) as db:
        db.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON catalog_audit WHEN NEW.object_type='imagery'
                      BEGIN SELECT RAISE(ABORT,'isolated'); END""")
    with pytest.raises(HTTPException) as error:
        publish_triplet(store, index, **args)
    assert error.value.status_code == 409 and not items(api)
    [folder] = index.products.iterdir()
    receipt = digest(folder / 'manifest.json')
    assert error.value.detail['details'] == {
        'product_id': folder.name, 'manifest_sha256': receipt, 'state': 'published_unregistered'}
    snapshots = {f: (f.stat().st_mtime_ns, digest(f)) for f in folder.rglob('*') if f.is_file()}
    assert len(snapshots) == 7
    for a in args['assets'].values():
        a.path.unlink()
    args['rgb'].unlink()
    with sqlite3.connect(index.path) as db:
        assert db.execute('SELECT count(*) FROM data_sources').fetchone()[0] == 0
        db.execute('DROP TRIGGER reject_audit')
    with pytest.raises(HTTPException):
        index.register(folder.name, expected_manifest_sha='f' * 64)
    assert index.register(folder.name, expected_manifest_sha=receipt)
    reopened = ImageryCatalog(index.root, index.path, index.products)
    assert not reopened.register(folder.name, expected_manifest_sha=receipt)
    assert reopened.backfill() == [{'id': folder.name, 'result': 'unchanged', 'availability': 'ready'}]
    assert len(items(client(index.root))) == 1
    assert all((f.stat().st_mtime_ns, digest(f)) == state for f, state in snapshots.items())
    with sqlite3.connect(index.path) as db:
        assert db.execute("SELECT count(*) FROM catalog_audit WHERE object_type='imagery'").fetchone() == (1,)


@pytest.mark.parametrize('field', ['item_id', 'sha256', 'band', 'version', 'size_bytes', 'pixels'])
def test_invalid_input_never_publishes(scene, field):
    api, store, index, args = scene
    assets = args['assets']
    if field == 'pixels':
        a, b = assets['B04'], assets['B02']
        assets['B04'], assets['B02'] = replace(b, band='B04'), replace(a, band='B02')
    else:
        assets['B04'] = replace(assets['B04'], **{field: {'size_bytes': 1, 'version': ''}.get(field, '0' * 64)})
    with pytest.raises(ValueError):
        publish_triplet(store, index, **args)
    assert not items(api) and not list(index.products.glob('*'))


def test_v1_v2_coexist_and_conflict(scene):
    api, store, index, args = scene
    old = upload(api, tiff()).json()['id']
    product = publish_triplet(store, index, **args)['id']
    assert old != product
    assert publish_triplet(store, index, **args)['duplicate']
    rows = {r['id']: r for r in items(client(index.root))}
    assert set(rows) == {old, product} and rows[old]['schema'] == 1
    assert all(api.get(r['image_url']).status_code == 200 for r in rows.values())
    path = index.products / product / 'manifest.json'
    original = json.loads(path.read_bytes())
    for change in ['version', 'path', 'schema', 'size', 'file', 'created']:
        data = json.loads(json.dumps(original))
        if change in ('version', 'path'):
            data['original_assets']['B03'][change] = '../other'
        elif change == 'schema':
            data['schema'] = 1
        elif change == 'size':
            data['files']['originals/B02.tif']['size_bytes'] += 1
        elif change == 'file':
            del data['files']['originals/B04.tif']
        else:
            data['created'] = '2026-01-01T00:00:00Z'
        path.write_text(json.dumps(data), encoding='utf8')
        with pytest.raises(HTTPException) as error:
            index.register(product)
        assert error.value.status_code == (409 if change == 'created' else 422)
        assert api.get(rows[product]['image_url']).status_code == 409
        assert api.get(rows[old]['image_url']).status_code == 200


def test_read_legacy_two_display_files(scene):
    api, store, index, args = scene
    current = publish_triplet(store, index, **args)['id']
    folder = index.products / current
    old = index.products / ('a' * 32)
    old.mkdir()
    local = json.loads((folder / 'manifest.json').read_bytes())
    legacy = {k: local[k] for k in ('bounds', 'crs', 'created', 'acquired', 'bands', 'valid_pct', 'attribution')}
    names = ('display.png', 'display.tif')
    for name in names:
        (old / name).write_bytes((folder / name).read_bytes())
    legacy.update(schema=1, id=old.name, status='ready', license_url='https://example.invalid/fixture',
                  files={name: local['files'][name] for name in names})
    (old / 'manifest.json').write_text(json.dumps(legacy), encoding='utf8')
    assert index.register(old.name)
    reopened = client(index.root)
    entries = {r['id']: r for r in items(reopened)}
    assert set(entries) == {old.name, current}
    assert reopened.get(entries[old.name]['image_url']).content == (old / 'display.png').read_bytes()
    assert all(r['availability'] == 'ready' for r in entries.values())


def test_v1_sentinel_profile_numeric_mask_identity_and_invalid_rgb(tmp_path):
    import numpy as np
    from rasterio.transform import from_origin
    from app.catalog.imagery import S2_L2A_RGB_V1
    from app.cog_triplet import render_sentinel_l2a, verify_pixels

    api = client(tmp_path)
    store = Store(tmp_path)
    index = ImageryCatalog(tmp_path, tmp_path/'catalog.gpkg', tmp_path/'products')
    stage = tmp_path/'staged'
    (stage/'originals').mkdir(parents=True)
    transform = from_origin(2.30, 48.86, .01, .01)
    config = dict(driver='GTiff', width=3, height=2, crs='EPSG:4326', transform=transform, nodata=0)
    triplet = (
        [[1000,2500,6000],[1000, 500, 4000]],
        [[ 500,4000,2500],[   0,1000, 1500]],
        [[4000,1000,2000],[2500,3000, 3000]],
    )
    assets = {}
    raw = tmp_path/'plane.tif'
    for band, dn in zip(COG_BANDS, triplet, strict=True):
        with rasterio.open(raw, 'w', **config, count=1, dtype='uint16') as plane:
            plane.scales = (.0001,)
            plane.offsets = (-.1,)
            plane.write(np.array(dn, dtype='uint16'),1)
        path = stage/COG_FILES[band]
        copy_raster(raw, path, driver='COG', BLOCKSIZE=128)
        assets[band] = CogAsset(path, 'synthetic-s2', band, 'etag-123', path.stat().st_size, digest(path))
    expected = np.array([[[1,128,255],[0,1,255]],
                         [[1,255,128],[0,1,43]],
                         [[255,1,86],[0,170,170]]], dtype='uint8')
    assert np.array_equal(render_sentinel_l2a(stage, (2,3), transform), expected)
    with pytest.raises(ValueError, match='pixel budget'):
        render_sentinel_l2a(stage, (2000,2000), transform)
    with pytest.raises(ValueError, match='profile'):
        verify_pixels(stage, expected, transform, 0)
    with pytest.raises(ValueError, match='exact replay'):
        verify_pixels(stage, expected[::-1], transform, 0, radiometric_profile=S2_L2A_RGB_V1)
    mismask = expected.copy()
    mismask[0,1,0] = 1
    with pytest.raises(ValueError, match='exact replay'):
        verify_pixels(stage, mismask, transform, 0, radiometric_profile=S2_L2A_RGB_V1)

    rgb = tmp_path/'rendered.tif'
    with rasterio.open(rgb, 'w', **config, count=3, dtype='uint8') as image:
        image.write(expected)
    source = LocalImagerySource(**dict(META, sample_type='rendered_rgb'), source_sha256=digest(rgb))
    publish_args = dict(item_id='synthetic-s2', assets=assets, rgb=rgb, source=source)
    with pytest.raises(ValueError, match='Invalid COG triplet radiometric'):
        publish_triplet(store, index, **publish_args, radiometric_profile='other-profile')
    published = publish_triplet(store, index, **publish_args, radiometric_profile=S2_L2A_RGB_V1)
    path = index.products/published['id']/'manifest.json'
    manifest = json.loads(path.read_bytes())
    assert manifest['parameters']['radiometric_profile'] == S2_L2A_RGB_V1
    assert not published['duplicate']
    assert publish_triplet(store, index, **publish_args, radiometric_profile=S2_L2A_RGB_V1)['duplicate']
    with rasterio.open(index.products/published['id']/'display.png') as rendered:
        assert rendered.read(4).tolist() == [[255,255,255],[0,255,255]]
    manifest['parameters']['radiometric_profile'] = 'other-profile'
    path.write_text(json.dumps(manifest), encoding='utf8')
    with pytest.raises(HTTPException) as error:
        index.register(published['id'])
    assert error.value.status_code == 422
