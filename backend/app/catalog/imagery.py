"""Local imagery index. GeoPackage is the query source; image bytes stay on disk."""
from contextlib import contextmanager
from datetime import date, datetime
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3

from fastapi import HTTPException

from .files import resolve_relative
from .store import CatalogSchemaError, catalog_schema_version, connect_catalog

WAREHOUSE = Path('data/remote_sensing/sentinel-l2a/products')
ID = re.compile(r'[a-f0-9]{32}')
SHA = re.compile(r'[a-f0-9]{64}')
EDGES = ('west', 'south', 'east', 'north')
MAX_MANIFEST_BYTES = 2 * 1024**2
SELECT = """
    SELECT p.*, s.name AS source_name, s.url AS source_reference,
           s.license AS source_license, s.attribution AS source_attribution
    FROM imagery_products p JOIN data_sources s USING (source_id)
"""


def imagery_error(status, code, message):
    return HTTPException(status, detail={'code': code, 'message': message, 'details': {}})


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def qualified_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError('无效文本字段')
    return value


S2_L2A_RGB_V1 = 'sentinel-2-l2a-reflectance-v1'
COG_BANDS = ('B04', 'B03', 'B02')
COG_FILES = {band: f'originals/{band}.tif' for band in COG_BANDS}


def triplet_id(item):
    # Bind the complete immutable product, independent of publication time.
    identity = {k: v for k, v in item.items() if k not in ('id', 'created', 'image_url')}
    return hashlib.sha256(('local-cog-v2:' + canonical(identity)).encode()).hexdigest()[:32]


def validate_triplet(item):
    source = item['local_source']
    scene = qualified_text(item['item_id'])
    assets = item['original_assets']
    if (set(assets) != set(COG_BANDS) or item['parameters']['resampling'] != 'nearest'
            or item['parameters']['band_order'] != list(COG_BANDS)
            or item['bands'] != source['bands']
            or source['source_sha256'] != item['files']['source.tif']['sha256']):
        raise ValueError('三原件与 RGB 派生信息不一致')
    profile = item['parameters'].get('radiometric_profile')
    if profile is not None and (profile != S2_L2A_RGB_V1 or source['sample_type'] != 'rendered_rgb'):
        raise ValueError('Invalid COG triplet radiometric profile')
    for band, name in COG_FILES.items():
        entry = assets[band]
        if (entry['path'] != name or entry['item_id'] != scene or entry['band'] != band
                or not qualified_text(entry['version'])):
            raise ValueError('原件波段、版本、路径或景标识不一致')
    if len({item['files'][name]['sha256'] for name in COG_FILES.values()}) != 3:
        raise ValueError('三个波段不能复用同一原件')
    return triplet_id(item)


def read_manifest(folder):
    with (folder / 'manifest.json').open('rb') as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError('影像清单超过上限')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('影像清单必须为对象')
    if (data['id'] != folder.name or type(data['schema']) is not int or data['schema'] not in (1, 2) or data['status'] != 'ready'
            or data['crs'] != 'EPSG:4326' or data.get('kind') not in (None, 'local_geotiff')):
        raise ValueError('清单身份或格式不一致')
    local = data.get('kind') == 'local_geotiff'
    names = {'display.tif', 'display.png', 'source.tif'} if local else {'display.tif', 'display.png'}
    if data['schema'] == 2:
        if not local:
            raise ValueError('三原件清单必须使用本地影像类型')
        names.update(COG_FILES.values())
    elif 'original_assets' in data:
        raise ValueError('旧版清单不能以描述字段代替原件校验')
    files = data['files']
    if not isinstance(files, dict) or set(files) != names or any(
        not isinstance(spec, dict) or not SHA.fullmatch(spec['sha256']) or type(spec['size_bytes']) is not int or spec['size_bytes'] <= 0
        for spec in files.values()
    ):
        raise ValueError('源件或派生件缺少有效的 SHA-256 或字节数')
    if local:
        source = data['local_source']
        if (not isinstance(source, dict) or not SHA.fullmatch(data['source_metadata_sha256'])
                or hashlib.sha256(canonical(source).encode()).hexdigest() != data['source_metadata_sha256']
                or (source.get('source_sha256') and source['source_sha256'] != files['source.tif']['sha256'])):
            raise ValueError('本地影像来源摘要不一致')
        expected_id = hashlib.sha256(
            f"local-geotiff-v1:{files['source.tif']['sha256']}:{data['source_metadata_sha256']}".encode()
        ).hexdigest()[:32]
        if data['schema'] == 2:
            expected_id = validate_triplet(data)
        if data['id'] != expected_id:
            raise ValueError('本地影像 ID 与来源或源件摘要不一致')
        provenance = tuple(qualified_text(source[key]) for key in ('source', 'license', 'source_reference', 'attribution'))
        date.fromisoformat(source['archived_on'])
        if source.get('acquired_on') != data['acquired'] or source.get('attribution') != data['attribution']:
            raise ValueError('产品日期或署名与来源不一致')
    else:
        provenance = ('Copernicus Data Space Ecosystem', qualified_text(data['license_url']),
                      qualified_text(data['license_url']), qualified_text(data['attribution']))
    bounds = tuple(data['bounds'][key] for key in EDGES)
    if (not all(type(value) in (int, float) and isfinite(value) for value in bounds)
            or not (-180 <= bounds[0] < bounds[2] <= 180 and -90 <= bounds[1] < bounds[3] <= 90)):
        raise ValueError('无效 WGS84 影像范围')
    if (not isinstance(data['bands'], list) or len(data['bands']) != 3
            or not all(qualified_text(v) for v in data['bands'])
            or type(data['valid_pct']) not in (int, float) or not 0 <= data['valid_pct'] <= 100):
        raise ValueError('无效波段或覆盖信息')
    date.fromisoformat(data['acquired'][:10])
    datetime.fromisoformat(data['created'])
    return data, hashlib.sha256(raw).hexdigest(), bounds, provenance


class ImageryCatalog:
    def __init__(self, root: Path, path: Path, products: Path | None = None):
        self.root = root.resolve()
        self.path = path
        self.products = (products or self.root / WAREHOUSE).absolute()

    @contextmanager
    def connection(self, *, read_only=False):
        conn = None
        try:
            self.path.stat()
            conn = connect_catalog(self.path, read_only=read_only)
            if catalog_schema_version(conn) < 3:
                raise imagery_error(409, 'IMAGERY_CATALOG_MIGRATION_REQUIRED', '当前空间目录尚未完成影像索引迁移。')
            yield conn
        except FileNotFoundError as exc:
            raise imagery_error(404, 'CATALOG_MISSING', '请先在空间数据目录创建本机 GeoPackage。') from exc
        except CatalogSchemaError as exc:
            raise imagery_error(409, 'IMAGERY_CATALOG_MIGRATION_REQUIRED', '空间目录版本不兼容，无法使用影像索引。') from exc
        except sqlite3.IntegrityError as exc:
            raise imagery_error(409, 'IMAGERY_CATALOG_CONFLICT', '影像登记与已有目录记录冲突，未覆盖。') from exc
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise imagery_error(503, 'IMAGERY_CATALOG_UNAVAILABLE', '影像目录暂无法读取或写入，请检查本机空间目录后重试。') from exc
        finally:
            if conn is not None:
                conn.close()

    def require_catalog(self):
        with self.connection(read_only=True):
            pass

    def folder(self, identifier):
        if not ID.fullmatch(identifier):
            raise imagery_error(404, 'PRODUCT_MISSING', '本地影像产品不存在。')
        relative = (self.products / identifier).relative_to(self.root).as_posix()
        return relative, resolve_relative(self.root, relative)

    def availability(self, relative, manifest_sha, files):
        try:
            expected_files = {'manifest.json': {'sha256': manifest_sha}, **files}
            paths = {name: resolve_relative(self.root, f'{relative}/{name}') for name in expected_files}
            if any(path != self.root / relative / name for name, path in paths.items()):
                return 'checksum_mismatch'
            sizes = {name: path.stat().st_size for name, path in paths.items()}
            for name, expected in expected_files.items():
                if (('size_bytes' in expected and sizes[name] != expected['size_bytes'])
                        or digest(paths[name]) != expected['sha256']):
                    return 'checksum_mismatch'
        except FileNotFoundError:
            return 'missing'
        except (OSError, ValueError):
            return 'checksum_mismatch'
        return 'ready'

    def reject_if_registered(self, identifier):
        with self.connection(read_only=True) as conn:
            if conn.execute('SELECT 1 FROM imagery_products WHERE product_id=?', (identifier,)).fetchone():
                raise imagery_error(409, 'IMAGERY_FILE_MISSING', '该影像已登记但文件目录缺失，请恢复已核验文件。')

    def register(self, identifier, *, expected=None, backfill=False, expected_manifest_sha=None):
        relative, folder = self.folder(identifier)
        try:
            if folder != self.products / identifier:
                raise ValueError('产品目录不能重定向')
            # Validate before following any potentially redirected manifest.
            if resolve_relative(self.root, f'{relative}/manifest.json') != folder / 'manifest.json':
                raise ValueError('影像清单不能重定向')
            item, manifest_sha, bounds, provenance = read_manifest(folder)
            if expected_manifest_sha is not None and manifest_sha != expected_manifest_sha:
                raise imagery_error(409, 'IMAGERY_CATALOG_CONFLICT', '清单与发布回执不符，拒绝补登。')
            files = item['files']
            local = item.get('kind') == 'local_geotiff'
            if expected is not None and (
                    not local or (item['source_metadata_sha256'], files['source.tif']['sha256']) != expected):
                raise imagery_error(409, 'LOCAL_IMAGERY_OCCUPIED', '相同位置已有不同的文件或来源，未覆盖。')
            if ((not backfill or item['schema'] == 2)
                    and self.availability(relative, manifest_sha, files) != 'ready'):
                raise imagery_error(409, 'IMAGERY_FILES_UNVERIFIED', '影像文件缺失或摘要不匹配，恢复后可重试。')
            metadata = {k: v for k, v in item.items() if k not in {
                'id', 'kind', 'created', 'acquired', 'files', 'bounds', 'attribution',
                'image_url', 'license_url', 'local_directory', 'files_present',
            }}
            if local:
                metadata['local_source'] = {k: v for k, v in item['local_source'].items()
                                            if k not in ('source', 'license', 'attribution')}
            serialized = canonical(metadata)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise imagery_error(422, 'IMAGERY_MANIFEST_INVALID', '本地影像清单缺失、损坏或来源字段无效。') from exc
        with self.connection() as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            prior = conn.execute('SELECT relative_path,manifest_sha256 FROM imagery_products WHERE product_id=?',
                                 (identifier,)).fetchone()
            if prior:
                if prior != (relative, manifest_sha):
                    raise imagery_error(409, 'IMAGERY_CATALOG_CONFLICT', '同一影像 ID 的清单与目录登记不一致，未覆盖。')
                return False
            name, license_text, reference, attribution = provenance
            source_url = reference if reference.startswith(('https://', 'http://')) else None
            match = conn.execute('SELECT source_id FROM data_sources WHERE name=? AND license=? AND url IS ? AND attribution=?'
                                 ' ORDER BY source_id LIMIT 1', (name, license_text, source_url, attribution)).fetchone()
            source_id = match[0] if match else 'imagery-' + hashlib.sha256(canonical((name, license_text, source_url, attribution)).encode()).hexdigest()[:32]
            if not match:
                conn.execute('INSERT INTO data_sources(source_id,name,license,url,attribution) VALUES(?,?,?,?,?)',
                             (source_id, name, license_text, source_url, attribution))
            linked = []
            for column, digest_key, sql in (
                ('route_id', 'route_sha256', 'SELECT route_id FROM routes_3d WHERE route_id=? AND source_sha256=?'),
                ('dataset_id', 'dem_sha256', 'SELECT dataset_id FROM dem_datasets WHERE dataset_id=? AND sha256=?'),
            ):
                value, checksum = item.get(column), item.get(digest_key)
                verified = conn.execute(sql, (value, checksum)).fetchone() if isinstance(value, str) and isinstance(checksum, str) else None
                linked.append(verified[0] if verified else None)
            conn.execute('''INSERT INTO imagery_products(
                product_id,source_id,kind,acquired_on,created_at,relative_path,west,south,east,north,
                manifest_sha256,files_json,display_json,route_id,dataset_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (identifier, source_id, 'local_geotiff' if local else 'cdse', item['acquired'], item['created'],
                 relative, *bounds, manifest_sha, canonical(files), serialized, *linked))
            conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES(?,'imagery',?)",
                         ('backfill' if backfill else 'register', identifier))
        return True

    def row(self, identifier):
        self.folder(identifier)
        with self.connection(read_only=True) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(SELECT + ' WHERE p.product_id=?', (identifier,)).fetchone()
        if row is None:
            raise imagery_error(404, 'PRODUCT_MISSING', '本地影像尚未登记到空间目录。')
        return row

    def display(self, row):
        item = json.loads(row['display_json'])
        identifier = row['product_id']
        files = json.loads(row['files_json'])
        state = self.availability(row['relative_path'], row['manifest_sha256'], files)
        item.update(id=identifier, acquired=row['acquired_on'], created=row['created_at'],
                    files=files, bounds={key: row[key] for key in EDGES}, relative_path=row['relative_path'],
                    local_directory=f'products/{identifier}', manifest_sha256=row['manifest_sha256'],
                    source_id=row['source_id'], route_id=row['route_id'], dataset_id=row['dataset_id'],
                    attribution=row['source_attribution'], availability=state, files_present=state == 'ready',
                    image_url=f'/api/sentinel/library/{identifier}/image')
        if row['kind'] == 'local_geotiff':
            item['kind'] = 'local_geotiff'
            item['local_source'].update(source=row['source_name'], license=row['source_license'],
                                        attribution=row['source_attribution'])
        else:
            item['license_url'] = row['source_license']
        return item

    def list(self):
        with self.connection(read_only=True) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(SELECT + ' ORDER BY p.created_at DESC, p.product_id').fetchall()
        return [self.display(row) for row in rows]

    def image(self, identifier):
        row = self.row(identifier)
        files = json.loads(row['files_json'])
        relative = row['relative_path']
        if self.availability(relative, row['manifest_sha256'], files) != 'ready':
            raise imagery_error(409, 'IMAGERY_FILES_UNVERIFIED', '本地影像文件缺失或 SHA-256 校验失败。')
        sha = files['display.png']['sha256']
        try:
            data = resolve_relative(self.root, f'{relative}/display.png').read_bytes()
        except (OSError, ValueError) as exc:
            raise imagery_error(409, 'IMAGERY_FILES_UNVERIFIED', '本地显示影像不可读。') from exc
        if hashlib.sha256(data).hexdigest() != sha:
            raise imagery_error(409, 'IMAGERY_FILES_UNVERIFIED', '读取期间本地显示影像发生变化。')
        return data, sha

    def backfill(self):
        self.require_catalog()
        records = []
        for folder in sorted(self.products.glob('*')):
            if not folder.is_dir() or not ID.fullmatch(folder.name):
                continue
            identifier = folder.name
            try:
                added = self.register(identifier, backfill=True)
                item = self.display(self.row(identifier))
                records.append({'id': identifier, 'result': 'registered' if added else 'unchanged',
                                'availability': item['availability']})
            except HTTPException as exc:
                records.append({'id': identifier, 'result': 'failed', 'code': exc.detail['code'],
                                'message': exc.detail['message']})
        return records
