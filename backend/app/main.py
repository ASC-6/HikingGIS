from hashlib import sha256
from math import isfinite
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import json
import rasterio
import sqlite3

from .gpx import GPXError, parse_gpx
from .aligned_imagery import derive, derive_cover, common_coverage
from .analysis import analyze, slope_summary
from .dem import DEMError, configured_dem, describe_dem, sample_dem
from .landcover import LandcoverError, analyze_landcover, dataset_path, status as landcover_status
from .viewpoints import ViewpointIn, add_viewpoint, read_viewpoints
from .terrain.aoi import buffered_chunks, sample_segments
from .catalog.api import router as catalog_router
from .catalog import api as catalog_api
from .imagery_layer import router as imagery_router
from .sentinel_api import make_router as sentinel_router
from .landscape.api import router as landscape_router
from .landcover_area import WORLD_COVER, rgba_preview, worldcover_metadata
from .catalog.files import resolve_relative
from .catalog.footprints import find_dems, get_dataset, list_datasets
from .catalog.products import list_products, read_chunked_manifest, read_chunked_tile, verify_product
from .catalog.routes import link_saved_route, list_saved_routes, read_saved_route, save_private_route
from .terrain.coverage import evaluate_dem_coverage
from .terrain.dem_surface import sample_bilinear, sample_full_resolution_surface
from .terrain.drape import drape_track
from .terrain.generation import execute_grid, retry_chunked_grid, schedule_grid
from .terrain.match import classify_sampled_coverage
from .terrain.product_cache import (cleanup_unreferenced_indexes, grid_route_cache_key, inspect_cache_indexes,
                                    registered_grid_recipe, reuse_registered_grid)
from shapely.geometry import shape

MAX_BYTES = 10 * 1024 * 1024
app = FastAPI(title="山地徒步路线景观分析 API")
app.include_router(catalog_router)
app.include_router(imagery_router)
app.include_router(landscape_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://127.0.0.1:5229"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
tracks = {}
app.include_router(sentinel_router(tracks))
track_sources = {}  # Original GPX bytes remain in memory until explicitly saved by the user.
LOCAL_GPX = Path(__file__).resolve().parents[2] / "data" / "raw" / "wugongshan-original.gpx"
IMAGERY_DIR = Path(__file__).resolve().parents[2] / "data" / "remote_sensing" / "wugongshan"
TIN_DIR = Path(__file__).resolve().parents[2] / "data" / "dem" / "processed" / "wugongshan"


@app.get('/api/landscape/landcover')
def landscape_landcover():
    try:
        return worldcover_metadata()
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(409, detail='本地土地覆盖数据不可用或校验失败') from exc


@app.get('/api/landscape/landcover-preview/{track_id}')
def landscape_landcover_preview(track_id: str):
    import base64
    from shapely.ops import unary_union
    track = tracks.get(track_id)
    if not track:
        raise HTTPException(404, detail='当前路线不存在，请重新导入')
    try:
        info = worldcover_metadata()
        segments = [[(point['lon'], point['lat']) for point in segment] for segment in track['segments']]
        corridor = buffered_chunks(segments, 500)
        extent = unary_union([shape(feature['geometry']) for feature in corridor['features']]).bounds
        png, details = rgba_preview(WORLD_COVER, extent)
        return {'dataset': info, 'preview': details, 'png_base64': base64.b64encode(png).decode('ascii'),
                'warning': '范围为路线 500 米近似缓冲的包围盒；分类为 2021 年结果，不代表实时情况。'}
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(409, detail=str(exc) if isinstance(exc, ValueError) else '土地覆盖图层读取失败') from exc


@app.post('/api/terrain/grid-jobs', status_code=202)
def create_grid_job(request: dict, background_tasks: BackgroundTasks):
    dataset_id = request.get('dataset_id')
    if not isinstance(dataset_id, str) or not dataset_id or request.get('confirmed') is not True:
        raise HTTPException(status_code=422, detail='请选择 DEM 并明确确认生成')
    conn = catalog_api._connection()
    try:
        result = schedule_grid(conn, catalog_api.PROJECT_ROOT, dataset_id, confirmed=True)
    except (ValueError, OSError, sqlite3.Error, rasterio.errors.RasterioError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else 'DEM 或目录读取失败，请检查本地数据'
        raise HTTPException(status_code=409, detail=detail) from exc
    finally:
        conn.close()
    if not result['reused']:
        background_tasks.add_task(execute_grid, catalog_api.CATALOG_PATH, catalog_api.PROJECT_ROOT, result['job_id'])
    return result


@app.post('/api/terrain/grid-jobs/{job_id}/retry', status_code=202)
def retry_grid_job(job_id: str, request: dict, background_tasks: BackgroundTasks):
    if request.get('confirmed') is not True:
        raise HTTPException(422, detail='重试需要明确确认')
    conn = catalog_api._connection()
    try:
        result = retry_chunked_grid(conn, catalog_api.PROJECT_ROOT, job_id, confirmed=True)
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        raise HTTPException(409, detail=str(exc) if isinstance(exc, ValueError) else '任务无法安全重试') from exc
    finally:
        conn.close()
    background_tasks.add_task(execute_grid, catalog_api.CATALOG_PATH, catalog_api.PROJECT_ROOT, result['job_id'])
    return result


@app.get('/api/terrain/chunks/{product_id}/{chunk_key}')
def terrain_chunk(product_id: str, chunk_key: str):
    conn = catalog_api._connection()
    try:
        return read_chunked_tile(conn, catalog_api.PROJECT_ROOT, product_id, chunk_key)
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        raise HTTPException(409, detail='分块不存在、尚未完成或校验失败') from exc
    finally:
        conn.close()


@app.get('/api/terrain/cache-indexes')
def cache_indexes():
    conn = catalog_api._connection()
    try:
        root = catalog_api.PROJECT_ROOT
        return inspect_cache_indexes(conn, root, index_root=root / 'data' / 'terrain')
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(status_code=409, detail='缓存索引不可读取，请检查目录') from exc
    finally:
        conn.close()


@app.post('/api/terrain/cache-indexes/cleanup')
def cleanup_cache_indexes(request: dict):
    conn = catalog_api._connection()
    try:
        root = catalog_api.PROJECT_ROOT
        return cleanup_unreferenced_indexes(conn, root, request.get('selections'),
                                            confirmed=request.get('confirmed'), index_root=root / 'data' / 'terrain')
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(status_code=409, detail='清理未完成：索引可能变化、被引用或无法确认安全') from exc
    finally:
        conn.close()


def track_geometry(track):
    return [{"segment_index": index, "coordinates": [[point["lon"], point["lat"]] for point in segment]}
            for index, segment in enumerate(track["segments"])]


@app.get("/api/local-route")
def local_route():
    if not LOCAL_GPX.is_file():
        raise HTTPException(status_code=404, detail={"code": "LOCAL_GPX_MISSING", "message": "本机武功山 GPX 文件不存在", "details": {}})
    track = parse_gpx(LOCAL_GPX.read_bytes())
    result = analyze(track)
    return {"name": track["name"], "start_time": track["start_time"], "end_time": track["end_time"],
            "point_count": track["point_count"], "bounds": track["bounds"], "segments": track_geometry(track),
            "waypoints": track["waypoints"], "analysis": {**result, "slope_summary": slope_summary(result["profile"])}}


@app.get("/api/route-imagery")
def route_imagery():
    image = IMAGERY_DIR / "autumn-rgb.png"
    metadata = IMAGERY_DIR / "autumn-rgb.json"
    if not image.is_file() or not metadata.is_file():
        raise HTTPException(status_code=404, detail={"code": "IMAGERY_UNAVAILABLE", "message": "尚未取得与轨迹匹配的秋季遥感影像", "details": {}})
    try:
        info = json.loads(metadata.read_text(encoding="utf-8"))
        bounds = info["bounds"]
        if (info["crs"] != "EPSG:4326" or not all(isfinite(bounds[k]) for k in ("west", "east", "south", "north"))
                or not -180 <= bounds["west"] < bounds["east"] <= 180
                or not -90 <= bounds["south"] < bounds["north"] <= 90
                or not isfinite(info["resolution_m"]) or info["resolution_m"] <= 0):
            raise ValueError("影像坐标与范围无效")
        return {**info, "url": "/api/route-imagery/image"}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail={"code": "IMAGERY_METADATA_INVALID", "message": "本地影像元数据无效，已停用影像叠加；轨迹仍可查看", "details": {}}) from exc


@app.get("/api/route-imagery/image")
def route_imagery_image():
    image = IMAGERY_DIR / "autumn-rgb.png"
    if not image.is_file():
        raise HTTPException(status_code=404, detail={"code": "IMAGERY_UNAVAILABLE", "message": "遥感影像文件不存在", "details": {}})
    return FileResponse(image, media_type="image/png")


@app.exception_handler(GPXError)
async def gpx_error_handler(_request, exc):
    return JSONResponse(status_code=422, content={"code": "INVALID_GPX", "message": str(exc), "details": {}})


@app.exception_handler(HTTPException)
async def http_error_handler(_request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "HTTP_ERROR", "message": str(exc.detail), "details": {}}
    return JSONResponse(status_code=exc.status_code, content=detail, headers=exc.headers)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/ready")
def readiness():
    try:
        status = catalog_api.catalog_status()
    except HTTPException as exc:
        return JSONResponse(status_code=503, content={
            "status": "blocked", "catalog": "unavailable", "retryable": exc.status_code == 503,
            "code": exc.detail["code"], "message": exc.detail["message"],
            "details": exc.detail.get("details", {}),
        }, headers=exc.headers)
    return {"status": "ready", "catalog": "ready" if status["available"] else "not_configured"}


@app.get("/api/dem/status")
def dem_status():
    return describe_dem()


@app.post("/api/terrain/route-area")
def terrain_route_area(request: dict):
    """Compute an approximate local corridor; this does not create elevation."""
    track_id = request.get("track_id")
    if not isinstance(track_id, str):
        raise HTTPException(status_code=422, detail={"code": "INVALID_TRACK_ID", "message": "路线标识无效", "details": {}})
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail={"code": "TRACK_NOT_FOUND", "message": "轨迹不存在，请重新导入", "details": {}})
    try:
        raw_buffer = request.get("buffer_m", 3000)
        if isinstance(raw_buffer, bool) or not isinstance(raw_buffer, (int, float)):
            raise ValueError("缓冲距离必须为正数，单位米")
        segments = [[(point["lon"], point["lat"]) for point in segment] for segment in track["segments"]]
        corridor = buffered_chunks(segments, float(raw_buffer))
        samples = sample_segments(segments)
        return {"track_id": track_id, "corridor": corridor,
                "route_length_m": sum(point[2] for point in samples),
                "elevation_status": "not_generated",
                "message": "范围为局部投影近似；尚未检索 DEM 或生成地形。"}
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=422, detail={"code": "TERRAIN_AREA_INVALID", "message": str(exc), "details": {}}) from exc


@app.post("/api/terrain/dem-candidates")
def terrain_dem_candidates(request: dict):
    """Find local catalog candidates and estimate coverage from valid pixels."""
    track_id = request.get("track_id")
    if not isinstance(track_id, str):
        raise HTTPException(status_code=422, detail={"code": "INVALID_TRACK_ID", "message": "路线标识无效", "details": {}})
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail={"code": "TRACK_NOT_FOUND", "message": "轨迹不存在，请重新导入", "details": {}})
    buffer_m = request.get("buffer_m", 3000)
    area_step = request.get("area_sample_m", 200)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (buffer_m, area_step)):
        raise HTTPException(status_code=422, detail={"code": "INVALID_TERRAIN_PARAMETERS", "message": "距离参数无效", "details": {}})
    conn = catalog_api._connection()
    try:
        segments = [[(point["lon"], point["lat"]) for point in segment] for segment in track["segments"]]
        aoi = buffered_chunks(segments, float(buffer_m))
        matches = set()
        for feature in aoi['features']:
            matches.update(find_dems(conn, shape(feature['geometry']).bounds))
        datasets = [item for item in list_datasets(conn) if item['dataset_id'] in matches]
        results = []
        for item in datasets:
            try:
                path = resolve_relative(catalog_api.PROJECT_ROOT, item['relative_path'])
                digest = sha256()
                with path.open('rb') as source:
                    for block in iter(lambda: source.read(1024 * 1024), b''):
                        digest.update(block)
                if digest.hexdigest() != item['sha256']:
                    raise ValueError('文件校验失败')
                with rasterio.open(path) as raster:
                    coverage = evaluate_dem_coverage(raster, segments, aoi, area_sample_m=float(area_step))
                coverage_status = classify_sampled_coverage(coverage)
                results.append({'dataset_id': item['dataset_id'], 'source': item['source_name'],
                                'vertical_datum': item['vertical_datum'], 'resolution_m': item['resolution_m'],
                                'coverage': coverage, 'coverage_status': coverage_status,
                                'selection_status': 'license_and_transform_unverified'})
            except (OSError, ValueError, rasterio.errors.RasterioError):
                results.append({'dataset_id': item['dataset_id'], 'status': 'unavailable',
                                'message': '文件缺失、校验失败或覆盖采样不可用'})
        message = ('覆盖率为采样估计；许可与垂直转换须确认后才能自动选用。' if results
                   else '当前路线无匹配的本地 DEM；全球地形服务尚未配置。')
        return {'track_id': track_id, 'candidates': results, 'message': message}
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=422, detail={"code": "TERRAIN_MATCH_INVALID", "message": str(exc), "details": {}}) from exc
    finally:
        conn.close()


def _verified_dataset(dataset_id: str):
    conn = catalog_api._connection()
    try:
        item = get_dataset(conn, dataset_id)
    finally:
        conn.close()
    if item is None:
        raise HTTPException(404, detail={'code': 'DEM_NOT_FOUND', 'message': '本地 DEM 登记不存在', 'details': {}})
    try:
        path = resolve_relative(catalog_api.PROJECT_ROOT, item['relative_path'])
        with path.open('rb') as stream:
            digest = sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != item['sha256']:
            raise ValueError('DEM 文件哈希不一致')
        if item['vertical_datum'] != 'WGS84 ellipsoidal height, metres':
            raise ValueError('DEM 椭球高基准尚未确认')
        return item, path
    except (OSError, ValueError) as exc:
        raise HTTPException(409, detail={'code': 'DEM_INVALID', 'message': '本地 DEM 不可用、哈希不一致或高程基准不兼容', 'details': {}}) from exc


@app.get('/api/terrain/surface/{dataset_id}')
def terrain_surface(dataset_id: str):
    """Reuse a verified local pixel-centre mesh whose source matches the catalog."""
    item, _ = _verified_dataset(dataset_id)
    conn = catalog_api._connection()
    try:
        candidates = [p for p in list_products(conn) if p['dataset_id'] == dataset_id and p['status'] == 'ready'
                      and p['format'] in ('hikinggis-dem-grid-v1', 'hikinggis-dem-grid-chunk-v1')]
        if not candidates:
            raise HTTPException(404, detail={'code': 'SURFACE_UNAVAILABLE', 'message': '当前 DEM 尚无已登记的本地网格产品', 'details': {}})
        product = candidates[0]
        try:
            info = verify_product(conn, catalog_api.PROJECT_ROOT, product['product_id'])
            if product['format'] == 'hikinggis-dem-grid-chunk-v1':
                manifest = read_chunked_manifest(conn, catalog_api.PROJECT_ROOT, product['product_id'])['manifest']
                return {'dataset_id': dataset_id, 'product_id': product['product_id'], 'source': item['source_name'],
                        'license': item['license'], 'resolution_m': item['resolution_m'], 'sha256': info['sha256'],
                        'grid': None, 'manifest': manifest}
            relative = conn.execute('SELECT relative_path FROM terrain_products WHERE product_id=?', (product['product_id'],)).fetchone()[0]
            raw = resolve_relative(catalog_api.PROJECT_ROOT, relative).read_bytes()
            if sha256(raw).hexdigest() != info['sha256']:
                raise ValueError('地形产品在读取期间发生变化')
            grid = json.loads(raw)
            return {'dataset_id': dataset_id, 'product_id': product['product_id'], 'source': item['source_name'],
                    'license': item['license'], 'resolution_m': item['resolution_m'], 'sha256': info['sha256'], 'grid': grid}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(409, detail={'code': 'SURFACE_INVALID', 'message': '本地地形产品校验失败', 'details': {}}) from exc
    finally:
        conn.close()


@app.get('/api/terrain/elevation/{dataset_id}')
def terrain_elevation(dataset_id: str, longitude: float, latitude: float, method: str = 'triangle'):
    if not (isfinite(longitude) and isfinite(latitude) and -180 <= longitude <= 180 and -90 <= latitude <= 90):
        raise HTTPException(422, detail={'code': 'INVALID_COORDINATES', 'message': '经纬度无效', 'details': {}})
    item, path = _verified_dataset(dataset_id)
    methods = {'triangle': ('pixel-centre-triangle-v1', sample_full_resolution_surface),
               'bilinear': ('pixel-centre-bilinear-v1', sample_bilinear),
               'nearest': ('raster-nearest-v1', sample_dem)}
    if method not in methods:
        raise HTTPException(422, detail={'code': 'INVALID_SAMPLING_METHOD', 'message': '不支持的高程采样方法', 'details': {}})
    label, sampler = methods[method]
    try:
        with rasterio.open(path) as raster:
            value = sampler(raster, longitude, latitude)
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(409, detail={'code': 'SAMPLING_FAILED', 'message': 'DEM 采样失败', 'details': {}}) from exc
    return {'valid': value is not None, 'elevation_m': value, 'longitude': longitude, 'latitude': latitude,
            'dataset_id': dataset_id, 'source': item['source_name'], 'license': item['license'],
            'horizontal_crs': item['horizontal_crs'], 'vertical_datum': item['vertical_datum'],
            'resolution_m': item['resolution_m'], 'sampling_method': label,
            'sha256': item['sha256'], 'reason': None if value is not None else '范围外或无有效地形单元'}


@app.post('/api/terrain/drape')
def terrain_drape(request: dict):
    track_id, dataset_id = request.get('track_id'), request.get('dataset_id')
    if not isinstance(track_id, str) or not isinstance(dataset_id, str):
        raise HTTPException(422, detail={'code': 'INVALID_DRAPE_REQUEST', 'message': '路线或 DEM 标识无效', 'details': {}})
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(404, detail={'code': 'TRACK_NOT_FOUND', 'message': '轨迹不存在，请重新导入', 'details': {}})
    buffer_m = request.get('buffer_m', 3000)
    if isinstance(buffer_m, bool) or not isinstance(buffer_m, (int, float)) or not isfinite(buffer_m) or not 0 < buffer_m <= 50000:
        raise HTTPException(422, detail={'code': 'INVALID_BUFFER', 'message': '地形缓冲距离无效', 'details': {}})
    # Never claim alignment when the matching stride-1 product is unavailable.
    product = terrain_surface(dataset_id)
    item, path = _verified_dataset(dataset_id)
    try:
        with rasterio.open(path) as raster:
            result = drape_track(raster, track['segments'])
    except (ValueError, OSError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(422, detail={'code': 'DRAPE_FAILED', 'message': str(exc), 'details': {}}) from exc
    if request.get('register_cache') is False:
        return {**result, 'track_id': track_id, 'dataset_id': dataset_id, 'cache_hit': None,
                'cache_message': '已复用校验通过的网格；路线采样已计算，未写入缓存。'}
    cache_hit = None
    cache_message = None
    conn = catalog_api._connection()
    try:
        if product.get('grid') is None:
            return {**result, 'track_id': track_id, 'dataset_id': dataset_id, 'cache_hit': None,
                    'cache_message': '分块产品已核验；路线采样重新计算，未声明瓦片缓存命中。'}
        parameters = {'spacing_m': result['spacing_m'], 'buffer_m': float(buffer_m), 'target_resolution_m': item['resolution_m'],
                      'nodata_policy': 'exclude', 'sampler': result['sampling_method']}
        recipe = registered_grid_recipe(conn, catalog_api.PROJECT_ROOT, product['product_id'], parameters=parameters)
        segments = [[(point['lon'], point['lat']) for point in segment] for segment in track['segments']]
        key = grid_route_cache_key(segments, recipe)
        reuse = reuse_registered_grid(conn, catalog_api.PROJECT_ROOT, catalog_api.PROJECT_ROOT / 'data' / 'terrain',
                                      key, product['product_id'], parameters=parameters)
        cache_hit = reuse['cache_hit']
    except (OSError, ValueError):
        cache_message = '缓存索引不可用；仍已重新计算贴地路线'
    finally:
        conn.close()
    return {'track_id': track_id, 'dataset_id': dataset_id, 'cache_hit': cache_hit,
            'cache_message': cache_message, **result}


@app.get("/api/terrain/tin")
def terrain_tin():
    """Serve only the locally generated TIN; never expose arbitrary paths."""
    path = TIN_DIR / "fabdem_tin.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail={"code": "TIN_UNAVAILABLE", "message": "本地 TIN 数据不可用", "details": {}})
    try:
        expected = json.loads((TIN_DIR / "fabdem_tin.metadata.json").read_text(encoding="utf-8"))["output_sha256"]
        with path.open("rb") as source:
            actual = sha256(source.read()).hexdigest()
        if not isinstance(expected, str) or actual != expected:
            raise ValueError("TIN 哈希不匹配")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail={"code": "TIN_INTEGRITY_ERROR", "message": "TIN 校验失败，请检查本地数据", "details": {}}) from exc
    return FileResponse(path, media_type="application/json")


@app.get("/api/terrain/tin/metadata")
def terrain_tin_metadata():
    path = TIN_DIR / "fabdem_tin.metadata.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        keys = ("vertex_count", "triangle_count", "sampling_stride_pixels", "sampling_interval", "nominal_source_resolution",
                "source", "vertical_datum", "input_sha256", "output_sha256")
        result = {key: data[key] for key in keys}
        if not (isinstance(result["vertex_count"], int) and result["vertex_count"] > 0
                and isinstance(result["triangle_count"], int) and result["triangle_count"] > 0):
            raise ValueError("TIN 统计无效")
        return result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=404, detail={"code": "TIN_METADATA_UNAVAILABLE", "message": "本地 TIN 元数据不可用或无效", "details": {}}) from exc


@app.get("/api/landcover/status")
def get_landcover_status():
    return landcover_status()


@app.post("/api/landcover/analyze")
def get_landcover_analysis(request: dict):
    track_id = request.get("track_id")
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail={"code": "TRACK_NOT_FOUND", "message": "轨迹不存在，请重新导入", "details": {}})
    if request.get("dataset_id", "esa-worldcover-2021-v200") != "esa-worldcover-2021-v200" or request.get("buffer_m", 0) != 0:
        raise HTTPException(status_code=422, detail={"code": "INVALID_LANDCOVER_REQUEST", "message": "当前仅支持 ESA WorldCover 中心线采样（buffer_m=0）", "details": {}})
    try:
        with rasterio.open(dataset_path()) as raster:
            if raster.crs is None:
                raise LandcoverError("土地覆盖栅格缺少坐标系")
            return {"track_id": track_id, **analyze_landcover(track, raster)}
    except (LandcoverError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail={"code": "LANDCOVER_UNAVAILABLE", "message": str(exc), "details": {}}) from exc


@app.get("/api/viewpoints")
def get_viewpoints():
    try:
        return read_viewpoints()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "VIEWPOINTS_UNAVAILABLE", "message": str(exc), "details": {}}) from exc


@app.post("/api/viewpoints", status_code=201)
def create_viewpoint(item: ViewpointIn):
    try:
        return add_viewpoint(item)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_VIEWPOINT", "message": str(exc), "details": {}}) from exc


async def read_gpx_upload(file: UploadFile):
    if not (file.filename or "").lower().endswith((".gpx", ".gpx+xml")):
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE", "message": "请选择 .gpx 或 .gpx+xml 文件", "details": {}})
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail={"code": "FILE_TOO_LARGE", "message": "GPX 文件不能超过 10 MB", "details": {}})
    parsed = parse_gpx(data)
    if parsed["name"] == "未命名轨迹":
        parsed["name"] = Path(file.filename).stem
    return data, parsed


@app.post("/api/tracks/import")
async def import_track(file: UploadFile = File(...)):
    data, parsed = await read_gpx_upload(file)
    track_id = sha256(data).hexdigest()[:16]
    tracks[track_id] = parsed  # 本地进程内暂存；重启后需重新导入
    track_sources[track_id] = data
    return {"track_id": track_id, "segments": len(parsed["segments"]), "point_count": parsed["point_count"], "warnings": parsed["warnings"], "bounds": parsed["bounds"]}


@app.post("/api/tracks/compare", response_class=JSONResponse)
async def compare_track(file: UploadFile = File(...)):
    """Analyze one comparison operand without registering a route session."""
    _, parsed = await read_gpx_upload(file)
    result = analyze(parsed)
    metrics = ("distance_m", "ascent_m", "descent_m", "min_elevation_m", "max_elevation_m",
               "elevation_coverage_pct", "highest_point", "lowest_point", "parameters", "warnings", "timing", "profile")
    try:
        return JSONResponse(
            {"name": parsed["name"], "point_count": parsed["point_count"], "segment_count": len(parsed["segments"]),
             **{key: result[key] for key in metrics}},
            headers={"Cache-Control": "no-store"},
        )
    except ValueError as exc:
        raise GPXError("GPX 高程超出可计算范围，请检查文件中的高程值") from exc


@app.get('/api/catalog/routes')
def saved_routes():
    conn = catalog_api._connection()
    try:
        return {'routes': list_saved_routes(conn)}
    finally:
        conn.close()


@app.post('/api/tracks/{track_id}/save')
def save_track(track_id: str, request: dict):
    track, raw = tracks.get(track_id), track_sources.get(track_id)
    if track is None or raw is None:
        raise HTTPException(404, detail={'code': 'TRACK_NOT_FOUND', 'message': '路线不存在，请重新导入', 'details': {}})
    conn = catalog_api._connection()
    try:
        result = save_private_route(conn, catalog_api.PROJECT_ROOT, raw, display_name=track['name'],
                                    confirmed=request.get('confirmed') is True)
        return {**result, 'message': '路线已保存到本机。' if result['created'] else '该路线已保存在本机。'}
    except ValueError as exc:
        raise HTTPException(409, detail={'code': 'ROUTE_SAVE_FAILED', 'message': str(exc), 'details': {}}) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, detail={'code': 'ROUTE_SAVE_FAILED', 'message': '路线登记未完成；如已写入本机副本，将保留以便重试。', 'details': {}}) from exc
    finally:
        conn.close()


@app.post('/api/catalog/routes/{route_id}/load')
def load_saved_track(route_id: str):
    conn = catalog_api._connection()
    try:
        raw = read_saved_route(conn, catalog_api.PROJECT_ROOT, route_id)
        name = conn.execute('SELECT name FROM routes_3d WHERE route_id=?', (route_id,)).fetchone()[0]
        parsed = parse_gpx(raw)
        parsed['name'] = name
        track_id = sha256(raw).hexdigest()[:16]
        tracks[track_id], track_sources[track_id] = parsed, raw
        return {'track_id': track_id, 'message': '已从本机读取路线。'}
    except (ValueError, GPXError) as exc:
        raise HTTPException(409, detail={'code': 'ROUTE_LOAD_FAILED', 'message': str(exc), 'details': {}}) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, detail={'code': 'ROUTE_LOAD_FAILED', 'message': '无法读取本机路线或目录，请检查文件状态。', 'details': {}}) from exc
    finally:
        conn.close()


@app.post('/api/tracks/{track_id}/link-product')
def link_track_product(track_id: str, request: dict):
    track, raw = tracks.get(track_id), track_sources.get(track_id)
    if track is None or raw is None:
        raise HTTPException(404, detail={'code': 'TRACK_NOT_FOUND', 'message': '路线不存在，请重新导入', 'details': {}})
    product_id, buffer_m = request.get('product_id'), request.get('buffer_m', 3000)
    if request.get('confirmed') is not True or not isinstance(product_id, str) or not product_id:
        raise HTTPException(422, detail={'code': 'INVALID_LINK_REQUEST', 'message': '请选择产品并确认关联', 'details': {}})
    if isinstance(buffer_m, bool) or not isinstance(buffer_m, (int, float)) or not isfinite(buffer_m) or not 0 < buffer_m <= 50000:
        raise HTTPException(422, detail={'code': 'INVALID_BUFFER', 'message': '缓冲距离无效', 'details': {}})
    route_id = sha256(raw).hexdigest()
    conn = catalog_api._connection()
    try:
        if conn.execute('SELECT 1 FROM routes_3d WHERE route_id=?', (route_id,)).fetchone() is None:
            raise ValueError('请先明确保存当前路线')
        product = next((p for p in list_products(conn) if p['product_id'] == product_id), None)
        if product is None:
            raise ValueError('地形产品不存在')
        verify_product(conn, catalog_api.PROJECT_ROOT, product_id)
        _, path = _verified_dataset(product['dataset_id'])
        segments = [[(point['lon'], point['lat']) for point in segment] for segment in track['segments']]
        aoi = buffered_chunks(segments, float(buffer_m))
        with rasterio.open(path) as raster:
            coverage = evaluate_dem_coverage(raster, segments, aoi, area_sample_m=200)
        created = link_saved_route(conn, route_id=route_id, product_id=product_id,
                                  route_coverage=coverage['route_coverage_ratio'],
                                  aoi_coverage=coverage['aoi_coverage_ratio'], confirmed=True)
        return {'created': created, 'product_id': product_id, 'coverage': coverage,
                'message': '已关联已保存路线与地形产品；覆盖率为采样估计。' if created else '该路线与产品已关联。'}
    except (ValueError, OSError, sqlite3.Error, rasterio.errors.RasterioError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '关联失败，请检查目录和数据文件。'
        raise HTTPException(409, detail={'code': 'LINK_FAILED', 'message': message, 'details': {}}) from exc
    finally:
        conn.close()


@app.get("/api/route-session")
def route_session(track_id: str):
    return JSONResponse({"active": track_id in tracks}, headers={"Cache-Control": "no-store"})


@app.get("/api/tracks/{track_id}")
def get_track(track_id: str):
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail={"code": "TRACK_NOT_FOUND", "message": "轨迹不存在，请重新导入", "details": {}})
    features = []
    for index, segment in enumerate(track["segments"]):
        coordinates = [[p["lon"], p["lat"]] if p["elevation_m"] is None else [p["lon"], p["lat"], p["elevation_m"]] for p in segment]
        # RFC 7946: retain an empty segment as a Feature with null geometry.
        geometry = None if not coordinates else {"type": "Point", "coordinates": coordinates[0]} if len(coordinates) == 1 else {"type": "LineString", "coordinates": coordinates}
        features.append({"type": "Feature", "properties": {"segment_index": index, "point_count": len(segment)}, "geometry": geometry})
    return {"track_id": track_id, "type": "FeatureCollection", "features": features, "metadata": {"name": track["name"], "start_time": track["start_time"], "end_time": track["end_time"], "waypoints": track["waypoints"], "point_count": track["point_count"], "segment_count": len(features), "bounds": track["bounds"], "warnings": track["warnings"], "crs": "EPSG:4326", "elevation_source": "GPX GPS"}}


@app.get("/api/tracks/{track_id}/analysis")
def get_analysis(track_id: str, spacing_m: float = 20, elevation_source: str = "gpx"):
    track = tracks.get(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail={"code": "TRACK_NOT_FOUND", "message": "轨迹不存在，请重新导入", "details": {}})
    try:
        if elevation_source == "dem":
            path, metadata = configured_dem()
            with rasterio.open(path) as raster:
                return analyze(track, spacing_m, lambda lon, lat: sample_dem(raster, lon, lat), "本地 DEM", metadata["vertical_datum"])
        if elevation_source != "gpx":
            raise HTTPException(status_code=422, detail={"code": "INVALID_SOURCE", "message": "高程来源只能是 gpx 或 dem", "details": {}})
        result = analyze(track, spacing_m)
        return {"track_id": track_id, **result, "slope_summary": slope_summary(result["profile"])}
    except (DEMError, rasterio.errors.RasterioError) as exc:
        raise HTTPException(status_code=409, detail={"code": "DEM_UNAVAILABLE", "message": str(exc), "details": {}}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_SPACING", "message": str(exc), "details": {}}) from exc


DERIVATIVES = Path(__file__).resolve().parents[1] / 'storage' / 'aligned'


@app.post('/api/imagery/aligned/{dataset_id}/{product_id}')
def aligned_imagery(dataset_id: str, product_id: str):
    item, path = _verified_dataset(dataset_id)
    try:
        return derive(catalog_api.imagery_catalog(), product_id, item, path, DERIVATIVES)
    except (ValueError, OSError, KeyError, rasterio.errors.RasterioError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '请检查本机影像、DEM 与派生目录'
        raise HTTPException(409, detail={'code':'ALIGN_FAILED', 'message':message, 'details':{}}) from exc


@app.post('/api/imagery/classified/{dataset_id}')
def aligned_cover(dataset_id: str):
    item, path = _verified_dataset(dataset_id)
    try:
        return derive_cover(item, path, DERIVATIVES)
    except (ValueError, OSError, KeyError, rasterio.errors.RasterioError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '无法读取本机 WorldCover 或派生目录'
        raise HTTPException(409, detail={'code': 'COVER_ALIGN_FAILED', 'message': message, 'details': {}}) from exc


@app.get('/api/imagery/common/{rgb_key}/{cover_key}')
def aligned_common(rgb_key: str, cover_key: str):
    try:
        return common_coverage(DERIVATIVES, rgb_key, cover_key)
    except (ValueError, OSError, KeyError, rasterio.errors.RasterioError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '请重新加载已核验的两个本地图层'
        raise HTTPException(409, detail={'code': 'GRID_MISMATCH', 'message': message, 'details': {}}) from exc


@app.get('/api/imagery/aligned/{key}.png')
def aligned_png(key: str):
    from fastapi import Response
    if len(key) == 64 and all(ch in '0123456789abcdef' for ch in key):
        try:
            manifest = (DERIVATIVES / (key + '.json')).read_bytes()
            png = (DERIVATIVES / (key + '.png')).read_bytes()
            if sha256(manifest).hexdigest() == key and sha256(png).hexdigest() == json.loads(manifest)['aligned.png']:
                return Response(png, media_type='image/png', headers={'Cache-Control': 'private, no-cache'})
        except (OSError, ValueError, KeyError):
            pass
    raise HTTPException(404, detail='派生图层不可用，请重新加载')
