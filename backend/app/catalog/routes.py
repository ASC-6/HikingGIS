"""Explicit, private GPX persistence; source files are never modified."""
from __future__ import annotations

import hashlib
import math
import re
import struct
from datetime import datetime, timezone
from pathlib import Path

from pyproj import Geod
from shapely import to_wkb
from shapely.geometry import LineString

from .files import publish_bytes, resolve_relative
from .footprints import _functions
from app.terrain.track_structure import parse_track_structure

_SHA = re.compile(r'^[0-9a-f]{64}$')
_GEOD = Geod(ellps='WGS84')


def _route_path(root: Path, digest: str) -> tuple[str, Path]:
    if not isinstance(digest, str) or not _SHA.fullmatch(digest):
        raise ValueError('路线标识无效')
    relative = f'data/routes/{digest}.gpx'
    return relative, resolve_relative(root, relative)


def _geometry(coords):
    line = LineString(coords)
    west, south, east, north = line.bounds
    # Standard GeoPackage binary, little-endian XY envelope and EPSG:4326.
    return (b'GP\x00\x03' + struct.pack('<i4d', 4326, west, east, south, north)
            + to_wkb(line, byte_order=1))


def save_private_route(conn, root: Path, raw: bytes, *, display_name: str, confirmed: bool) -> dict:
    """Publish an exact GPX copy only after explicit confirmation, then register it.

    If the DB transaction fails, the safely published file remains available
    for recovery; source and previously saved copies are never replaced.
    """
    if confirmed is not True:
        raise ValueError('保存私人路线需要明确确认')
    if not isinstance(raw, bytes) or not raw or len(raw) > 10 * 1024 * 1024:
        raise ValueError('GPX 文件为空或超过大小限制')
    if not isinstance(display_name, str) or not display_name.strip() or len(display_name) > 200:
        raise ValueError('路线名称无效')
    structured = parse_track_structure(raw)
    track = structured['parsed']
    digest = hashlib.sha256(raw).hexdigest()
    relative, target = _route_path(root, digest)
    rows, omitted, length = [], 0, 0.0
    for mapping, segment in zip(structured['segments'], track['segments']):
        coords = [(point['lon'], point['lat']) for point in segment]
        if any(abs(a[0] - b[0]) > 180 for a, b in zip(coords, coords[1:])):
            raise ValueError('跨日期变更线的路线须先拆分，暂不保存空间几何')
        for a, b in zip(coords, coords[1:]):
            length += abs(_GEOD.inv(*a, *b)[2])
        if len(coords) < 2:
            omitted += 1
            continue
        rows.append((digest, _geometry(coords), mapping['track_index'], mapping['source_segment_index'], mapping['part_index']))
    existing = conn.execute('SELECT source_sha256 FROM routes_3d WHERE route_id=?', (digest,)).fetchone()
    if existing and existing[0] != digest:
        raise ValueError('路线标识冲突')
    if existing:
        indexed = conn.execute('''SELECT track_index,segment_index,part_index FROM route_segments
                                  WHERE route_id=? ORDER BY track_index,segment_index,part_index''', (digest,)).fetchall()
        expected = sorted((row[2], row[3], row[4]) for row in rows)
        if indexed != expected:
            raise ValueError('路线空间登记不完整，请检查目录；未覆盖已有记录')
    if target.exists():
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError('本地路线副本已存在但哈希不一致，未覆盖')
    else:
        publish_bytes(root, relative, raw)
    if existing:
        return {'route_id': digest, 'created': False, 'omitted_segments': omitted}
    _functions(conn)
    with conn:
        conn.execute('''INSERT INTO routes_3d(route_id,name,source_sha256,privacy,length_m,point_count,segment_count,imported_at)
                     VALUES(?,?,?,?,?,?,?,?)''', (digest, display_name.strip(), digest, 'private', length,
                     track['point_count'], len(track['segments']), datetime.now(timezone.utc).isoformat()))
        conn.executemany('''INSERT INTO route_segments(route_id,geom,track_index,segment_index,part_index)
                          VALUES(?,?,?,?,?)''', rows)
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('save','route',?)", (digest,))
    return {'route_id': digest, 'created': True, 'omitted_segments': omitted}


def list_saved_routes(conn) -> list[dict]:
    keys = ('route_id', 'name', 'privacy', 'length_m', 'point_count', 'segment_count', 'imported_at')
    return [dict(zip(keys, row)) for row in conn.execute('''SELECT route_id,name,privacy,length_m,
            point_count,segment_count,imported_at FROM routes_3d ORDER BY imported_at DESC,route_id''')]


def read_saved_route(conn, root: Path, route_id: str) -> bytes:
    _, target = _route_path(root, route_id)
    row = conn.execute('SELECT source_sha256 FROM routes_3d WHERE route_id=?', (route_id,)).fetchone()
    if not row or row[0] != route_id:
        raise ValueError('已保存路线不存在')
    if not target.is_file() or target.stat().st_size > 10 * 1024 * 1024:
        raise ValueError('本地路线副本缺失或过大')
    data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != row[0]:
        raise ValueError('本地路线副本哈希不一致')
    return data


def link_saved_route(conn, *, route_id: str, product_id: str, route_coverage: float | None,
                     aoi_coverage: float, confirmed: bool) -> bool:
    """Link a saved route to an existing product; never overwrite a prior link."""
    if confirmed is not True:
        raise ValueError('关联路线与产品需要明确确认')
    for ratio in (route_coverage, aoi_coverage):
        if ratio is not None and (isinstance(ratio, bool) or not isinstance(ratio, (int, float))
                                  or not math.isfinite(ratio) or not 0 <= ratio <= 1):
            raise ValueError('覆盖率无效')
    if route_coverage is None or aoi_coverage is None or route_coverage <= 0 or aoi_coverage <= 0:
        raise ValueError('路线或缓冲区没有可确认的有效覆盖，无法关联')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT 1 FROM routes_3d WHERE route_id=?', (route_id,)).fetchone():
            raise ValueError('请先明确保存当前路线')
        if not conn.execute("SELECT 1 FROM terrain_products WHERE product_id=? AND status='ready'", (product_id,)).fetchone():
            raise ValueError('地形产品不存在或不可用')
        if conn.execute('SELECT 1 FROM route_terrain_links WHERE route_id=? AND product_id=?', (route_id, product_id)).fetchone():
            return False
        conn.execute('''INSERT INTO route_terrain_links(route_id,product_id,route_coverage,aoi_coverage,selection_reason)
                        VALUES(?,?,?,?,?)''', (route_id, product_id, route_coverage, aoi_coverage, '用户选择；覆盖率为采样估计'))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('link','route',?)", (route_id,))
    return True
