"""Local route corridors and the official CDSE Sentinel-2 L2A catalogue."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from math import ceil, floor
import os
import re
from threading import BoundedSemaphore
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException
from pyproj import Transformer
from shapely import affinity, make_valid, segmentize, transform
from shapely.errors import GEOSException
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from .terrain.aoi import buffered_chunks

CATALOGUE = 'https://catalogue.dataspace.copernicus.eu/odata/v1'
DOWNLOAD = 'https://download.dataspace.copernicus.eu/odata/v1'
LICENSE_URL = 'https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice'
PRODUCT_NAME = re.compile(r'^(S2[A-Z])_MSIL2A_\d{8}T\d{6}_N(\d{4})_R\d{3}_(T\w{5})_\d{8}T\d{6}\.SAFE$')
SEARCH_SLOT = BoundedSemaphore(1)
PAGE_SIZE = 50
MAX_PAGES = 4
PROJECT_AREA = Transformer.from_crs(4326, 6933, always_xy=True).transform
PUBLIC_AOI_ID = 'public-munich'
PUBLIC_BOUNDS = (11.58, 48.14, 11.61, 48.16)
WUGONGSHAN_AOI_ID = 'public-wugongshan'
WUGONGSHAN_QUERY_BOUNDS = (114.16, 27.41, 114.29, 27.59)
WUGONGSHAN_DEMO_BOUNDS = (114.17, 27.43, 114.20, 27.49)
PUBLIC_AOI_IDS = {PUBLIC_AOI_ID, WUGONGSHAN_AOI_ID}


def fail(status, code, message):
    return HTTPException(status, {'code': code, 'message': message, 'details': {}})


def access_token():
    return os.getenv('HIKINGGIS_CDSE_ACCESS_TOKEN', '').strip()


def polygon_parts(geometry):
    if geometry.geom_type == 'Polygon' and not geometry.is_empty:
        yield geometry
    elif hasattr(geometry, 'geoms'):
        for part in geometry.geoms:
            yield from polygon_parts(part)


def route_aoi(track, buffer_m):
    segments = [[(point['lon'], point['lat']) for point in segment] for segment in track['segments']]
    chunks = buffered_chunks(segments, buffer_m)
    geometry = unary_union([shape(feature['geometry']) for feature in chunks['features']])
    # Keep precise corridor local. Only outward-rounded envelopes are submitted.
    rounded = [box(floor(w * 100) / 100, floor(s * 100) / 100, ceil(e * 100) / 100, ceil(n * 100) / 100)
               for w, s, e, n in (part.bounds for part in polygon_parts(geometry))]
    merged = list(polygon_parts(unary_union(rounded)))
    envelopes = sorted(set(part.bounds for part in merged))
    area = projected_area(geometry).area
    if not area:
        raise ValueError('路线缓冲区面积为空')
    return {'geometry': mapping(geometry), 'bounds': geometry.bounds, 'external_bounds': envelopes,
            'area_m2': area, 'buffer_m': buffer_m, 'crs': 'EPSG:4326',
            'aoi_id': sha256(geometry.normalize().wkb).hexdigest(),
            'method': 'WGS84 测地加密、分段局部 AEQD 缓冲；EPSG:6933 面积'}


def public_aoi(identifier=PUBLIC_AOI_ID):
    wugongshan = identifier == WUGONGSHAN_AOI_ID
    bounds = WUGONGSHAN_DEMO_BOUNDS if wugongshan else PUBLIC_BOUNDS
    external = WUGONGSHAN_QUERY_BOUNDS if wugongshan else PUBLIC_BOUNDS
    geometry = box(*bounds)
    key = geometry.normalize().wkb
    if wugongshan:
        key += box(*external).normalize().wkb
    return {'geometry': mapping(geometry), 'bounds': bounds, 'external_bounds': [external],
            'area_m2': projected_area(geometry).area, 'buffer_m': 0, 'crs': 'EPSG:4326',
            'aoi_id': sha256(key).hexdigest(), 'scope': identifier,
            'method': '公开武功山景区外包矩形与本机教学区' if wugongshan else '慕尼黑公开测试矩形'}


def projected_area(geometry):
    return transform(segmentize(geometry, .04), PROJECT_AREA, interleaved=False)


def normalize_footprint(value):
    raw = shape(value)
    if raw.is_empty:
        raise ValueError('空足迹')
    result = []
    for poly in polygon_parts(raw):
        west, south, east, north = poly.bounds
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError('无效足迹')
        if east - west > 180:
            poly = transform(poly, lambda x, y: (x % 360, y), interleaved=False)
            for shift in (0, -360):
                result.extend(polygon_parts(affinity.translate(make_valid(poly), xoff=shift)
                                            .intersection(box(-180, -90, 180, 90))))
        else:
            result.extend(polygon_parts(make_valid(poly)))
    if not result:
        raise ValueError('无效足迹')
    return unary_union(result)


def parse_product(row, aoi, start, end):
    identifier = str(UUID(row['Id']))
    name = row['Name']
    match = PRODUCT_NAME.fullmatch(name)
    if not match:
        return None
    acquired = datetime.fromisoformat(row['ContentDate']['Start'].replace('Z', '+00:00'))
    if acquired.tzinfo is None:
        raise ValueError('缺少时区的成像时间')
    acquired = acquired.astimezone(timezone.utc)
    if not start <= acquired.date() <= end:
        return None
    footprint = normalize_footprint(row.get('GeoFootprint') or row.get('Geofootprint'))
    intersection = aoi.intersection(footprint)
    if intersection.is_empty or intersection.area <= 0:
        return None
    cloud = next((a.get('Value') for a in row.get('Attributes', []) if a.get('Name') == 'cloudCover'), None)
    if type(cloud) not in (float, int) or not 0 <= cloud <= 100:
        cloud = None
    asset_id = None
    for asset in row.get('Assets', []):
        if isinstance(asset, dict) and 'quicklook' in str(asset.get('Type', '')).lower():
            try:
                asset_id = str(UUID(asset['Id']))
                break
            except (ValueError, KeyError, TypeError):
                continue
    size = row.get('ContentLength')
    return {
        'id': identifier, 'name': name, 'level': 'L2A', 'platform': match[1], 'baseline': match[2], 'tile': match[3],
        'acquired': acquired.isoformat(), 'processed': row.get('OriginDate'),
        'cloud_pct': cloud, 'local_cloud_pct': None, 'footprint': mapping(footprint),
        'coverage_pct': min(100, 100 * projected_area(intersection).area / projected_area(aoi).area),
        'online': row.get('Online') if type(row.get('Online')) is bool else None,
        'size_bytes': size if type(size) is int and size > 0 else None,
        'quicklook_id': asset_id, 'checksums': row.get('Checksum') or [],
        'download_source': DOWNLOAD, 'source': 'Copernicus Data Space Ecosystem',
    }


def check_response(response):
    messages = {
        401: ('CDSE_AUTH', 'Copernicus 认证失败或 Token 已过期'),
        403: ('CDSE_FORBIDDEN', 'Copernicus 账号无访问权限'),
        404: ('CDSE_MISSING', 'Copernicus 产品或资源已不存在'),
        429: ('CDSE_RATE_LIMIT', 'Copernicus 请求受限，请稍后重试'),
    }
    if response.status_code in messages:
        raise fail(response.status_code, *messages[response.status_code])
    if response.status_code != 200:
        raise fail(502, 'CDSE_UPSTREAM', 'Copernicus 返回异常响应，请稍后重试')


def bounded_get(client, url, *, params=None, limit=8_000_000):
    with client.stream('GET', url, params=params) as response:
        check_response(response)
        data = bytearray()
        for chunk in response.iter_bytes(65536):
            data.extend(chunk)
            if len(data) > limit:
                raise fail(502, 'CDSE_RESPONSE_LIMIT', 'Copernicus 响应超过读取限制')
        return bytes(data), response.headers.get('Content-Type', '').split(';')[0].lower()


def search(aoi, start: date, end: date, max_cloud, min_coverage, *, transport=None):
    import json

    boxes = aoi['external_bounds']
    if not boxes or len(boxes) > 12 or any(e - w > 5 or n - s > 5 for w, s, e, n in boxes):
        raise fail(422, 'AOI_LIMIT', '检索范围过宽或过于分散，请分次导入路线检索')
    conditions = ' or '.join(f"OData.CSC.Intersects(area=geography'SRID=4326;{box(*bounds).wkt}')"
                              for bounds in boxes)
    query = ("Collection/Name eq 'SENTINEL-2' and Attributes/OData.CSC.StringAttribute/any("
             "att:att/Name eq 'productType' and att/OData.CSC.StringAttribute/Value eq 'S2MSI2A')"
             f" and ContentDate/Start ge {start}T00:00:00.000Z"
             f" and ContentDate/Start lt {end + timedelta(days=1)}T00:00:00.000Z and ({conditions})")
    local = shape(aoi['geometry'])
    wugongshan = aoi.get('scope') == WUGONGSHAN_AOI_ID
    public_area = projected_area(box(*boxes[0])) if wugongshan else None
    products = {}
    invalid = 0
    truncated = False
    if not SEARCH_SLOT.acquire(blocking=False):
        raise fail(429, 'SEARCH_BUSY', '已有检索正在运行，请稍后重试')
    try:
        with httpx.Client(timeout=5, transport=transport, trust_env=False) as client:
            for page in range(MAX_PAGES):
                data, _ = bounded_get(client, f'{CATALOGUE}/Products', params={
                    '$filter': query, '$expand': 'Attributes,Assets', '$orderby': 'ContentDate/Start desc,Id asc',
                    '$top': PAGE_SIZE, '$skip': page * PAGE_SIZE,
                })
                response = json.loads(data)
                rows = response['value']
                if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
                    raise ValueError('无效目录响应')
                for row in rows:
                    try:
                        item = parse_product(row, local, start, end)
                    except (TypeError, ValueError, KeyError, AttributeError, GEOSException):
                        invalid += 1
                        continue
                    if item and item['coverage_pct'] >= min_coverage and (
                        (item['cloud_pct'] is None and not wugongshan) or
                        (item['cloud_pct'] is not None and item['cloud_pct'] <= max_cloud)
                    ):
                        if public_area is not None:
                            intersection = public_area.intersection(projected_area(shape(item['footprint'])))
                            item['catalogue_coverage_pct'] = min(100, 100 * intersection.area / public_area.area)
                        products[item['id']] = item
                truncated = bool(response.get('@OData.nextLink') or len(rows) == PAGE_SIZE)
                if not truncated:
                    break
    except httpx.HTTPError as exc:
        raise fail(502, 'CDSE_NETWORK', '无法连接 Copernicus，请检查本机网络后重试') from exc
    except (TypeError, KeyError, ValueError) as exc:
        raise fail(502, 'CDSE_FORMAT', '无法读取 Copernicus 产品目录响应') from exc
    finally:
        SEARCH_SLOT.release()
    return list(products.values()), truncated, invalid


def allowed_download_redirect(current, location):
    target = urljoin(current, location)
    parsed = urlsplit(target)
    if (parsed.scheme != 'https' or parsed.hostname not in {
        'download.dataspace.copernicus.eu', 'zipper.dataspace.copernicus.eu',
    } or parsed.port not in (443, None) or parsed.username or parsed.password):
        raise fail(502, 'CDSE_REDIRECT', '下载服务重定向不在允许的官方地址内')
    return target
