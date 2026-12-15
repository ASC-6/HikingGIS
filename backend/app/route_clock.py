"""Compare original clock observations only. No interpolation over missing clocks."""

from collections import Counter
from datetime import datetime, timezone

from pyproj import Geod

GEOD = Geod(ellps="WGS84")


def timing(segments):
    now = datetime.now(timezone.utc)
    reasons = Counter()
    before = first = last = None
    distance = covered = moving = stopped = gaps = 0.0
    ordered = complete = dates_ok = boundary_complete = True
    valid_edges = breaks = 0
    for segment in segments:
        if not segment:
            continue
        prev = None
        for i, p in enumerate(segment):
            raw = p.get("time")
            t = datetime.fromisoformat(raw) if raw else None
            if t and (
                t.tzinfo is None or t.year < 1980 or (t - now).total_seconds() > 86400
            ):
                t = None
                dates_ok = False
                reasons["日期异常"] += 1
            if t and before and t <= before:
                ordered = False
            if t:
                before = t
            else:
                complete = False
            if not i:
                if last is None:
                    first = t
                else:
                    breaks += 1
                    if t and last[1] and t > last[1]:
                        gaps += (t - last[1]).total_seconds()
                    else:
                        boundary_complete = False
                        reasons["段间时间不明"] += 1
            else:
                a = segment[i - 1]
                length = GEOD.inv(a["lon"], a["lat"], p["lon"], p["lat"])[2]
                distance += length
                seconds = (t - prev).total_seconds() if prev and t else None
                if seconds is None:
                    reasons["缺时间或时区"] += 1
                elif seconds <= 0:
                    reasons["重复或倒序"] += 1
                elif seconds > 120:
                    reasons["间隔超过 120 秒"] += 1
                elif length * 3.6 > seconds * 30:
                    reasons["速度超过 30 km/h"] += 1
                else:
                    valid_edges += 1
                    covered += length
                    if length * 3.6 >= seconds:
                        moving += seconds
                    else:
                        stopped += seconds
            prev = t
            last = (p, t)
    if not ordered:
        reasons["时间顺序异常"] += 1
    end = last[1] if last else None
    # Recorded endpoints are a separate observation, not a claim all in-between time is known.
    total = (end - first).total_seconds() if first and end and end > first else None
    return dict(
        version="clock-v2",
        total=total,
        moving=moving if valid_edges else None,
        stopped=stopped if valid_edges else None,
        breaks=breaks,
        gap=gaps if boundary_complete else None,
        reasons=dict(reasons),
        coverage=100 * covered / distance if distance else None,
        reliable=bool(total and valid_edges and complete and ordered and dates_ok and not reasons),
    )
