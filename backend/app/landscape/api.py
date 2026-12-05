"""Read-only analysis APIs on an existing catalogue DEM.

Responses include provenance and complete in-memory grids; they are not claimed
to be persisted analysis products until explicitly registered by the caller.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3

import numpy as np
import rasterio
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel
from rasterio.io import MemoryFile
from rasterio.warp import transform_bounds
from shapely.geometry import mapping

from app.catalog import api as catalog_api
from app.catalog.files import resolve_relative
from app.catalog.footprints import get_dataset
from .corridor import slope_landcover_cross
from .artifacts import list_artifacts, read_artifact, save_artifact
from .terrain import terrain_factors, viewshed

router = APIRouter(prefix='/api/landscape', tags=['landscape'])


@router.get('/artifacts')
def artifacts():
    conn = catalog_api._connection()
    try:
        return {'artifacts': list_artifacts(conn, catalog_api.PROJECT_ROOT)}
    finally:
        conn.close()


@router.get('/artifacts/{artifact_id}')
def download_artifact(artifact_id: str):
    conn = catalog_api._connection()
    try:
        data, suffix = read_artifact(conn, catalog_api.PROJECT_ROOT, artifact_id)
        return Response(data, media_type='application/json' if suffix == 'json' else 'image/tiff',
                        headers={'Cache-Control': 'private, no-store',
                                 'Content-Disposition': f'attachment; filename="landscape-result.{suffix}"'})
    except KeyError as exc:
        raise HTTPException(404, detail='成果不存在') from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, detail='成果缺失或哈希不一致') from exc
    finally:
        conn.close()


class ViewRequest(BaseModel):
    dataset_id: str
    longitude: float
    latitude: float
    observer_height_m: float = 1.7
    target_height_m: float = 0
    radius_m: float = 1000


class CorridorRequest(BaseModel):
    dataset_id: str
    track_id: str
    buffer_m: float = 500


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
            return {**_metadata(raster, item), 'algorithm': 'pixel-centre-central-difference-v1',
                    'units': {'slope_deg': 'degrees', 'aspect_deg': 'degrees clockwise from north',
                              'hillshade': '0..255', 'relief_m': 'm'},
                    'nodata_rule': 'edge and any invalid 3x3 neighbour are null; flat aspect is null',
                    'relief_window_pixels': 3, 'hillshade_azimuth_deg': 315, 'hillshade_altitude_deg': 45,
                    'fields': {key: _array(value) for key, value in fields.items()}}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.get('/terrain/{dataset_id}/geotiff')
def terrain_geotiff(dataset_id: str):
    try:
        item, path = _verified_source(dataset_id)
        with rasterio.open(path) as raster:
            fields = terrain_factors(raster)
            data = _geotiff(raster, fields, dtype='float32', nodata=-9999,
                            tags={'source_sha256': item['sha256'], 'algorithm': 'pixel-centre-central-difference-v1',
                                  'slope_aspect_units': 'degrees', 'relief_units': 'metres',
                                  'nodata_rule': 'edge or invalid 3x3 neighbour'})
        _verify_unchanged(item, path)
        return Response(data, media_type='image/tiff', headers={'X-Content-SHA256': hashlib.sha256(data).hexdigest(),
                                                               'Cache-Control': 'private, no-store'})
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.post('/viewshed')
def analyze_viewshed(request: ViewRequest):
    try:
        item, path = _verified_source(request.dataset_id)
        with rasterio.open(path) as raster:
            cells, area, observer = viewshed(raster, request.longitude, request.latitude,
                                            request.observer_height_m, request.target_height_m, request.radius_m)
            _verify_unchanged(item, path)
            return {**_metadata(raster, item), 'algorithm': 'discrete-centre-line-v1',
                    'parameters': request.model_dump(), 'observer_cell': list(observer), 'area_m2': area,
                    'codes': {'outside': -1, 'unknown': -2, 'hidden': 0, 'visible': 1},
                    'area_method': 'EPSG:6933 equal-area cell-corner polygon approximation',
                    'cells': np.asarray(cells).tolist(),
                    'limitations': '像元中心直线近似，观察点吸附至像元中心；未考虑地球曲率、大气折射、树木和建筑物，不能作为安全结论。'}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.post('/viewshed/geotiff')
def viewshed_geotiff(request: ViewRequest):
    try:
        item, path = _verified_source(request.dataset_id)
        with rasterio.open(path) as raster:
            cells, _, _ = viewshed(raster, request.longitude, request.latitude,
                                   request.observer_height_m, request.target_height_m, request.radius_m)
            data = _geotiff(raster, {'viewshed': cells}, dtype='int16', nodata=-32768,
                            tags={'source_sha256': item['sha256'], 'algorithm': 'discrete-centre-line-v1',
                                  'codes': '-1 outside,-2 unknown,0 hidden,1 visible',
                                  'observer_longitude': str(request.longitude),
                                  'observer_latitude': str(request.latitude),
                                  'observer_height_m': str(request.observer_height_m),
                                  'target_height_m': str(request.target_height_m), 'radius_m': str(request.radius_m),
                                  'limitations': 'pixel-centre approximation; excludes curvature, vegetation and buildings'})
        _verify_unchanged(item, path)
        return Response(data, media_type='image/tiff', headers={'X-Content-SHA256': hashlib.sha256(data).hexdigest(),
                                                               'Cache-Control': 'private, no-store'})
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地 DEM') from exc


@router.post('/corridor')
def analyze_corridor(request: CorridorRequest):
    # Runtime import avoids changing the existing in-memory route lifecycle.
    from app.main import tracks
    from app.landcover_area import WORLD_COVER, corridor_geometry, corridor_statistics, worldcover_metadata

    track = tracks.get(request.track_id)
    if not track:
        raise HTTPException(status_code=404, detail='路线不存在，请先导入 GPX')
    if not math.isfinite(request.buffer_m) or not 0 < request.buffer_m <= 1000:
        raise HTTPException(status_code=422, detail='缓冲距离必须大于 0 且不超过 1000 米')
    try:
        item, path = _verified_source(request.dataset_id)
        metadata = worldcover_metadata()
        segments = [[(p['lon'], p['lat']) for p in segment] for segment in track['segments']]
        corridor = corridor_geometry(segments, request.buffer_m)
        composition = corridor_statistics(WORLD_COVER, segments, request.buffer_m, corridor=corridor)
        with rasterio.open(path) as raster:
            cross = slope_landcover_cross(raster, WORLD_COVER, segments, request.buffer_m, corridor=corridor)
            _verify_unchanged(item, path)
            if worldcover_metadata()['sha256'] != metadata['sha256']:
                raise ValueError('计算期间土地覆盖数据已变化，结果无效')
            return {**_metadata(raster, item), 'track_id': request.track_id,
                    'corridor_geometry': mapping(corridor[0]), 'corridor_crs': 'EPSG:4326',
                    'landcover': metadata, 'landcover_statistics': composition, 'slope_landcover': cross,
                    'warning': '土地覆盖反映 2021 年；走廊缓冲和像元中心面积均为近似，不代表实时环境或安全状态。'}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) if isinstance(exc, ValueError) else '无法读取本地数据') from exc


@router.post('/artifacts', status_code=201)
def publish_artifact(request: dict):
    from pydantic import ValidationError
    from app.main import track_sources

    if request.get('confirmed') is not True:
        raise HTTPException(422, detail='保存分析成果需要明确确认')
    kind, dataset_id = request.get('kind'), request.get('dataset_id')
    if kind not in ('terrain', 'viewshed', 'corridor') or not isinstance(dataset_id, str):
        raise HTTPException(422, detail='分析类别或 DEM 标识无效')
    try:
        item, _ = _verified_source(dataset_id)
        provenance = {'dem_sha256': item['sha256'], 'horizontal_crs': item['horizontal_crs'],
                      'vertical_datum': item['vertical_datum'], 'dem_source': item['source_name'],
                      'dem_license': item['license']}
        suffix = 'tif'
        if kind == 'terrain':
            payload = terrain_geotiff(dataset_id).body
            provenance.update(algorithm='pixel-centre-central-difference-v1',
                              relief_window_pixels=3, hillshade_azimuth_deg=315, hillshade_altitude_deg=45,
                              nodata_rule='edge or invalid 3x3 neighbour; flat aspect undefined')
        elif kind == 'viewshed':
            parameters = ViewRequest.model_validate(request)
            payload = viewshed_geotiff(parameters).body
            provenance.update(algorithm='discrete-centre-line-v1', parameters=parameters.model_dump(),
                              nodata_rule='-2 unknown; -1 outside')
        else:
            parameters = CorridorRequest.model_validate(request)
            route = track_sources.get(parameters.track_id)
            if route is None:
                raise HTTPException(404, detail='原始路线不在当前会话，请重新导入')
            result = analyze_corridor(parameters)
            result.pop('track_id', None)
            result['persisted'] = True
            result['buffer_m'] = parameters.buffer_m
            suffix = 'json'
            payload = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
            provenance.update(algorithm='route-corridor-v1', buffer_m=parameters.buffer_m,
                              route_sha256=hashlib.sha256(route).hexdigest(),
                              landcover_sha256=result['landcover']['sha256'],
                              landcover_method=result['landcover_statistics'].get('method'),
                              slope_landcover_method=result['slope_landcover'].get('method'))
        latest, _ = _verified_source(dataset_id)
        if latest['sha256'] != item['sha256']:
            raise ValueError('DEM 已变化，请重新执行分析')
        conn = catalog_api._connection()
        try:
            return save_artifact(conn, catalog_api.PROJECT_ROOT, kind=kind, dataset_id=dataset_id,
                                 payload=payload, suffix=suffix, provenance=provenance)
        finally:
            conn.close()
    except ValidationError as exc:
        raise HTTPException(422, detail='分析参数不完整或无效') from exc
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise HTTPException(409, detail='成果未登记，请检查数据和本地存储。已写出的文件保留供核查。') from exc
