"""Opt-in real CDSE observation for the predeclared public AOI and approved products."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from app.sentinel_api import make_router
from app.sentinel_catalog import DOWNLOAD, access_token, allowed_download_redirect, fail

PUBLIC_TRACK = {'segments': [[{'lon': 11.592, 'lat': 48.145}, {'lon': 11.598, 'lat': 48.149}]]}
PUBLIC_EXTENT = [[11.58, 48.14, 11.61, 48.16]]
START, END = '2026-10-01', '2026-10-31'
EVIDENCE = Path('docs/v2.9.1/screenshots')


def observe_catalogue():
    app = FastAPI()
    app.include_router(make_router({'public-test': PUBLIC_TRACK}))
    with TestClient(app) as client:
        local = {'track_id': 'public-test', 'buffer_m': 500}
        aoi = client.post('/api/sentinel/aoi', json=local).json()
        if aoi['external_bounds'] != PUBLIC_EXTENT:
            raise ValueError('发送范围与预先确认的公开测试范围不符')
        result = {'test': 'CDSE real public catalogue', 'bounds': PUBLIC_EXTENT, 'start': START, 'end': END}
        response = client.post('/api/sentinel/search', json={
            **local, 'aoi_id': aoi['aoi_id'], 'authorized': True, 'start': START, 'end': END,
        })
        result['status'] = response.status_code
        if not response.is_success:
            return {**result, 'error': response.json()}
        data = response.json()
        result.update(products=data['products'], truncated=data['truncated'], skipped=data['skipped'])
        ordered = sorted(data['products'], key=lambda p: (p['online'] is not True, -p['coverage_pct'],
                         p['cloud_pct'] if p['cloud_pct'] is not None else 101., p['id']))
        candidate = next((p for p in ordered if p['quicklook_id']), None)
        if candidate is not None:
            image = client.get(f"/api/sentinel/preview/{data['search_id']}/{candidate['id']}")
            result['preview'] = {'id': candidate['id'], 'status': image.status_code,
                                 'type': image.headers.get('Content-Type'), 'size_bytes': len(image.content)}
            if image.is_success:
                result['preview']['sha256'] = sha256(image.content).hexdigest()
        else:
            result['preview'] = {'available': False}
        if ordered:
            ids = [p['id'] for p in ordered[:2]]
            union = client.post('/api/sentinel/coverage', json={'search_id': data['search_id'], 'ids': ids})
            result['union'] = {'ids': ids, 'status': union.status_code,
                               'coverage_pct': union.json().get('coverage_pct')}
        return result


def probe_range(product_id, token, *, transport=None):
    url = f'{DOWNLOAD}/Products({product_id})/$value'
    start = monotonic()
    redirects = 0
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), transport=transport, trust_env=False) as client:
        for _ in range(5):
            with client.stream('GET', url, headers={'Authorization': f'Bearer {token}',
                                                     'Accept-Encoding': 'identity', 'Range': 'bytes=0-0'}) as response:
                if response.is_redirect and 'Location' in response.headers:
                    url = allowed_download_redirect(url, response.headers['Location'])
                    redirects += 1
                    continue
                content_range = response.headers.get('Content-Range', '')
                match = re.fullmatch(r'bytes 0-0/([1-9][0-9]*)', content_range)
                etag = response.headers.get('ETag', '')
                strong_etag = etag.startswith('"') and etag.endswith('"') and len(etag) >= 2
                return {'test': 'CDSE product archive range header', 'id': product_id, 'status': response.status_code,
                        'bytes_0_0_confirmed': response.status_code == 206 and match is not None,
                        'total_bytes': int(match[1]) if match else None, 'strong_etag_present': strong_etag,
                        'last_modified_present': bool(response.headers.get('Last-Modified')),
                        'etag_sha256': sha256(etag.encode()).hexdigest() if strong_etag else None,
                        'redirects': redirects, 'seconds': round(monotonic() - start, 3)}
    raise fail(502, 'CDSE_REDIRECT', '下载重定向次数超限')


def main():
    parser = ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--authorized-public-catalogue', action='store_true',
                        help='仅在公开 AOI 和日期获得明确授权后执行目录/快览请求')
    action.add_argument('--authorized-range', type=UUID, metavar='PRODUCT_ID',
                        help='仅在该产品下载端点的 Range 探查已获授权时执行')
    args = parser.parse_args()
    token = access_token() if args.authorized_range else None
    if args.authorized_range and not token:
        parser.error('请在本机配置下载令牌。')
    started = monotonic()
    try:
        result = (probe_range(str(args.authorized_range), token) if args.authorized_range else observe_catalogue())
    except httpx.HTTPError:
        result = {'status': None, 'error': 'CDSE_NETWORK'}
    stamp = datetime.now(timezone.utc)
    result.update(observed_utc=stamp.isoformat(), elapsed_seconds=round(monotonic() - started, 3))
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f'cdse-{stamp:%Y%m%dT%H%M%S}-{uuid4().hex[:8]}.json'
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'evidence': str(path), 'status': result['status'],
                      'candidate_count': len(result.get('products', []))}, ensure_ascii=False))
    return 0 if result['status'] in {200, 206} else 1


if __name__ == '__main__':
    raise SystemExit(main())
