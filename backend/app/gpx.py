"""GPX 1.0/1.1 parser. Coordinates are WGS84 degrees; no distance is computed in M1."""

from datetime import datetime, timezone
from math import isfinite
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException


class GPXError(ValueError):
    pass


def _name(element):
    return element.tag.rsplit("}", 1)[-1]


def parse_gpx(data: bytes):
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise GPXError("GPX XML 格式无效") from exc
    except (ValueError, TypeError, DefusedXmlException) as exc:
        raise GPXError("GPX 包含不允许的 XML 内容") from exc
    if _name(root) != "gpx":
        raise GPXError("文件根节点不是 GPX")

    segments = []
    track_name = None
    waypoints = []
    for child in root:
        if _name(child) == "wpt":
            try:
                lat, lon = float(child.attrib["lat"]), float(child.attrib["lon"])
                if isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
                    waypoints.append({"lat": lat, "lon": lon, "name": next((sub.text for sub in child if _name(sub) == "name" and sub.text), "未命名标记")})
            except (KeyError, ValueError):
                pass
    invalid = 0
    invalid_breaks = 0
    missing_elevation = 0
    missing_time = 0
    unzoned_time = 0
    time_offsets = set()
    for track in root:
        if _name(track) != "trk":
            continue
        if track_name is None:
            track_name = next((child.text.strip() for child in track if _name(child) == "name" and child.text and child.text.strip()), None)
        for segment in track:
            if _name(segment) != "trkseg":
                continue
            points = []
            for point in segment:
                if _name(point) != "trkpt":
                    continue
                try:
                    lat = float(point.attrib["lat"])
                    lon = float(point.attrib["lon"])
                    if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                        raise ValueError()
                except (KeyError, ValueError):
                    invalid += 1
                    # Removing an interior point must not invent a new edge across bad data.
                    if points:
                        segments.append(points)
                        points = []
                        invalid_breaks += 1
                    continue
                ele = None
                time = None
                time_raw = None
                for child in point:
                    if _name(child) == "ele":
                        try:
                            candidate = float(child.text)
                            ele = candidate if isfinite(candidate) else None
                        except (TypeError, ValueError):
                            pass
                    elif _name(child) == "time" and child.text:
                        time_raw = child.text.strip() or None
                        if time_raw is None:
                            continue
                        try:
                            recorded = datetime.fromisoformat(time_raw.replace("Z", "+00:00"))
                        except ValueError:
                            raise GPXError("GPX 时间格式无效") from None
                        if recorded.tzinfo is None or recorded.utcoffset() is None:
                            unzoned_time += 1
                        else:
                            time_offsets.add(recorded.utcoffset())
                            time = recorded.astimezone(timezone.utc).isoformat()
                if ele is None:
                    missing_elevation += 1
                if time_raw is None:
                    missing_time += 1
                points.append({"lon": lon, "lat": lat, "elevation_m": ele, "time": time, "time_original": time_raw})
            segments.append(points)

    if not any(segments):
        raise GPXError("GPX 不包含有效轨迹点")
    all_points = [p for segment in segments for p in segment]
    bounds = {
        "west": min(p["lon"] for p in all_points),
        "south": min(p["lat"] for p in all_points),
        "east": max(p["lon"] for p in all_points),
        "north": max(p["lat"] for p in all_points),
    }
    warnings = []
    if invalid:
        warnings.append(f"已跳过 {invalid} 个无效坐标点")
    if invalid_breaks:
        warnings.append(f"无效坐标造成 {invalid_breaks} 处记录中断，已拆段且不连接断点")
    if missing_elevation:
        warnings.append(f"{missing_elevation} 个点缺少 GPS 高程")
    if len(time_offsets) > 1:
        warnings.append("记录包含不同 UTC 偏移，已统一转换为 UTC 后比较起止时间")
    if unzoned_time:
        warnings.append(f"{unzoned_time} 个点的时间未声明时区，已保留原文但不参与起止时间统计；不会猜测时区")
    if missing_time:
        warnings.append(f"{missing_time} 个有效轨迹点缺少记录时间；日期仅依据有时区的有效时间")
    if any(not s for s in segments):
        warnings.append("存在空轨迹段")
    times = [datetime.fromisoformat(p["time"]) for p in all_points if p["time"]]
    if not times:
        warnings.append("没有带时区的有效记录时间，记录日期不可用")
    return {"segments": segments, "point_count": len(all_points), "bounds": bounds, "warnings": warnings,
            "name": track_name or "未命名轨迹", "start_time": min(times).isoformat() if times else None,
            "end_time": max(times).isoformat() if times else None, "waypoints": waypoints}
