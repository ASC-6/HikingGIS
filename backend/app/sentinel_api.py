"""Local Sentinel-2 workbench. Only explicit actions contact providers."""
from datetime import date, timedelta
import json
from threading import RLock
from time import monotonic
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from .catalog import api as catalog_api
from .cog_entry import cog_entry_router
from .earth_search import earth_search_router
from .imagery_layer import METADATA as LOCAL_IMAGERY_METADATA, ROOT as PROJECT_ROOT
from .sentinel_catalog import (
    CATALOGUE, MAX_PAGES, PAGE_SIZE, PUBLIC_AOI_IDS, WUGONGSHAN_AOI_ID, bounded_get, fail,
    projected_area, public_aoi, route_aoi, search,
)
from .sentinel_jobs import Store
from .local_geotiff import receive_geotiff


class AOIRequest(BaseModel):
    track_id: str = Field(min_length=1, max_length=128)
    buffer_m: float = Field(default=1000, ge=100, le=5000)


class SearchRequest(AOIRequest):
    start: date
    end: date
    max_cloud: float = Field(100, ge=0, le=100)
    min_coverage: float = Field(0, ge=0, le=100)
    authorized: StrictBool = False
    aoi_id: str
    include_preview: StrictBool = False
    plan_id: str | None = None


class Selection(BaseModel):
    search_id: str
    ids: list[str] = Field(min_length=1, max_length=8)


class JobRequest(Selection):
    confirmed: StrictBool = False
    auto_process: StrictBool = False
    mask_scl: StrictBool = False
    plan_id: str | None = None


class ProcessingOptions(BaseModel):
    mask_scl: StrictBool = False


class AuthTest(BaseModel):
    confirmed: StrictBool = False


def make_router(tracks, *, store=None, imagery=None, search_products=search, preview_transport=None, cog_entry=None):
    router = APIRouter(prefix='/api/sentinel', tags=['sentinel-2'])
    store = store or Store()

    def index():
        return imagery if imagery is not None else catalog_api.imagery_catalog()

    store.register_imagery = lambda product_id: index().register(product_id)

    def local_earth_search_items():
        try:
            registered = {product['item_id'] for product in index().list()
                          if product.get('provider_id') == 'earth-search' and product.get('item_id') and product['files_present']}
        except HTTPException:
            registered = set()
        try:
            legacy = json.loads((PROJECT_ROOT / LOCAL_IMAGERY_METADATA).read_text(encoding='utf-8'))
            if legacy.get('source') == 'Copernicus Sentinel-2 L2A / Element 84 Earth Search COG' and legacy.get('scene_id'):
                registered.add(legacy['scene_id'])
        except (OSError, ValueError, AttributeError):
            pass
        return registered

    router.include_router(earth_search_router(local_items=local_earth_search_items))
    router.include_router(cog_entry_router(store, cog_entry))
    sessions = {}
    queries = {}
    lock = RLock()

    def find_aoi(request):
        if request.track_id in PUBLIC_AOI_IDS:
            return public_aoi(request.track_id)
        track = tracks.get(request.track_id)
        if track is None:
            raise fail(404, 'TRACK_NOT_FOUND', '当前路线已失效，请重新导入')
        try:
            return route_aoi(track, request.buffer_m)
        except (TypeError, ValueError, OverflowError) as exc:
            raise fail(422, 'AOI_INVALID', '路线无法生成有效缓冲区，请检查路线与缓冲距离') from exc

    def session(search_id):
        with lock:
            item = sessions.get(search_id)
            if item is None or monotonic() > item['expires'] or (
                item['track_id'] not in PUBLIC_AOI_IDS and item['track_id'] not in tracks
            ):
                raise fail(409, 'SEARCH_EXPIRED', '检索结果已过期，请重新检索')
            return item

    def selected(body):
        item = session(body.search_id)
        available = {p['id']: p for p in item['products']}
        if any(identifier not in available for identifier in body.ids):
            raise fail(422, 'SELECTION_INVALID', '所选产品不属于已授权检索结果')
        return item, [available[i] for i in dict.fromkeys(body.ids)]

    @router.get('/status')
    def status():
        auth = store.auth.status()
        return {'source': 'Copernicus Data Space Ecosystem', 'level': 'L2A',
                'download_configured': store.can_download(auth), 'auth': auth, 'storage_free_bytes': store.disk(),
                'protected_asset_access': 'blocked_pending_authority',
                'storage_reserve_bytes': store.reserve(), 'max_download_concurrency': 1}

    @router.post('/auth/test')
    def test_auth(body: AuthTest):
        if body.confirmed is not True:
            raise fail(403, 'AUTH_CONSENT', '请确认本次连接 Copernicus 认证服务')
        return store.auth.test_connection()

    @router.post('/aoi')
    def aoi(body: AOIRequest):
        return find_aoi(body)

    def validated_area(body):
        if body.start > body.end or (body.end - body.start).days > 366 or body.end.year >= 9999:
            raise fail(422, 'DATE_RANGE', '请选择有效的 UTC 日期范围，最长 366 天')
        area = find_aoi(body)
        if area['aoi_id'] != body.aoi_id:
            raise fail(409, 'AOI_CHANGED', '请重新预览并确认要发送的检索范围')
        return area

    def query_terms(body, area):
        return {'external_bounds': area['external_bounds'], 'aoi_id': area['aoi_id'], 'catalogue': CATALOGUE,
                'start_utc': f'{body.start}T00:00:00Z', 'end_utc_exclusive': f'{body.end + timedelta(days=1)}T00:00:00Z',
                'max_cloud': body.max_cloud, 'min_coverage': body.min_coverage, 'level': 'L2A',
                'page_size': PAGE_SIZE, 'max_pages': MAX_PAGES, 'include_preview': body.include_preview}

    @router.post('/search-plan')
    def search_plan(body: SearchRequest):
        if body.track_id != WUGONGSHAN_AOI_ID:
            raise fail(422, 'SEARCH_PLAN_SCOPE', '此确认流程用于武功山公开研究区')
        terms = query_terms(body, validated_area(body))
        plan_id = uuid4().hex
        with lock:
            if len(queries) >= 16:
                queries.pop(next(iter(queries)))
            queries[plan_id] = (terms, monotonic() + 900)
        return {**terms, 'plan_id': plan_id}

    @router.post('/search')
    def discover(body: SearchRequest):
        if body.authorized is not True:
            raise fail(403, 'AOI_CONSENT', '发送检索范围前需要本次明确授权')
        area = validated_area(body)
        wugongshan = body.track_id == WUGONGSHAN_AOI_ID
        if wugongshan:
            terms = query_terms(body, area)
            with lock:
                plan = queries.get(body.plan_id)
                if plan is None or plan[0] != terms or plan[1] <= monotonic():
                    raise fail(409, 'SEARCH_PLAN_CHANGED', '日期、筛选或范围已变化，请重新预览并确认')
                queries.pop(body.plan_id)
        products, truncated, skipped = search_products(area, body.start, body.end, body.max_cloud, body.min_coverage)
        identifier = uuid4().hex
        with lock:
            for key in list(sessions):
                if sessions[key]['expires'] <= monotonic():
                    sessions.pop(key)
            if len(sessions) >= 16:
                sessions.pop(next(iter(sessions)))
            sessions[identifier] = {'aoi': area, 'track_id': body.track_id, 'products': products,
                                    'preview_allowed': not wugongshan or body.include_preview,
                                    'expires': monotonic() + 3600}
        return {'search_id': identifier, 'products': products, 'truncated': truncated, 'skipped': skipped,
                'preview_allowed': not wugongshan or body.include_preview}

    @router.post('/coverage')
    def coverage(body: Selection):
        item, products = selected(body)
        full = shape(item['aoi']['geometry'])
        parts = [full.intersection(shape(p['footprint'])) for p in products]
        union = unary_union(parts)
        return {'geometry': mapping(union), 'coverage_pct': min(100, 100 * projected_area(union).area /
                                                               item['aoi']['area_m2'])}

    @router.get('/preview/{search_id}/{product_id}')
    def preview(search_id: str, product_id: str):
        item, products = selected(Selection(search_id=search_id, ids=[product_id]))
        if not item['preview_allowed']:
            raise fail(403, 'PREVIEW_CONSENT', '本次许可范围不包含官方快览')
        asset_id = products[0]['quicklook_id']
        if not asset_id:
            raise fail(404, 'PREVIEW_MISSING', '官方未提供可用快览，可查看产品足迹')
        if type(preview_transport) is not httpx.MockTransport:
            raise fail(503, 'ASSET_AUTHORITY_UNAVAILABLE', '远端快览等待授权服务，可继续查看产品足迹')
        try:
            with httpx.Client(timeout=5, transport=preview_transport, trust_env=False) as client:
                content, mime = bounded_get(client, f'{CATALOGUE}/Assets({asset_id})/$value', limit=4_000_000)
        except httpx.HTTPError as exc:
            raise fail(502, 'CDSE_NETWORK', '无法读取快览，可继续使用产品足迹') from exc
        if not ((mime == 'image/jpeg' and content.startswith(b'\xff\xd8')) or
                (mime == 'image/png' and content.startswith(b'\x89PNG\r\n\x1a\n'))):
            raise fail(502, 'PREVIEW_FORMAT', '快览格式不受支持，可继续使用产品足迹')
        return Response(content, media_type=mime, headers={'Cache-Control': 'private, max-age=600',
                                                          'X-Content-Type-Options': 'nosniff'})

    @router.get('/jobs')
    def jobs():
        return store.list_jobs()

    @router.post('/download-plan')
    def download_plan(body: Selection):
        item, products = selected(body)
        plan = store.download_plan(products)
        if item['track_id'] == WUGONGSHAN_AOI_ID and len(body.ids) == 1:
            plan['plan_id'] = store.download_binding(body.search_id, plan)
        return plan

    @router.post('/jobs/{kind}', status_code=202)
    def enqueue(kind: str, body: JobRequest):
        if kind not in {'download', 'process'}:
            raise fail(404, 'JOB_TYPE', '未知影像任务')
        if body.confirmed is not True:
            raise fail(403, 'JOB_CONFIRMATION', '请确认要执行的影像任务')
        item, products = selected(body)
        wugongshan = item['track_id'] == WUGONGSHAN_AOI_ID
        if wugongshan and len(body.ids) != 1:
            raise fail(422, 'DOWNLOAD_SINGLE', '武功山闭环仅接受一个产品 UUID')
        if kind == 'download':
            plan = store.download_plan(products)
            missing = {row['id'] for row in plan['products'] if not row['present']}
            if len(missing) > 1:
                raise fail(422, 'DOWNLOAD_SINGLE', '每次只能确认下载一景新影像；可在本机拼接已验证产品')
            if any(p['id'] in missing and p['online'] is False for p in products):
                raise fail(409, 'PRODUCT_OFFLINE', '包含无法立即下载的产品，请调整选择')
            if wugongshan and missing and products[0]['online'] is not True:
                raise fail(409, 'PRODUCT_OFFLINE', '请确认目录明确标记在线的产品')
        if kind == 'process':
            for row in products:
                store.raw(row)
        binding = (body.search_id, body.plan_id) if wugongshan and kind == 'download' else None
        return store.schedule(kind, products, item['aoi'], item['track_id'], mask_clouds=body.mask_scl,
                              binding=binding, auto_process=body.auto_process and kind == 'download')

    @router.post('/jobs/{job_id}/cancel')
    def cancel(job_id: str):
        return store.cancel(job_id)

    @router.post('/jobs/{job_id}/retry', status_code=202)
    def retry(job_id: str):
        return store.retry(job_id)

    @router.post('/jobs/{job_id}/process', status_code=202)
    def process_download(job_id: str, body: ProcessingOptions):
        job = store.job(job_id)
        if job['kind'] != 'download' or job['status'] != 'verified':
            raise fail(409, 'DOWNLOAD_UNVERIFIED', '请先完成并验证源产品下载')
        return store.schedule('process', job['products'], job['aoi'], job['track_id'], mask_clouds=body.mask_scl)

    @router.post('/library/inspect')
    async def inspect(request: Request):
        from .local_geotiff import inspect_tags, MAX_UPLOAD
        from starlette.concurrency import run_in_threadpool
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > MAX_UPLOAD:
                raise fail(413, 'LOCAL_IMAGERY_SIZE', 'GeoTIFF 超过 32 MiB')
            raw.extend(part)
        return await run_in_threadpool(inspect_tags, raw)

    @router.post('/library/local-geotiff')
    async def import_local_geotiff(request: Request):
        return await receive_geotiff(request, store, index())

    @router.get('/library')
    def library():
        return {'products': index().list(), 'originals': store.originals()}

    @router.get('/library/{product_id}/image')
    def image(product_id: str):
        data, sha = index().image(product_id)
        return Response(data, media_type='image/png', headers={
            'ETag': '"' + sha + '"',
            'Cache-Control': 'private, no-cache',
        })

    return router
