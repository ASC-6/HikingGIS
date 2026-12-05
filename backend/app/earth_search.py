"""Anonymous Earth Search v1 access. No CDSE credentials or route session."""
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
from math import isfinite
import re
from threading import Event, Lock
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from shapely.errors import GEOSException
from shapely.geometry import box

from .sentinel_catalog import WUGONGSHAN_DEMO_BOUNDS, WUGONGSHAN_QUERY_BOUNDS, normalize_footprint, projected_area

API = 'https://earth-search.aws.element84.com/v1'
COLLECTION = 'sentinel-2-c1-l2a'
JSON_LIMIT = 2 * 1024**2
CACHE_SECONDS = 300
PAGE_LIMIT = 20
TOTAL_LIMIT = 40
G3_BBOX = [114.16, 27.41, 114.29, 27.59]
G3_START = date(2026, 10, 11)
G3_END = date(2026, 10, 20)
G3_CLOUD = 20
G3_INTERVAL = '2026-10-11T00:00:00Z/2026-10-20T23:59:59.999Z'
CURSOR_KEYS = {'next', 'token', 'page'}
BAND_KEYS = {'red': 'B04', 'green': 'B03', 'blue': 'B02', 'nir': 'B08', 'scl': 'SCL'}
LOG = logging.getLogger('uvicorn.error')


class SearchTerms(BaseModel):
    model_config = ConfigDict(extra='forbid')

    start: date
    end: date
    max_cloud: float = Field(20, ge=0, le=100)


class SearchConsent(BaseModel):
    model_config = ConfigDict(extra='forbid')

    plan_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    confirm_aoi: StrictBool = False
    confirm_dates: StrictBool = False


def error(status, code, message, **details):
    return HTTPException(status, detail={'code': code, 'message': message, 'details': details})


def retry_delay(value):
    if not value:
        return None
    try:
        if value.isascii() and value.isdecimal() and len(value) < 12:
            return int(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def public_https(value):
    """Keep signed URLs and credentials out of published metadata."""
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        uri = urlsplit(value)
        if (uri.scheme == 'https' and uri.hostname and uri.username is None and uri.password is None
                and not uri.query and not uri.fragment and uri.port in (None, 443)):
            return value
    except ValueError:
        pass
    return None


class EarthSearchAdapter:
    def __init__(self, *, transport=None, pause=sleep):
        self.transport = transport
        self.pause = pause
        self.slot = Lock()
        self.observed = None
        self.checked = None
        self.asset_defaults = {}
        self.cache = {}

    def request_json(self, method, path, *, body=None, params=None, checkpoint=None):
        if (method, path) not in {('GET', ''), ('GET', f'/collections/{COLLECTION}'), ('POST', '/search'), ('GET', '/search')}:
            raise error(403, 'EARTH_SEARCH_SCOPE', '本阶段仅允许公开 STAC 目录端点')
        for attempt in range(3):
            if checkpoint:
                checkpoint()
            started = monotonic()
            observed = {'method': method, 'path': path, 'status': None, 'attempt': attempt + 1,
                        'sent_at_utc': datetime.now(timezone.utc).isoformat()}
            retry_after = None
            try:
                with httpx.Client(timeout=httpx.Timeout(10, connect=5), transport=self.transport,
                                  follow_redirects=False, trust_env=False) as client:
                    with client.stream(method, API + path, json=body, params=params,
                                       headers={'Accept': 'application/json'}) as response:
                        anonymous = not {'authorization', 'cookie', 'range', 'proxy-authorization'}.intersection(response.request.headers)
                        observed['anonymous'] = anonymous
                        LOG.info('Earth Search metadata %s /v1%s HTTP %s anonymous_no_range=%s',
                                 method, path, response.status_code, anonymous)
                        mime = response.headers.get('Content-Type', '').split(';', 1)[0].lower()
                        request_id = response.headers.get('x-amzn-requestid', response.headers.get('x-request-id', ''))
                        observed.update(status=response.status_code, content_type=mime,
                                        request_id=request_id if re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_id) else None)
                        retry_after = retry_delay(response.headers.get('Retry-After')) if response.status_code == 429 else None
                        if response.status_code == 200:
                            if mime not in {'application/json', 'application/geo+json'}:
                                raise error(502, 'EARTH_SEARCH_FORMAT', 'Earth Search 未返回 STAC JSON', request=observed)
                            payload = bytearray()
                            for chunk in response.iter_bytes(65536):
                                if checkpoint:
                                    checkpoint()
                                payload.extend(chunk)
                                if len(payload) > JSON_LIMIT:
                                    raise error(502, 'EARTH_SEARCH_LIMIT', 'Earth Search 元数据超过上限', request=observed)
                            try:
                                result = json.loads(payload)
                                if not isinstance(result, dict):
                                    raise ValueError('expected object')
                            except (ValueError, UnicodeDecodeError):
                                raise error(502, 'EARTH_SEARCH_FORMAT', 'Earth Search 返回的 STAC JSON 无效', request=observed) from None
                            observed.update(bytes=len(payload), elapsed_ms=round((monotonic() - started) * 1000))
                            return result, observed
                        if response.status_code == 400:
                            # Keep a bounded, redacted JSON error without echoing raw requests or headers.
                            snippet = next(response.iter_bytes(2048), b'')
                            try:
                                detail = json.loads(snippet)
                            except (ValueError, UnicodeDecodeError):
                                detail = {}
                            if isinstance(detail, dict):
                                observed['response'] = {key: metadata_text(detail.get(key))
                                                        for key in ('code', 'message', 'description') if key in detail}
            except httpx.RequestError as exc:
                observed['network_error'] = type(exc).__name__
                LOG.info('Earth Search metadata %s /v1%s %s', method, path, type(exc).__name__)
            observed['elapsed_ms'] = round((monotonic() - started) * 1000)
            status = observed['status']
            if status == 400:
                raise error(400, 'EARTH_SEARCH_REQUEST', 'Earth Search 未接受本次目录条件', request=observed)
            if status in (401, 403, 404):
                raise error(status, 'EARTH_SEARCH_ACCESS', 'Earth Search 公开目录当前拒绝访问或资源不存在', request=observed)
            transient = 'network_error' in observed or status is None or status == 429 or status >= 500
            delay = max(.25 * 2**attempt, retry_after or 0)
            if transient and attempt < 2 and delay <= 3:
                self.pause(delay)
                continue
            if status == 429:
                raise error(429, 'EARTH_SEARCH_RATE', 'Earth Search 已限流，请稍后主动重试',
                            request=observed, retry_after_seconds=retry_after)
            raise error(502, 'EARTH_SEARCH_UNAVAILABLE', 'Earth Search 目录暂不可用', request=observed)

    def status(self):
        return {'provider_id': 'earth-search', 'api': API, 'anonymous': True, 'collection_id': COLLECTION,
                'observation': self.observed}

    def inspect_collection(self):
        if not self.slot.acquire(blocking=False):
            raise error(429, 'EARTH_SEARCH_BUSY', '已有 Earth Search 请求正在运行')
        try:
            if self.checked is not None and monotonic() - self.checked < CACHE_SECONDS:
                return self.status()
            root, root_request = self.request_json('GET', '')
            collection, collection_request = self.request_json('GET', f'/collections/{COLLECTION}')
            if (not isinstance(root.get('links'), list) or not root.get('stac_version')
                    or collection.get('type') != 'Collection' or collection.get('id') != COLLECTION):
                raise error(502, 'EARTH_SEARCH_COLLECTION', 'Earth Search 未返回预期的公开 L2A Collection',
                            request=collection_request)
            links = [url for link in collection.get('links', []) if isinstance(link, dict) and link.get('rel') == 'license'
                     if (url := public_https(link.get('href'))) is not None]
            item_assets = collection.get('item_assets')
            self.asset_defaults = item_assets if isinstance(item_assets, dict) else {}
            conformity = known_capabilities(root.get('conformsTo'))
            self.observed = {'checked_at': datetime.now(timezone.utc).isoformat(), 'stac_version': collection.get('stac_version'),
                             'title': collection.get('title'), 'license': collection.get('license'), 'license_urls': links,
                             'extent': collection.get('extent'), 'item_asset_keys': sorted(item_assets) if isinstance(item_assets, dict) else [],
                             'conformance': conformity, 'cloud_filter': cloud_filter(conformity),
                             'cloud_summary_declared': 'eo:cloud_cover' in (collection.get('summaries') or {}),
                             'requests': [root_request, collection_request]}
            self.checked = monotonic()
            return self.status()
        finally:
            self.slot.release()

    def search(self, request, checkpoint):
        if request != approved_request() or tuple(G3_BBOX) != WUGONGSHAN_QUERY_BOUNDS:
            raise error(403, 'EARTH_SEARCH_SCOPE', '查询计划与本轮授权不一致', approved=approved_request())
        checkpoint()
        if self.observed is None:
            self.inspect_collection()
        if not self.slot.acquire(blocking=False):
            raise error(429, 'EARTH_SEARCH_BUSY', '已有 Earth Search 请求正在运行')
        try:
            checkpoint()
            cache_key = json.dumps(request, sort_keys=True)
            entry = self.cache.get(cache_key)
            if entry is not None and monotonic() - entry[0] < CACHE_SECONDS:
                return {**entry[1], 'cached': True}
            products, unknown, stac_items, seen, pages, cursors = [], [], [], set(), [], set()
            counts = dict(received=0, qualified=0, cloud_unknown=0, excluded=0, duplicate=0, invalid=0)
            mode = self.observed['cloud_filter']
            base = wire_request(request, mode)
            method, cursor, stop = 'POST', {}, 'no_next'
            while counts['received'] < TOTAL_LIMIT:
                body = {**base, **cursor, 'limit': min(PAGE_LIMIT, TOTAL_LIMIT - counts['received'])}
                kwargs = {'body': body} if method == 'POST' else {'params': get_params(body)}
                document, observed = self.request_json(method, '/search', checkpoint=checkpoint, **kwargs)
                items = document.get('features')
                if not isinstance(items, list) or len(items) > body['limit'] or document.get('type') != 'FeatureCollection':
                    raise error(502, 'EARTH_SEARCH_FORMAT', 'Earth Search 返回的候选格式不正确', request=observed)
                counts['received'] += len(items)
                for item in items:
                    try:
                        identity = (item['collection'], item['id'])
                        if not all(isinstance(field, str) for field in identity):
                            raise ValueError('Invalid identity')
                        if identity in seen:
                            counts['duplicate'] += 1
                            continue
                        product, stac = self.parse_item(item, request)
                    except (KeyError, TypeError, AttributeError, ValueError, GEOSException):
                        counts['invalid'] += 1
                        continue
                    seen.add(identity)
                    stac_items.append(stac)
                    if product is None or (product['cloud_cover'] is not None and product['cloud_cover'] > G3_CLOUD):
                        counts['excluded'] += 1
                    elif product['cloud_cover'] is None:
                        counts['cloud_unknown'] += 1
                        unknown.append(product)
                    else:
                        counts['qualified'] += 1
                        products.append(product)
                links = document.get('links', [])
                if not isinstance(links, list):
                    raise error(502, 'EARTH_SEARCH_FORMAT', 'Earth Search 分页元数据格式无效', request=observed)
                next_link = next((link for link in links if isinstance(link, dict) and link.get('rel') == 'next'), None)
                pages.append({**observed, 'page': len(pages) + 1, 'request': {k: v for k, v in body.items() if k not in CURSOR_KEYS},
                              'cursor_sent': bool(cursor), 'returned': len(items), 'received_total': counts['received'],
                              'has_next': next_link is not None})
                if next_link is None:
                    break
                if counts['received'] == TOTAL_LIMIT:
                    stop = 'user_limit'
                    break
                page = next_page(next_link, body)
                if not page or not items:
                    stop = 'unsafe_next' if not page else 'empty_page_with_next'
                    break
                method, cursor = page
                key = json.dumps(cursor, sort_keys=True)
                if key in cursors:
                    stop = 'repeated_cursor'
                    break
                cursors.add(key)
            checkpoint()
            products.sort(key=lambda item: item['acquired_at'], reverse=True)
            products.sort(key=lambda item: item['cloud_cover'])
            result = {'provider_id': 'earth-search', 'data_nature': 'fixture' if self.transport is not None else 'live',
                      'products': products, 'cloud_unknown_products': unknown, 'stac_items': stac_items,
                      'query': request, 'requests': pages, 'catalogue': self.observed, 'counts': counts,
                      'max_items_total': TOTAL_LIMIT, 'cloud_filter': mode, 'stop_reason': stop,
                      'truncated_by_user_limit': stop == 'user_limit', 'truncated': stop != 'no_next', 'cached': False}
            if len(self.cache) >= 16:
                self.cache.pop(next(iter(self.cache)))
            self.cache[cache_key] = (monotonic(), result)
            return result
        finally:
            self.slot.release()

    def parse_item(self, row, request):
        item_id = row['id']
        props = row['properties']
        if (row['collection'] != COLLECTION or row['type'] != 'Feature'
                or not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}', item_id)):
            raise ValueError('Unexpected item identity')
        acquired = datetime.fromisoformat(props['datetime'].replace('Z', '+00:00'))
        start, end = (datetime.fromisoformat(value.replace('Z', '+00:00')) for value in request['datetime'].split('/'))
        if acquired.tzinfo is None:
            raise ValueError('Item datetime lacks UTC offset')
        cloud = props.get('eo:cloud_cover')
        cloud = cloud if type(cloud) in (int, float) and isfinite(cloud) and 0 <= cloud <= 100 else None
        footprint = normalize_footprint(row['geometry'])
        geometry = {key: row['geometry'][key] for key in ('type', 'coordinates')}
        bbox = row.get('bbox')
        if not isinstance(bbox, list) or len(bbox) not in (4, 6) or not all(type(v) in (int, float) and isfinite(v) for v in bbox):
            bbox = None
        assets = {key: asset_metadata(key, asset, self.asset_defaults.get(key), props)
                  for key, asset in row['assets'].items() if isinstance(asset, dict) and re.fullmatch(r'[\w-]{1,64}', key)}
        source = f'{API}/collections/{COLLECTION}/items/{item_id}'
        raw_props = {key: metadata_text(props.get(key)) for key in ('datetime', 'platform', 'constellation', 'created', 'updated', 'license', 'proj:code')}
        raw_props['instruments'] = labels(props.get('instruments'))
        if type(props.get('proj:epsg')) is int:
            raw_props['proj:epsg'] = props['proj:epsg']
        if 'eo:cloud_cover' in props:
            raw_props['eo:cloud_cover'] = cloud
        safe_item = {'type': 'Feature', 'id': item_id, 'collection': COLLECTION, 'bbox': bbox, 'geometry': geometry,
                     'properties': raw_props, 'assets': assets, 'links': [{'rel': 'self', 'href': source}],
                     'license': metadata_text(row.get('license'))}
        if not start <= acquired <= end or not box(*G3_BBOX).intersects(footprint):
            return None, safe_item
        target = box(*WUGONGSHAN_DEMO_BOUNDS)
        coverage = projected_area(target.intersection(footprint)).area / projected_area(target).area
        return {'provider_id': 'earth-search', 'collection_id': COLLECTION, 'item_id': item_id,
                'product_level': 'L2A', 'product_level_source': 'Earth Search verified Collection',
                'platform': raw_props['platform'], 'acquired_at': acquired.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                'cloud_cover': cloud, 'footprint': geometry, 'bbox': bbox, 'footprint_bounds': list(footprint.bounds),
                'native_crs': projection(props), 'coverage_pct': min(100., coverage * 100), 'assets': assets,
                'source_item_url': source, 'source_license': safe_item['license'] or raw_props['license'],
                'collection_license': self.observed['license'], 'license_urls': self.observed['license_urls'],
                'cloud_status': 'unknown' if cloud is None else ('qualified' if cloud <= G3_CLOUD else 'excluded'),
                'asset_access_tested': False}, safe_item


def metadata_text(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r'(?:https?|s3)://\S+|(?i:bearer|password|token|signature|authorization)\s*[:= ]\s*\S+', '[已脱敏]', value)
    return value[:512]


def labels(values):
    return [metadata_text(value) for value in values[:32] if isinstance(value, str)] if isinstance(values, list) else []


def projection(props):
    epsg = props.get('proj:epsg')
    return metadata_text(props.get('proj:code')) or (f'EPSG:{epsg}' if type(epsg) is int else None)


def numeric_list(value):
    return value if isinstance(value, list) and len(value) <= 16 and all(type(v) in (int, float) and isfinite(v) for v in value) else None


def descriptive_bands(value, fields):
    if not isinstance(value, list):
        return []
    return [{key: metadata_text(row[key]) if isinstance(row[key], str) else row[key] for key in fields
             if key in row and (isinstance(row[key], str) or type(row[key]) in (int, float) and isfinite(row[key]))}
            for row in value[:16] if isinstance(row, dict)]


def asset_metadata(key, asset, defaults, props):
    defaults = defaults if isinstance(defaults, dict) else {}
    checksum = asset.get('file:checksum')
    gsd = asset.get('gsd', defaults.get('gsd'))
    return {'title': metadata_text(asset.get('title', defaults.get('title'))),
            'description': metadata_text(asset.get('description', defaults.get('description'))),
            'media_type': metadata_text(asset.get('type') or defaults.get('type')),
            'roles': labels(asset.get('roles', defaults.get('roles'))),
            'band': BAND_KEYS.get(key),
            'eo_bands': descriptive_bands(asset.get('eo:bands', defaults.get('eo:bands')),
                                          ('name', 'common_name', 'description', 'center_wavelength', 'full_width_half_max')),
            'gsd': gsd if type(gsd) in (int, float) and isfinite(gsd) else None,
            'crs': projection(asset) or projection(props),
            'transform': numeric_list(asset.get('proj:transform', props.get('proj:transform'))),
            'shape': numeric_list(asset.get('proj:shape', props.get('proj:shape'))),
            'file:checksum': checksum if isinstance(checksum, str) and re.fullmatch(r'[a-fA-F0-9]{20,160}', checksum) else None,
            'raster_bands': descriptive_bands(asset.get('raster:bands', defaults.get('raster:bands')),
                                              ('data_type', 'nodata', 'scale', 'offset', 'spatial_resolution', 'unit', 'sampling', 'bits_per_sample'))}


def known_capabilities(values):
    suffixes = ('/item-search', '/item-search#filter', '/item-search#query', '/conf/cql2-json', '/conf/cql2-text')
    return sorted({v for v in values if isinstance(v, str) and v.endswith(suffixes)
                   and v.startswith(('https://api.stacspec.org/', 'http://api.stacspec.org/', 'http://www.opengis.net/',
                                     'https://www.opengis.net/'))}) if isinstance(values, list) else []


def cloud_filter(conformance):
    if any(value.endswith('/item-search#filter') for value in conformance):
        for language in ('cql2-json', 'cql2-text'):
            if any(value.endswith('/conf/' + language) for value in conformance):
                return language
    return 'query' if any(value.endswith('/item-search#query') for value in conformance) else 'local'


def wire_request(plan, mode):
    body = {key: value for key, value in plan.items() if key != 'query'}
    if mode == 'query':
        body['query'] = plan['query']
    elif mode == 'cql2-json':
        body.update({'filter-lang': mode, 'filter': {'op': '<=', 'args': [{'property': 'eo:cloud_cover'}, G3_CLOUD]}})
    elif mode == 'cql2-text':
        body.update({'filter-lang': mode, 'filter': f'eo:cloud_cover <= {G3_CLOUD}'})
    return body


def get_params(body):
    return {key: (','.join(map(str, value)) if isinstance(value, list) else json.dumps(value, separators=(',', ':'))
                  if isinstance(value, dict) else str(value)) for key, value in body.items()}


def next_page(link, query):
    href = link.get('href')
    if not isinstance(href, str) or len(href) > 8192:
        return None
    try:
        uri = urlsplit(href)
        if uri._replace(query='', fragment='').geturl().rstrip('/') != f'{API}/search' or uri.fragment or link.get('headers'):
            return None
        method = link.get('method', 'GET')
        if method == 'POST' and not uri.query:
            values, expected = link.get('body'), query
        elif method == 'GET' and not link.get('body'):
            parsed = parse_qs(uri.query, max_num_fields=16, strict_parsing=True)
            if any(len(value) != 1 for value in parsed.values()):
                return None
            values, expected = {key: value[0] for key, value in parsed.items()}, get_params(query)
        else:
            return None
    except ValueError:
        return None
    if not isinstance(values, dict) or any(key not in CURSOR_KEYS and key != 'limit' and expected.get(key) != value
                                            for key, value in values.items()):
        return None
    cursors = {key: str(value) for key, value in values.items() if key in CURSOR_KEYS
               and type(value) in (int, str) and re.fullmatch(r'[A-Za-z0-9_.~:/=+%,-]{1,4096}', str(value))}
    return (method, cursors) if cursors else None


def approved_request():
    return {'collections': [COLLECTION], 'bbox': G3_BBOX.copy(), 'datetime': G3_INTERVAL,
            'query': {'eo:cloud_cover': {'lte': G3_CLOUD}}, 'limit': PAGE_LIMIT}


def search_request(terms):
    if (terms.start, terms.end, terms.max_cloud) != (G3_START, G3_END, G3_CLOUD):
        raise error(422, 'EARTH_SEARCH_SCOPE', '日期或云量与本轮授权不一致', approved=approved_request())
    return approved_request()


def earth_search_router(adapter=None, *, local_items=None):
    router = APIRouter(prefix='/earth-search', tags=['earth-search'])
    adapter = adapter if adapter is not None else EarthSearchAdapter()
    router.add_api_route('/collection', adapter.status, methods=['GET'])
    router.add_api_route('/collection/check', adapter.inspect_collection, methods=['POST'])
    plans, running = {}, {}
    lock = Lock()

    @router.post('/search-plan')
    def preview(terms: SearchTerms):
        request = search_request(terms)
        plan_id = uuid4().hex
        with lock:
            if len(plans) >= 16:
                plans.pop(next(iter(plans)))
            plans[plan_id] = (request, monotonic() + 900)
        return {'plan_id': plan_id, 'provider_id': 'earth-search', 'api': API, 'bbox_crs': 'EPSG:4326', 'request': request,
                'max_items_total': TOTAL_LIMIT, 'metadata_only': True, 'asset_access': False, 'download': False}

    @router.post('/search')
    def discover(consent: SearchConsent):
        if not consent.confirm_aoi or not consent.confirm_dates:
            raise error(403, 'EARTH_SEARCH_CONSENT', '请分别确认公开范围和日期筛选')
        cancel = Event()
        with lock:
            plan = plans.pop(consent.plan_id, None)
            if not plan or monotonic() >= plan[1]:
                raise error(409, 'EARTH_SEARCH_PLAN', '查询计划已变化或失效，请重新核对')
            running[consent.plan_id] = cancel

        def checkpoint():
            if cancel.is_set():
                raise error(409, 'EARTH_SEARCH_CANCELLED', '已取消 Earth Search 查询')

        try:
            result = adapter.search(plan[0], checkpoint)
            registered = local_items() if local_items is not None else set()
            return {**result, 'products': [
                {**product, 'already_local': product['item_id'] in registered} for product in result['products']
            ]}
        finally:
            with lock:
                running.pop(consent.plan_id, None)

    @router.post('/search/{plan_id}/cancel')
    def cancel_search(plan_id: str):
        with lock:
            pending = plans.pop(plan_id, None)
            active = running.get(plan_id)
            if active is not None:
                active.set()
        return {'cancelled': bool(pending or active)}

    return router
