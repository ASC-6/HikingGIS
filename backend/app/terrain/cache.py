"""Deterministic cache keys for terrain inputs, without retaining route coordinates."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence

_SHA256 = re.compile(r'^[0-9a-f]{64}$')


def terrain_cache_key(*, segments: Sequence[Sequence[Sequence[float]]], source_sha256: str,
                      geoid_sha256: str | None, vertical_datum: str, config: Mapping,
                      algorithm_version: str, provider_version: str | None = None) -> str:
    """Hash all material inputs; caller must supply validated, non-secret configuration.

    Segments and their order are significant, including empty and single-point
    segments. The result does not embed route coordinates or source paths.
    """
    if not _SHA256.fullmatch(source_sha256) or (geoid_sha256 is not None and not _SHA256.fullmatch(geoid_sha256)):
        raise ValueError('来源和基准网格必须使用小写 SHA256')
    if not isinstance(vertical_datum, str) or not vertical_datum.strip() or not isinstance(algorithm_version, str) or not algorithm_version.strip():
        raise ValueError('缺少垂直基准或算法版本')
    if provider_version is not None and (not isinstance(provider_version, str) or not provider_version.strip()):
        raise ValueError('全球数据版本无效')
    if not isinstance(config, Mapping) or not config:
        raise ValueError('处理参数不能为空')
    normalized = []
    for segment in segments:
        points = []
        for point in segment:
            if len(point) != 2 or isinstance(point[0], bool) or isinstance(point[1], bool):
                raise ValueError('轨迹点须为经纬度')
            lon, lat = float(point[0]), float(point[1])
            if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
                raise ValueError('轨迹坐标无效')
            points.append([0.0 if lon == 0 else lon, 0.0 if lat == 0 else lat])
        normalized.append(points)
    if not any(normalized):
        raise ValueError('轨迹没有坐标')
    document = {'schema': 1, 'segments': normalized, 'source_sha256': source_sha256,
                'geoid_sha256': geoid_sha256, 'vertical_datum': vertical_datum,
                'config': dict(config), 'algorithm_version': algorithm_version,
                'provider_version': provider_version}
    try:
        payload = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise ValueError('处理参数无法规范化') from exc
    return hashlib.sha256(payload).hexdigest()
