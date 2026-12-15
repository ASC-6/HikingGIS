"""Read-only analysis APIs on an existing catalogue DEM.

Responses include provenance and complete in-memory grids; they are not claimed
to be persisted analysis products until explicitly registered by the caller.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from threading import Lock
from typing import Annotated, Any

import numpy as np
import rasterio
from fastapi import APIRouter, Body, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pyproj.exceptions import ProjError
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.warp import transform, transform_bounds
from shapely.geometry import mapping

from app.catalog import api as catalog_api
from app.catalog.files import resolve_relative
from app.catalog.footprints import get_dataset
from .corridor import slope_landcover_cross
from .artifacts import list_artifacts, read_artifact, save_artifact
from .terrain import cell_areas, observer_mask, read_dem
from .terrain import LineOfSightError, MAX_PIXELS, line_of_sight, terrain_factors, viewshed

router = APIRouter(prefix='/api/landscape', tags=['landscape'])
SCENE_MEDIA_TYPE = 'application/vnd.hikinggis.scene+json'
VIEWSHED_LIMITATIONS = '像元中心直线近似，观察点吸附至像元中心；未考虑地球曲率、大气折射、树木和建筑物，不能作为安全结论。'
ALGORITHMS = {'terrain': 'pixel-centre-central-difference-v1',
              'viewshed': 'discrete-centre-line-v1', 'corridor': 'route-corridor-v1'}
TERRAIN_PARAMETERS = {'relief_window_pixels': 3, 'hillshade_azimuth_deg': 315, 'hillshade_altitude_deg': 45}


class SnapshotMismatch(ValueError):
    pass


def _input_snapshot(kind, item, parameters, **sources):
    return {'kind': kind, 'dataset_id': item['dataset_id'], 'dem_sha256': item['sha256'],
            'algorithm': ALGORITHMS[kind], 'parameters': parameters, **sources}


def _require_same_input(expected, actual):
    if expected != actual or actual is None:
        raise SnapshotMismatch('分析来源或参数已变化，请重新计算后保存。')


def _terrain_input(item):
    return _input_snapshot('terrain', item, {'dataset_id': item['dataset_id'], **TERRAIN_PARAMETERS})



@router.get('/artifacts')
def artifacts():
    conn = catalog_api._connection()
    try:
        return {'artifacts': list_artifacts(conn, catalog_api.PROJECT_ROOT)}
    finally:
        conn.close()


@router.get('/artifacts/{artifact_id}')
def download_artifact(artifact_id: str, accept: Annotated[str | None, Header()] = None):
    conn = catalog_api._connection()
    headers = {'Cache-Control': 'private, no-store', 'Vary': 'Accept'}
    try:
        data, suffix, manifest = read_artifact(conn, catalog_api.PROJECT_ROOT, artifact_id)
        if accept and SCENE_MEDIA_TYPE in (part.strip() for part in accept.split(',')):
            return JSONResponse(_scene_artifact(data, manifest, artifact_id), media_type=SCENE_MEDIA_TYPE, headers=headers)
        return Response(data, media_type='application/json' if suffix == 'json' else 'image/tiff',
                        headers={**headers,
                                 'Content-Disposition': f'attachment; filename="landscape-result.{suffix}"'})
    except KeyError as exc:
        raise HTTPException(404, detail='成果不存在') from exc
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        message = '成果缺失、损坏或缺少三维显示所需的来源信息'
        raise HTTPException(409, detail=message) from exc
    finally:
        conn.close()


class ViewRequest(BaseModel):
    dataset_id: str
    longitude: float
    latitude: float
    observer_height_m: float = 1.7
    target_height_m: float = 0.0
    radius_m: float = 1000.0


class CorridorRequest(BaseModel):
    dataset_id: str
    track_id: str
    buffer_m: float = 500.0


class LineOfSightPoint(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    height_offset_m: float = Field(ge=0, le=100)


class LineOfSightRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    dataset_id: str = Field(min_length=1, max_length=256)
    start: LineOfSightPoint = Field(alias='from')
    end: LineOfSightPoint = Field(alias='to')
    spacing_m: float | None = Field(default=None, gt=0)


def _verified_source(dataset_id: str):
    conn = catalog_api._connection()
    try:
        item = get_dataset(conn, dataset_id)
    finally:
        conn.close()
    if not item or not item['license'] or item['vertical_datum'] != 'WGS84 ellipsoidal height, metres':
        raise ValueError('DEM 不存在或其许可、高程基准未确认')
    path = resolve_relative(catalog_api.PROJECT_ROOT, item['relative_path'])
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != item['sha256']:
            raise ValueError('源 DEM 文件哈希不匹配')
    return item, path


def _verify_unchanged(item, path):
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != item['sha256']:
            raise ValueError('计算期间源 DEM 已变化，结果无效')


def _metadata(raster, item):
    west, south, east, north = transform_bounds(raster.crs, 'EPSG:4326', *raster.bounds, densify_pts=21)
    return {'dataset_id': item['dataset_id'], 'source': item['source_name'], 'license': item['license'],
            'source_sha256': item['sha256'], 'horizontal_crs': str(raster.crs),
            'vertical_datum': item['vertical_datum'], 'width': raster.width, 'height': raster.height,
            'transform': list(raster.transform)[:6], 'bounds_wgs84': {'west': west, 'south': south, 'east': east, 'north': north},
            'pixel_convention': 'pixel-centre', 'persisted': False}


def _scene_artifact(data, raw_manifest, artifact_id):
    manifest = json.loads(raw_manifest)
    if not isinstance(manifest, dict) or manifest.get('artifact_id') != artifact_id or manifest.get('schema') != 1:
        raise ValueError('成果清单无效')
    kind, dataset = manifest.get('kind'), manifest.get('dataset_id')
    provenance = manifest.get('provenance')
    digest = provenance.get('dem_sha256') if isinstance(provenance, dict) else None
    if not isinstance(dataset, str) or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('成果来源无效')
    if kind == 'corridor':
        output = json.loads(data)
        route_hash = provenance.get('route_sha256')
        if (not isinstance(output, dict) or output.get('dataset_id') != dataset or output.get('source_sha256') != digest
                or not isinstance(route_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', route_hash)):
            raise ValueError('走廊来源无效')
        return {'kind': kind, 'result': {**output, 'track_id': route_hash[:16]}}
    if kind != 'viewshed' or provenance.get('algorithm') != 'discrete-centre-line-v1':
        raise ValueError('不支持此成果类型')
    parameters = ViewRequest.model_validate(provenance.get('parameters'))
    source_values = [provenance.get(key) for key in ('dem_source', 'dem_license', 'vertical_datum')]
    if parameters.dataset_id != dataset or not all(isinstance(value, str) and value for value in source_values):
        raise ValueError('视域来源无效')
    with MemoryFile(data) as memory, memory.open() as raster:
        tags = raster.tags()
        if (raster.count != 1 or not raster.crs or raster.width * raster.height > MAX_PIXELS
                or tags.get('source_sha256') != digest or tags.get('algorithm') != provenance['algorithm']):
            raise ValueError('视域栅格或来源无效')
        band = raster.read(1)
        if not np.isin(band, (-2, -1, 0, 1)).all():
            raise ValueError('视域栅格编码无效')
        x, y = transform('EPSG:4326', raster.crs, [parameters.longitude], [parameters.latitude])
        row, col = raster.index(x[0], y[0])
        if not (0 <= row < raster.height and 0 <= col < raster.width and band[row, col] == 1):
            raise ValueError('视域观察位置无效')
        item = {'dataset_id': dataset, 'sha256': digest, 'source_name': provenance['dem_source'],
                'license': provenance['dem_license'], 'vertical_datum': provenance['vertical_datum']}
        return {'kind': kind, 'result': {**_metadata(raster, item), 'persisted': True,
                'algorithm': provenance['algorithm'], 'parameters': parameters.model_dump(),
                'observer_cell': [int(row), int(col)], 'cells': band.tolist(), 'limitations': VIEWSHED_LIMITATIONS}}


def _array(values):
    return [[round(float(v), 3) if math.isfinite(v) else None for v in row] for row in values]


def _geotiff(raster, fields, *, dtype, nodata, tags):
    """Serialize derived bands in memory; no source or catalogue writes."""
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=raster.width, height=raster.height,
                         count=len(fields), dtype=dtype, crs=raster.crs, transform=raster.transform,
                         nodata=nodata, compress='deflate') as result:
            for index, (name, field) in enumerate(fields.items(), 1):
                converted = np.asarray(field, dtype=dtype)
                data = np.where(np.isfinite(converted), converted, nodata).astype(dtype)
                result.write(data, index)
                result.set_band_description(index, name)
            result.update_tags(**tags)
        return memory.read()


@router.get('/terrain/{dataset_id}')
def terrain(dataset_id: str):
    try:
        item, path = _verified_source(dataset_id)
        with rasterio.open(path) as raster:
            fields = terrain_factors(raster)
            _verify_unchanged(item, path)
            return {**_metadata(raster, item), 'algorithm': ALGORITHMS['terrain'],
                    'input_snapshot': _terrain_input(item),
                    'units': {'slope_deg': 'degrees', 'aspect_deg': 'degrees clockwise from north',
                              'hillshade': '0..255', 'relief_m': 'm'},
                    'nodata_rule': 'edge and any invalid 3x3 neighbour are null; flat aspect is null',
                    **TERRAIN_PARAMETERS,
                    'fields': {key: _array(value) for key, value in fields.items()}}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


def _terrain_tiff(item, path):
    with rasterio.open(path) as raster:
        fields = terrain_factors(raster)
        data = _geotiff(raster, fields, dtype='float32', nodata=-9999,
                        tags={'source_sha256': item['sha256'], 'algorithm': ALGORITHMS['terrain'],
                              'slope_aspect_units': 'degrees', 'relief_units': 'metres',
                              'nodata_rule': 'edge or invalid 3x3 neighbour'})
    _verify_unchanged(item, path)
    return data


def _tiff_response(data):
    return Response(data, media_type='image/tiff', headers={'X-Content-SHA256': hashlib.sha256(data).hexdigest(),
                                                           'Cache-Control': 'private, no-store'})


@router.get('/terrain/{dataset_id}/geotiff')
def terrain_geotiff(dataset_id: str):
    try:
        item, path = _verified_source(dataset_id)
        return _tiff_response(_terrain_tiff(item, path))
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.get('/surface-cover/{dataset_id}')
def surface_cover(dataset_id: str):
    """Only the intersecting, bounded native pixels of the approved tile."""
    import base64

    from app.landcover_area import WORLD_COVER, rgba_preview, worldcover_metadata

    try:
        item, path = _verified_source(dataset_id)
        with rasterio.open(path) as raster:
            bounds = transform_bounds(raster.crs, 'EPSG:4326', *raster.bounds, densify_pts=21)
        info = worldcover_metadata()
        png, preview = rgba_preview(WORLD_COVER, bounds)
        if max(preview['width'], preview['height']) > 4096:
            raise ValueError('分类纹理边长超过 4096，请回二维查看')
        _verify_unchanged(item, path)
        if worldcover_metadata()['sha256'] != info['sha256']:
            raise ValueError('分类来源已变化')
        return {'dataset_id': dataset_id, 'source_sha256': item['sha256'], 'dataset': info,
                'preview': preview, 'png_base64': base64.b64encode(png).decode('ascii')}
    except (ValueError, OSError, RasterioError) as exc:
        raise HTTPException(409, detail=str(exc) if isinstance(exc, ValueError) else '本地分类读取失败') from exc


class CandidatePoint(BaseModel):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class GroupRequest(BaseModel):
    dataset_id: str
    source_sha256: str
    points: list[CandidatePoint] = Field(min_length=2, max_length=5)
    radius_m: int


@router.post('/viewshed-plan')
def viewshed_plan(request: GroupRequest):
    """Count full masks before tracing any rays. Keep native grid and area weights."""
    try:
        item, path = _verified_source(request.dataset_id)
        if request.source_sha256 != item['sha256']:
            raise ValueError('DEM 来源已变化，请重新加载')
        if request.radius_m not in (500, 1000):
            raise ValueError('对比半径只支持 500 或 1000 m')
        with rasterio.open(path) as raster:
            if not raster.crs or raster.crs.to_epsg() != 4326:
                raise ValueError('当前三维对比仅支持 EPSG:4326，请转二维单点分析')
            dem = read_dem(raster)
            observers = []
            budget = 0
            occupied = set()
            for point in request.points:
                row, col, _, mask = observer_mask(
                    raster, dem, point.longitude, point.latitude, request.radius_m)
                if (row, col) in occupied:
                    raise ValueError('多个点落在同一像元，请移除后重选')
                occupied.add((row, col))
                budget += int(mask.sum())
                if budget > 60_000:
                    raise ValueError('累计超过 60000 个候选像元，请减少点数或缩小半径')
                observers.append([row, col, float(dem[0][row, col])])
            areas = cell_areas(raster)
            _verify_unchanged(item, path)
            return {**_metadata(raster, item), 'observers': observers, 'budget': budget,
                    'areas': areas.tolist()}
    except (ValueError, OSError, RasterioError) as exc:
        raise HTTPException(409, detail=str(exc) if isinstance(exc, ValueError) else '对比范围核验失败') from exc


# A timed-out HTTP client must not enqueue another comparison on the same worker.
_comparison_lock = Lock()


@router.post('/viewshed')
def analyze_viewshed(request: ViewRequest, comparison: bool = False):
    if comparison and not _comparison_lock.acquire(blocking=False):
        raise HTTPException(409, detail='上一次对比仍在本机计算，请稍后重试')
    try:
        return _single_view(request)
    finally:
        if comparison:
            _comparison_lock.release()


def _single_view(request: ViewRequest):
    try:
        item, path = _verified_source(request.dataset_id)
        with rasterio.open(path) as raster:
            cells, area, observer = viewshed(raster, request.longitude, request.latitude,
                                            request.observer_height_m, request.target_height_m, request.radius_m)
            _verify_unchanged(item, path)
            return {**_metadata(raster, item), 'algorithm': ALGORITHMS['viewshed'],
                    'input_snapshot': _input_snapshot('viewshed', item, request.model_dump()),
                    'parameters': request.model_dump(), 'observer_cell': list(observer), 'area_m2': area,
                    'codes': {'outside': -1, 'unknown': -2, 'hidden': 0, 'visible': 1},
                    'area_method': 'EPSG:6933 equal-area cell-corner polygon approximation',
                    'cells': np.asarray(cells).tolist(),
                    'limitations': VIEWSHED_LIMITATIONS}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


def _viewshed_tiff(item, path, request):
    with rasterio.open(path) as raster:
        cells, _, _ = viewshed(raster, request.longitude, request.latitude,
                               request.observer_height_m, request.target_height_m, request.radius_m)
        data = _geotiff(raster, {'viewshed': cells}, dtype='int16', nodata=-32768,
                        tags={'source_sha256': item['sha256'], 'algorithm': ALGORITHMS['viewshed'],
                              'codes': '-1 outside,-2 unknown,0 hidden,1 visible',
                              'observer_longitude': str(request.longitude),
                              'observer_latitude': str(request.latitude),
                              'observer_height_m': str(request.observer_height_m),
                              'target_height_m': str(request.target_height_m), 'radius_m': str(request.radius_m),
                              'limitations': 'pixel-centre approximation; excludes curvature, vegetation and buildings'})
    _verify_unchanged(item, path)
    return data


@router.post('/viewshed/geotiff')
def viewshed_geotiff(request: ViewRequest):
    try:
        item, path = _verified_source(request.dataset_id)
        return _tiff_response(_viewshed_tiff(item, path, request))
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.post('/line-of-sight')
def analyze_line_of_sight(body: Annotated[Any, Body()]):
    try:
        request = LineOfSightRequest.model_validate(body)
    except ValidationError as exc:
        errors = [list(item['loc']) for item in exc.errors(include_input=False)]
        raise HTTPException(422, detail={'code': 'INVALID_LOS_REQUEST',
                            'message': '请输入有效经纬度、0 至 100 米端点高度和正的采样间距',
                            'details': {'fields': errors}}) from exc
    try:
        item, path = _verified_source(request.dataset_id)
        def endpoint(point):
            return point.longitude, point.latitude, point.height_offset_m
        with rasterio.open(path) as raster:
            result = line_of_sight(raster, endpoint(request.start), endpoint(request.end), request.spacing_m)
        _verify_unchanged(item, path)
        return {**result, 'dataset_id': item['dataset_id'], 'source_sha256': item['sha256'],
                'source': item['source_name'], 'license': item['license'], 'horizontal_crs': 'EPSG:4326',
                'vertical_datum': item['vertical_datum'], 'algorithm': 'wgs84-dem-centre-triangles-v1',
                'limitations': '未考虑地球曲率、大气折射、植被和建筑物，不能作为安全结论。'}
    except LineOfSightError as exc:
        raise HTTPException(409 if exc.code == 'LOS_ENDPOINT_NO_DATA' else 422,
                            detail={'code': exc.code, 'message': str(exc), 'details': exc.details}) from exc
    except (ValueError, OSError, ProjError, rasterio.errors.RasterioError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '无法读取或转换本地 DEM'
        raise HTTPException(409, detail={'code': 'LOS_DEM_UNAVAILABLE', 'message': message, 'details': {}}) from exc


def _corridor_sources(request):
    # Source bytes and coordinates both participate in the binding.
    from app.main import tracks, track_sources
    from app.landcover_area import worldcover_metadata

    track = tracks.get(request.track_id)
    if not track:
        raise HTTPException(status_code=404, detail='路线不存在，请先导入 GPX')
    segments = [[(p['lon'], p['lat']) for p in segment] for segment in track['segments']]
    raw = track_sources.get(request.track_id)
    return segments, raw, worldcover_metadata()


def _corridor_input(item, request, sources):
    segments, raw, cover = sources
    if raw is None or not cover.get('dataset_id') or not cover.get('sha256'):
        return None
    route_geometry = json.dumps(segments, separators=(',', ':'), allow_nan=False).encode()
    return _input_snapshot('corridor', item, request.model_dump(),
                           route_sha256=hashlib.sha256(raw).hexdigest(),
                           route_geometry_sha256=hashlib.sha256(route_geometry).hexdigest(),
                           landcover_id=cover['dataset_id'], landcover_sha256=cover['sha256'])


def _analyze_corridor(item, path, request, sources):
    from app.landcover_area import WORLD_COVER, corridor_parts, corridor_statistics

    segments, _, metadata = sources
    snapshot = _corridor_input(item, request, sources)
    corridor, parts = corridor_parts(segments, request.buffer_m)
    composition = corridor_statistics(WORLD_COVER, segments, request.buffer_m, corridor=corridor)
    with rasterio.open(path) as raster:
        cross = slope_landcover_cross(raster, WORLD_COVER, segments, request.buffer_m, corridor=corridor)
        result = {**_metadata(raster, item), 'algorithm': ALGORITHMS['corridor'], 'input_snapshot': snapshot,
                  'track_id': request.track_id, 'corridor_geometry': mapping(corridor[0]), 'corridor_crs': 'EPSG:4326',
                  'segment_boundaries': [{'segment_index': i, 'geometry': mapping(geom)} for i, geom in parts],
                  'landcover': metadata, 'landcover_statistics': composition, 'slope_landcover': cross,
                  'warning': '土地覆盖反映 2021 年；走廊缓冲和像元中心面积均为近似，不代表实时环境或安全状态。'}
    _verify_unchanged(item, path)
    latest = _corridor_sources(request)
    if latest != sources:
        raise SnapshotMismatch('计算期间路线或土地覆盖已变化，请重新计算。')
    return result


@router.post('/validate-input')
def validate_input(snapshot: dict):
    """Re-check a local tab's in-memory result without computing or persisting it."""
    try:
        dataset = snapshot.get('dataset_id')
        if not isinstance(dataset, str) or not dataset or len(dataset) > 256:
            raise ValueError('请重新选择本地 DEM')
        item, path = _verified_source(dataset)
        if snapshot.get('kind') == 'terrain':
            actual = _terrain_input(item)
        elif snapshot.get('kind') == 'corridor':
            request = CorridorRequest.model_validate(snapshot.get('parameters'))
            if not 0 < request.buffer_m <= 1000 or request.dataset_id != dataset:
                raise ValueError('走廊参数无效')
            actual = _corridor_input(item, request, _corridor_sources(request))
        else:
            raise ValueError('仅支持核验地形因子或路线周边统计')
        _verify_unchanged(item, path)
        _require_same_input(snapshot, actual)
        return {'matches': True}
    except (ValueError, OSError, RasterioError) as exc:
        raise HTTPException(409, detail='数据来源或参数已经变化，请重新计算。') from exc


@router.post('/corridor')
def analyze_corridor(request: CorridorRequest):
    if not math.isfinite(request.buffer_m) or not 0 < request.buffer_m <= 1000:
        raise HTTPException(status_code=422, detail='缓冲距离必须大于 0 且不超过 1000 米')
    try:
        item, path = _verified_source(request.dataset_id)
        return _analyze_corridor(item, path, request, _corridor_sources(request))
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地数据') from exc


@router.post('/artifacts', status_code=201)
def publish_artifact(request: dict):
    if request.get('confirmed') is not True:
        raise HTTPException(422, detail='保存分析成果需要明确确认')
    kind, dataset_id = request.get('kind'), request.get('dataset_id')
    if not isinstance(kind, str) or kind not in ALGORITHMS or not isinstance(dataset_id, str):
        raise HTTPException(422, detail='分析类别或 DEM 标识无效')
    expected = request.get('input_snapshot')
    if not isinstance(expected, dict):
        raise HTTPException(422, detail='缺少可信的计算输入，请重新计算后再保存。')
    try:
        item, path = _verified_source(dataset_id)
        provenance = {'dem_sha256': item['sha256'], 'horizontal_crs': item['horizontal_crs'],
                      'vertical_datum': item['vertical_datum'], 'dem_source': item['source_name'],
                      'dem_license': item['license'], 'algorithm': ALGORITHMS[kind]}
        suffix = 'tif'
        if kind == 'terrain':
            actual = _terrain_input(item)
            _require_same_input(expected, actual)
            payload = _terrain_tiff(item, path)
            provenance.update(**TERRAIN_PARAMETERS, nodata_rule='edge or invalid 3x3 neighbour; flat aspect undefined')
        elif kind == 'viewshed':
            parameters = ViewRequest.model_validate(request)
            actual = _input_snapshot('viewshed', item, parameters.model_dump())
            _require_same_input(expected, actual)
            payload = _viewshed_tiff(item, path, parameters)
            provenance.update(parameters=parameters.model_dump(), nodata_rule='-2 unknown; -1 outside')
        else:
            parameters = CorridorRequest.model_validate(request)
            if not math.isfinite(parameters.buffer_m) or not 0 < parameters.buffer_m <= 1000:
                raise HTTPException(status_code=422, detail='缓冲距离必须大于 0 且不超过 1000 米')
            try:
                sources = _corridor_sources(parameters)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                raise SnapshotMismatch('原始路线已不在当前会话，请重新导入并计算。') from exc
            actual = _corridor_input(item, parameters, sources)
            _require_same_input(expected, actual)
            result = _analyze_corridor(item, path, parameters, sources)
            _require_same_input(expected, result['input_snapshot'])
            result.pop('track_id', None)
            result.pop('input_snapshot', None)
            result['persisted'] = True
            result['buffer_m'] = parameters.buffer_m
            suffix = 'json'
            payload = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
            provenance.update(buffer_m=parameters.buffer_m, route_sha256=actual['route_sha256'],
                              landcover_sha256=actual['landcover_sha256'],
                              landcover_method=result['landcover_statistics'].get('method'),
                              slope_landcover_method=result['slope_landcover'].get('method'))
        latest, _ = _verified_source(dataset_id)
        if latest != item:
            raise SnapshotMismatch('DEM 已变化，请重新计算后保存。')
        provenance['input_snapshot'] = actual
        conn = catalog_api._connection()
        try:
            return save_artifact(conn, catalog_api.PROJECT_ROOT, kind=kind, dataset_id=dataset_id,
                                 payload=payload, suffix=suffix, provenance=provenance)
        finally:
            conn.close()
    except ValidationError as exc:
        raise HTTPException(422, detail='分析参数不完整或无效') from exc
    except SnapshotMismatch as exc:
        raise HTTPException(409, detail={'code': 'LANDSCAPE_INPUT_CHANGED', 'message': str(exc)}) from exc
    except (ValueError, OSError, RasterioError) as exc:
        raise HTTPException(409, detail={'code': 'LANDSCAPE_SOURCE_UNVERIFIED',
                                         'message': '无法核验保存所用的数据，请检查来源并重新计算。'}) from exc
    except sqlite3.Error as exc:
        raise HTTPException(409, detail='成果未登记，请检查本地存储。') from exc
