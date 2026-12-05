"""Explicitly approximate route coverage from valid-data midpoint samples."""
import math


def classify_sampled_coverage(coverage):
    """Classify two independent *estimated* ratios without inventing data.

    Full means both sampled route and AOI ratios are exactly one, not that
    every point has been exhaustively checked. A route with no measurable
    length cannot be classified as fully covered.
    """
    if not isinstance(coverage, dict):
        raise ValueError('覆盖率结果无效')
    route, area = coverage.get('route_coverage_ratio'), coverage.get('aoi_coverage_ratio')
    for ratio in (route, area):
        if ratio is not None and (isinstance(ratio, bool) or not isinstance(ratio, (int, float))
                                  or not math.isfinite(ratio) or not 0 <= ratio <= 1):
            raise ValueError('覆盖率须为 0 至 1 之间的有限数值')
    if area is None:
        raise ValueError('缺少 AOI 面积覆盖率')
    if route is None:
        return 'undetermined'
    if route == 1 and area == 1:
        return 'full'
    if route == 0 and area == 0:
        return 'none'
    return 'partial'


def route_coverage(samples, is_valid):
    """Return geodesic-length coverage estimate; never infer area coverage.

    is_valid(lon, lat) must check actual dataset footprint and NoData mask, not
    merely the bounding rectangle. None is treated as unavailable, not zero m.
    """
    total = covered = 0.0
    for lon, lat, length in samples:
        if not math.isfinite(length) or length < 0:
            raise ValueError('采样长度无效')
        total += length
        if is_valid(lon, lat) is True:
            covered += length
    return {'route_length_m': total, 'covered_length_m': covered,
            'route_coverage_ratio': covered / total if total else None,
            'buffer_area_coverage_ratio': None,
            'method': 'geodesic_midpoint_sampling', 'sample_count': len(samples)}


def rank_dem_candidates(candidates):
    """Rank only authorized DEMs with documented, mask-verified coverage.

    Scores are a transparent planning heuristic, not an accuracy guarantee.
    Callers must obtain coverage from valid-data masks, not bounding boxes.
    Unknown prerequisites are rejected rather than treated as zero coverage.
    """
    results = []
    ids = set()
    for item in candidates:
        dataset_id = item.get('dataset_id')
        if not isinstance(dataset_id, str) or not dataset_id.strip() or dataset_id in ids:
            raise ValueError('候选数据集 ID 缺失或重复')
        ids.add(dataset_id)
        reasons = []
        for field, label in [('source', '来源'), ('license', '许可证'), ('horizontal_crs', '水平坐标系'),
                             ('vertical_datum', '垂直基准'), ('acquired_on', '获取日期')]:
            if not isinstance(item.get(field), str) or not item[field].strip():
                reasons.append(f'缺少{label}')
        if item.get('license_permits_use') is not True:
            reasons.append('使用许可未确认')
        if item.get('vertical_transform_available') is not True:
            reasons.append('垂直基准无法确认转换')
        if item.get('coverage_method') != 'valid_mask_verified':
            reasons.append('有效覆盖未由数据掩膜验证')
        for field, label, low, high in [('route_coverage_ratio', '路线有效覆盖率', 0, 1),
                                        ('quality_score', '质量评分', 0, 1)]:
            value = item.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                reasons.append(f'{label}缺失或无效')
        resolution = item.get('native_resolution_m')
        if isinstance(resolution, bool) or not isinstance(resolution, (int, float)) or not math.isfinite(resolution) or resolution <= 0:
            reasons.append('原生分辨率缺失或无效')
        if item.get('route_coverage_ratio') == 0:
            reasons.append('路线无有效覆盖')
        if reasons:
            results.append({'dataset_id': dataset_id, 'eligible': False, 'score': None, 'reasons': reasons})
            continue
        coverage = item['route_coverage_ratio']
        quality = item['quality_score']
        resolution_score = 1 / (1 + resolution / 30)
        score = 0.65 * coverage + 0.20 * quality + 0.15 * resolution_score
        results.append({'dataset_id': dataset_id, 'eligible': True, 'score': score,
                        'reasons': [f'路线有效覆盖率 {coverage:.1%}', f'质量评分 {quality:.2f}',
                                    f'原生分辨率 {resolution:g} m',
                                    '许可与垂直转换已确认；分数为候选排序启发式']})
    return sorted(results, key=lambda row: (not row['eligible'], -(row['score'] or 0), row['dataset_id']))
