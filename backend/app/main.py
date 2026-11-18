from hashlib import sha256
from math import isfinite
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import json
import rasterio

from .gpx import GPXError, parse_gpx
from .analysis import analyze, slope_summary
from .dem import DEMError, configured_dem, describe_dem, sample_dem
from .landcover import LandcoverError, analyze_landcover, dataset_path, status as landcover_status
from .viewpoints import ViewpointIn, add_viewpoint, read_viewpoints

MAX_BYTES = 10 * 1024 * 1024
app = FastAPI(title="山地徒步路线景观分析 API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
tracks = {}
LOCAL_GPX = Path(__file__).resolve().parents[2] / "data" / "raw" / "wugongshan-original.gpx"
IMAGERY_DIR = Path(__file__).resolve().parents[2] / "data" / "remote_sensing" / "wugongshan"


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
    return JSONResponse(status_code=exc.status_code, content=detail)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/dem/status")
def dem_status():
    return describe_dem()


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


@app.post("/api/tracks/import")
async def import_track(file: UploadFile = File(...)):
    if Path(file.filename or "").suffix.lower() != ".gpx":
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE", "message": "请选择 .gpx 文件", "details": {}})
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail={"code": "FILE_TOO_LARGE", "message": "GPX 文件不能超过 10 MB", "details": {}})
    parsed = parse_gpx(data)
    if parsed["name"] == "未命名轨迹":
        parsed["name"] = Path(file.filename).stem
    track_id = sha256(data).hexdigest()[:16]
    tracks[track_id] = parsed  # 本地进程内暂存；重启后需重新导入
    return {"track_id": track_id, "segments": len(parsed["segments"]), "point_count": parsed["point_count"], "warnings": parsed["warnings"], "bounds": parsed["bounds"]}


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
