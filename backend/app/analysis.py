"""WGS84 geodesic route analysis. Horizontal units are metres, elevations are GPX metres."""

from math import isfinite

from pyproj import Geod

from .route_clock import timing

GEOD = Geod(ellps="WGS84")
CLIMB_THRESHOLD_M = 3.0
SMOOTH_WINDOW = 5


def slope_summary(profile):
    """Length weighting uses within-segment horizontal metres, never sample counts."""
    lengths = {"uphill_m": 0.0, "level_m": 0.0, "downhill_m": 0.0}
    weighted = covered = 0.0
    maximum = None
    uphill = downhill = None
    for previous, sample in zip(profile, profile[1:]):
        length = sample["distance_m"] - previous["distance_m"]
        slope = sample["slope_pct"]
        if (sample["segment_index"] != previous["segment_index"] or length <= 0 or
                slope is None or not isfinite(slope) or previous["elevation_m"] is None or sample["elevation_m"] is None):
            continue
        category = "uphill_m" if slope >= 5 else "downhill_m" if slope <= -5 else "level_m"
        lengths[category] += length
        weighted += abs(slope) * length
        covered += length
        maximum = max(abs(slope), maximum or 0)
        if slope > 0 and (uphill is None or slope > uphill["slope_pct"]):
            uphill = sample
        if slope < 0 and (downhill is None or slope < downhill["slope_pct"]):
            downhill = sample
    # Largest remainder at 0.1% precision: display totals exactly 100%, including thirds.
    shares = [value / covered * 1000 if covered else 0 for value in lengths.values()]
    tenths = [int(value) for value in shares]
    if covered:
        for index in sorted(range(3), key=lambda i: shares[i] - tenths[i], reverse=True)[:1000 - sum(tenths)]:
            tenths[index] += 1
    return {**{key: round(value, 2) for key, value in lengths.items()},
            **dict(zip(("uphill_pct", "level_pct", "downhill_pct"), [v / 10 for v in tenths])),
            "mean_abs_slope_pct": round(weighted / covered, 2) if covered else None,
            "max_abs_slope_pct": round(maximum, 2) if maximum is not None else None,
            "slope_covered_m": round(covered, 2), "max_uphill_point": uphill, "max_downhill_point": downhill}


def analyze(track: dict, spacing_m: float = 20.0, elevation_sampler=None, elevation_source="GPX GPS", vertical_datum="GPX 未声明，不能与 DEM 高程直接比较") -> dict:
    if not isfinite(spacing_m) or not 5 <= spacing_m <= 200:
        raise ValueError("采样间距须为 5–200 米")
    profile = []
    distance_total = 0.0
    ascent = descent = 0.0
    elevations = []
    missing = 0
    for segment_index, segment in enumerate(track["segments"]):
        if not segment:
            continue
        cumulative = [0.0]
        for a, b in zip(segment, segment[1:]):
            _, _, length = GEOD.inv(a["lon"], a["lat"], b["lon"], b["lat"])
            cumulative.append(cumulative[-1] + max(0.0, length))
        segment_length = cumulative[-1]
        targets = [i * spacing_m for i in range(int(segment_length // spacing_m) + 1)]
        # Geodesic summation may put an exact multiple a few ulps either side.
        if len(targets) > 1 and abs(targets[-1] - segment_length) <= 1e-7:
            targets[-1] = segment_length
        elif targets[-1] < segment_length:
            targets.append(segment_length)
        sampled = []
        cursor = 0
        for target in targets:
            while cursor + 1 < len(cumulative) - 1 and cumulative[cursor + 1] < target:
                cursor += 1
            if cursor + 1 >= len(segment):
                a = b = segment[-1]
                ratio = 0.0
            else:
                a, b = segment[cursor], segment[cursor + 1]
                length = cumulative[cursor + 1] - cumulative[cursor]
                ratio = (target - cumulative[cursor]) / length if length > 0 else 0.0
            if a is b or ratio == 0:
                lon, lat = a["lon"], a["lat"]
            else:
                azimuth, _, _ = GEOD.inv(a["lon"], a["lat"], b["lon"], b["lat"])
                lon, lat, _ = GEOD.fwd(a["lon"], a["lat"], azimuth, target - cumulative[cursor])
            left, right = a["elevation_m"], b["elevation_m"]
            # Exact recorded endpoints do not depend on the other endpoint.
            # Interior positions still require two valid elevations: never fill a gap.
            if ratio == 0:
                elevation = left
            elif ratio == 1:
                elevation = right
            else:
                elevation = left + (right - left) * ratio if left is not None and right is not None else None
            if elevation_sampler is not None:
                elevation = elevation_sampler(lon, lat)
            # Reuse the exact distance bracket and WGS84 interpolation above.
            # This traces the profile POSITION, not the source of the median elevation.
            left_index = cursor if cursor < len(segment) else len(segment) - 1
            right_index = min(left_index + 1, len(segment) - 1)
            exact_index = left_index if ratio == 0 else right_index if ratio == 1 else None
            location = {
                "method": "original_point" if exact_index is not None else "geodesic_interpolation",
                "segment_index": segment_index,
                "left_point_index": exact_index if exact_index is not None else left_index,
                "right_point_index": exact_index if exact_index is not None else right_index,
                "fraction": 0.0 if exact_index is not None else ratio,
                "segment_distance_m": target,
                "segment_start_m": distance_total,
                "segment_end_m": distance_total + segment_length,
                "left_distance_m": cumulative[exact_index if exact_index is not None else left_index],
                "right_distance_m": cumulative[exact_index if exact_index is not None else right_index],
            }
            sampled.append({"distance_m": distance_total + target, "segment_index": segment_index, "lat": lat, "lon": lon, "elevation_m": elevation, "slope_pct": None, "location": location})
        # Flag raw elevation gaps even when shorter than the sampling step.
        if elevation_sampler is None:
            for k, point in enumerate(segment):
                if point["elevation_m"] is None:
                    edge = max(1, int(cumulative[k-1 if k else 0] // spacing_m) + 1)
                    for j in range(edge, min(len(targets), int(cumulative[min(k+1,len(segment)-1)] // spacing_m) + 2)):
                        if targets[j-1] < cumulative[min(k+1, len(segment)-1)] and targets[j] > cumulative[max(k-1,0)]:
                            sampled[j]["gap"] = True
        # Median smoothing only within a segment. Missing values stay missing.
        smooth = []
        for i, sample in enumerate(sampled):
            if sample["elevation_m"] is None:
                smooth.append(None)
                missing += 1
                continue
            neighbors = sorted(s["elevation_m"] for s in sampled[max(0, i - 2): i + 3] if s["elevation_m"] is not None)
            smooth.append(neighbors[len(neighbors) // 2])
        previous = None
        for i, sample in enumerate(sampled):
            sample["elevation_m"] = smooth[i]
            if smooth[i] is not None:
                elevations.append(smooth[i])
            if previous is not None and smooth[i] is not None and smooth[previous] is not None:
                horizontal = sample["distance_m"] - sampled[previous]["distance_m"]
                if horizontal > 0:
                    change = smooth[i] - smooth[previous]
                    sample["slope_pct"] = round(change / horizontal * 100, 2)
                    if change >= CLIMB_THRESHOLD_M - 1e-9:
                        ascent += change
                    elif change <= -CLIMB_THRESHOLD_M + 1e-9:
                        descent -= change
            previous = i if smooth[i] is not None else None
        profile.extend(sampled)
        distance_total += segment_length
    warnings = list(track["warnings"])
    if missing:
        warnings.append(f"{missing} 个剖面采样点缺少 {elevation_source} 高程；对应坡度为空")
    if not elevations:
        warnings.append(f"轨迹没有可用 {elevation_source} 高程，无法计算爬升、下降和坡度")
    if elevation_sampler is None:
        warnings.append("未加载 DEM；分析高程来自 GPX GPS，垂直基准未声明")
    else:
        warnings.append("本地 DEM 仅用于后端剖面采样，不代表已加载三维地形")
    summary = slope_summary(profile)
    if summary["slope_covered_m"] == 0:
        warnings.append("没有连续有效的正长度高程区间，累计爬升、下降与坡度指标不可用")
    valid = [point for point in profile if point["elevation_m"] is not None]
    if (summary["max_abs_slope_pct"] or 0) > 60:
        warnings.append("存在绝对值超过 60% 的局部坡度，可能受 GPS 噪声或短末端区间影响；仅供探索，不作安全结论")
    if summary["slope_covered_m"] < distance_total - 0.02:
        warnings.append("部分水平距离缺少连续有效高程，不纳入坡度分类；爬升与下降也仅覆盖有效相邻区间")
    return {
        "distance_m": round(distance_total, 2),
        "ascent_m": round(ascent, 2) if summary["slope_covered_m"] > 0 else None,
        "descent_m": round(descent, 2) if summary["slope_covered_m"] > 0 else None,
        "min_elevation_m": round(min(elevations), 2) if elevations else None,
        "max_elevation_m": round(max(elevations), 2) if elevations else None,
        "elevation_source": elevation_source,
        "horizontal_crs": "EPSG:4326 / WGS84 椭球测地线",
        "vertical_datum": vertical_datum,
        "parameters": {"spacing_m": spacing_m, "smoothing": "每段独立 5 点中值滤波", "climb_threshold_m": CLIMB_THRESHOLD_M},
        "profile": profile,
        "timing": timing(track["segments"]),
        "slope_summary": summary,
        "elevation_range_m": round(max(elevations) - min(elevations), 2) if elevations else None,
        "highest_point": max(valid, key=lambda p: p["elevation_m"]) if valid else None,
        "lowest_point": min(valid, key=lambda p: p["elevation_m"]) if valid else None,
        "elevation_coverage_pct": round(len(valid) / len(profile) * 100, 2) if profile else 0,
        "slope_coverage_pct": round(summary["slope_covered_m"] / distance_total * 100, 2) if distance_total else 0,
        "warnings": warnings,
    }
