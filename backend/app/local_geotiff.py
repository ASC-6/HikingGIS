"""Bounded local GeoTIFF ingestion into the existing file-backed product library."""
import base64
from datetime import date
import hashlib
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import numpy as np
import rasterio as rio
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, model_validator
from rasterio.enums import ColorInterp
from rasterio.errors import RasterioError
from starlette.concurrency import run_in_threadpool

from .catalog.imagery import COG_BANDS, COG_FILES, validate_triplet
from .sentinel_catalog import fail
from .sentinel_jobs import atomic_json, digest, now
from .sentinel_processing import write_rgb_display

MAX_UPLOAD = 32 * 1024**2
MAX_METADATA = 2048
MAX_SIDE = 4096
MAX_PIXELS = 4_000_000
SHORT_TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SOURCE_REFERENCE = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class LocalImagerySource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: SHORT_TEXT
    source_id: SHORT_TEXT
    source_reference: SOURCE_REFERENCE
    acquired_on: date
    archived_on: date
    license: SHORT_TEXT
    attribution: SHORT_TEXT
    bands: tuple[SHORT_TEXT, SHORT_TEXT, SHORT_TEXT]
    sample_type: Literal['archived_dn', 'rendered_rgb']
    source_sha256: Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')] | None = None

    @model_validator(mode='after')
    def check_source(self):
        if self.archived_on < self.acquired_on or len({band.casefold() for band in self.bands}) != 3:
            raise ValueError('归档日期不得早于成像日期，RGB 波段说明应互不相同')
        return self


def parse_metadata(header):
    try:
        if not header or len(header) > 4 * ((MAX_METADATA + 2) // 3):
            raise ValueError
        raw = base64.b64decode(header, validate=True)
        if len(raw) > MAX_METADATA:
            raise ValueError
        return LocalImagerySource.model_validate_json(raw.decode('utf-8-sig'))
    except (ValidationError, ValueError) as exc:
        raise fail(422, 'LOCAL_IMAGERY_METADATA',
                   '需要有效的来源 JSON，包含来源、标识、出处、成像与归档日期、许可、署名、RGB 波段顺序及像元类型。') from exc


def read_grid(path: Path):
    with path.open('rb') as stream:
        if stream.read(4) not in {b'II*\x00', b'MM\x00*'}:
            raise fail(422, 'LOCAL_IMAGERY_TIFF', '仅支持普通 GeoTIFF，文件不是可用的 TIFF。')
    with rio.Env(GDAL_PAM_ENABLED='NO', GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_NUM_THREADS='1'):
        with rio.open(path, driver='GTiff') as ds:
            if max(ds.width, ds.height) > MAX_SIDE or ds.width * ds.height > MAX_PIXELS:
                raise fail(413, 'LOCAL_IMAGERY_PIXELS', 'GeoTIFF 超出 4096 像元边长或 400 万像元上限。')
            if ds.crs is None or ds.crs.to_epsg() != 4326:
                raise fail(422, 'LOCAL_IMAGERY_CRS', 'GeoTIFF 必须明确声明 EPSG:4326。')
            t = ds.transform
            west, south, east, north = ds.bounds
            if (not all(isfinite(x) for x in t) or t.b != 0 or t.d != 0 or t.a <= 0 or t.e >= 0
                    or not (-180 <= west < east <= 180 and -90 <= south < north <= 90)):
                raise fail(422, 'LOCAL_IMAGERY_GRID', '仅支持范围有效、北向上且无旋转的 WGS84 网格。')
            if ds.count != 3 or ds.dtypes not in {('uint8',) * 3, ('uint16',) * 3}:
                raise fail(422, 'LOCAL_IMAGERY_BANDS', '仅支持三个同类型的 uint8 或 uint16 波段。')
            if ds.colorinterp not in {
                (ColorInterp.red, ColorInterp.green, ColorInterp.blue),
                (ColorInterp.gray, ColorInterp.undefined, ColorInterp.undefined),
                (ColorInterp.undefined,) * 3,
            }:
                raise fail(422, 'LOCAL_IMAGERY_BANDS', 'TIFF 的颜色解释与声明的 RGB 次序不兼容。')
            if (ds.nodata is None or not isfinite(ds.nodata) or not float(ds.nodata).is_integer()
                    or not 0 <= ds.nodata <= np.iinfo(ds.dtypes[0]).max
                    or any(value != ds.nodata for value in ds.nodatavals)):
                raise fail(422, 'LOCAL_IMAGERY_NODATA', '三个波段必须声明相同且可表示的 NoData。')
            if any(w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS for h, w in ds.block_shapes):
                raise fail(413, 'LOCAL_IMAGERY_PIXELS', 'GeoTIFF 内部块超出读取预算。')
            bands = ds.read()
            valid = (ds.read_masks() > 0).all(axis=0) & (bands != ds.nodata).all(axis=0)
            if not valid.any():
                raise fail(422, 'LOCAL_IMAGERY_EMPTY', 'GeoTIFF 没有三个波段均有效的像元。')
            return bands, valid, t, ds.nodata, ds.colorinterp


async def receive_geotiff(request: Request, store, index):
    source = parse_metadata(request.headers.get('x-hikinggis-imagery-metadata'))
    if request.headers.get('content-type') not in {'image/tiff', 'application/octet-stream'}:
        raise fail(415, 'LOCAL_IMAGERY_TYPE', '请上传本地 GeoTIFF 文件。')
    length = request.headers.get('content-length')
    if length and (not length.isdecimal() or len(length) > 10 or int(length) > MAX_UPLOAD):
        raise fail(413, 'LOCAL_IMAGERY_SIZE', 'GeoTIFF 文件上限为 32 MiB。')
    if not store.local_import_lock.acquire(blocking=False):
        raise fail(409, 'LOCAL_IMAGERY_BUSY', '另一项本地影像导入正在进行，请稍后重试。')
    try:
        await run_in_threadpool(index.require_catalog)
        store.check_disk(MAX_UPLOAD + MAX_PIXELS * 9)
        stages = store.root / '.staging'
        stages.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='local-geotiff-', dir=stages) as staging:
            stage = Path(staging)
            staged = stage / 'source.tif'
            size = 0
            with staged.open('xb') as stream:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise fail(413, 'LOCAL_IMAGERY_SIZE', 'GeoTIFF 文件上限为 32 MiB。')
                    stream.write(chunk)
            sha = await run_in_threadpool(digest, staged)
            if source.source_sha256 and source.source_sha256 != sha:
                raise fail(422, 'LOCAL_IMAGERY_CHECKSUM', 'GeoTIFF 的 SHA-256 与来源 JSON 声明不一致。')
            return await run_in_threadpool(register_geotiff, store, index, stage, source, sha)
    except RasterioError as exc:
        raise fail(422, 'LOCAL_IMAGERY_TIFF', '无法读取 GeoTIFF，请检查文件是否完整且格式受支持。') from exc
    except OSError as exc:
        raise fail(507, 'LOCAL_IMAGERY_STORAGE', '无法在本地影像库登记文件，请检查磁盘空间与权限。') from exc
    finally:
        store.local_import_lock.release()


def register_geotiff(store, index, stage, source, sha, *, triplet=None):
    metadata = source.model_dump(mode='json')
    metadata_bytes = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    metadata_sha = hashlib.sha256(metadata_bytes).hexdigest()
    product_id = hashlib.sha256(f'local-geotiff-v1:{sha}:{metadata_sha}'.encode()).hexdigest()[:32]
    names = ['source.tif', 'display.png', 'display.tif']
    expected = (metadata_sha, sha)
    if triplet is None:
        destination = checked_destination(store, index, product_id)
        if destination.exists():
            inserted = index.register(product_id, expected=expected)
            return {'id': product_id, 'duplicate': True, **({'recovered': True} if inserted else {})}
        index.reject_if_registered(product_id)
    else:
        names.extend(COG_FILES.values())
    bands, valid, transform, nodata, colorinterp = read_grid(stage / 'source.tif')
    if source.sample_type == 'rendered_rgb' and bands.dtype != np.uint8:
        raise fail(422, 'LOCAL_IMAGERY_BANDS', '已渲染 RGB 必须是 uint8；uint16 归档数值应如实声明。')
    bounds, low, high = write_rgb_display(stage, bands, valid, transform, preserve_rgb=source.sample_type == 'rendered_rgb')
    manifest = {
        'schema': 1, 'kind': 'local_geotiff', 'id': product_id, 'status': 'ready', 'created': now(),
        'track_id': None, 'acquired': metadata['acquired_on'], 'attribution': source.attribution,
        'local_source': metadata, 'source_metadata_sha256': metadata_sha,
        'image_url': f'/api/sentinel/library/{product_id}/image',
        'files': {name: {'sha256': sha if name == 'source.tif' else digest(stage / name),
                         'size_bytes': (stage / name).stat().st_size} for name in names},
        'bounds': bounds, 'crs': 'EPSG:4326', 'resolution_degrees': [transform.a, -transform.e],
        'width': bands.shape[2], 'height': bands.shape[1], 'nodata': nodata,
        'bands': list(source.bands), 'valid_pct': 100 * float(valid.mean()),
        'source_dtype': str(bands.dtype), 'color_interpretation': [item.name for item in colorinterp],
        'parameters': {'display': 'rgb8' if source.sample_type == 'rendered_rgb' else 'p2-p98-gamma-0.9',
                       'stretch_dn': [low, high], 'alpha': 'three-valid-bands'},
    }
    if triplet is not None:
        manifest.update(schema=2, item_id=triplet['item_id'], original_assets=triplet['original_assets'])
        manifest['parameters'].update(resampling='nearest', band_order=list(COG_BANDS))
        if triplet.get('radiometric_profile') is not None:
            manifest['parameters']['radiometric_profile'] = triplet['radiometric_profile']
        product_id = validate_triplet(manifest)
        manifest.update(id=product_id, image_url=f'/api/sentinel/library/{product_id}/image')
        destination = checked_destination(store, index, product_id)
        if destination.exists():
            inserted = index.register(product_id, expected=expected)
            return {'id': product_id, 'duplicate': True, **({'recovered': True} if inserted else {})}
        index.reject_if_registered(product_id)
    atomic_json(stage / 'manifest.json', manifest)
    receipt = digest(stage / 'manifest.json')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with store.lock:
        stage.rename(destination)
        try:
            index.register(product_id, expected=expected, expected_manifest_sha=receipt)
        except HTTPException as exc:
            if triplet is not None and isinstance(exc.detail, dict):
                exc.detail['details'] = {'product_id': product_id, 'manifest_sha256': receipt,
                                         'state': 'published_unregistered'}
            raise
    return {'id': product_id, 'duplicate': False}


def checked_destination(store, index, product_id):
    _, destination = index.folder(product_id)
    if destination != store.root.resolve() / 'products' / product_id:
        raise fail(409, 'LOCAL_IMAGERY_OCCUPIED', '本地影像目录位置异常，无法登记。')
    return destination


def inspect_tags(raw):
    # Return only allowlisted metadata. Never infer attribution or dates from a filename.
    try:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'inspect.tif'
            path.write_bytes(raw)
            read_grid(path)
            with rio.Env(GDAL_PAM_ENABLED='NO', GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR'), rio.open(path, driver='GTiff') as ds:
                tags = {k.lower(): v for k, v in ds.tags().items()}
                fields = {k: tags.get(k, '') for k in ('source','source_id','source_reference',
                    'acquired_on','archived_on','license','attribution','sample_type')}
                if fields['sample_type'] not in ('rendered_rgb','archived_dn'):
                    fields['sample_type'] = ''
                fields['bands'] = list(ds.descriptions) if all(ds.descriptions) else (
                    ['red','green','blue'] if ds.colorinterp == (ColorInterp.red,ColorInterp.green,ColorInterp.blue) else [])
                return dict(fields=fields, width=ds.width, height=ds.height, crs=str(ds.crs))
    except (RasterioError, OSError) as exc:
        raise fail(422, 'LOCAL_IMAGERY_TIFF', '无法读取 GeoTIFF 标签，请核对文件') from exc
