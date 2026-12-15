"""GPX segment sampling on WGS84; no interpolation between segments."""
import math

from pyproj import CRS, Geod, Transformer
from shapely import affinity, transform
from shapely.geometry import LineString, Point, box, mapping

GEOD = Geod(ellps='WGS84')


def sample_segments(segments, spacing_m=100.0, *, max_samples=200000):
    """Return (lon, lat, represented length m) midpoint samples per segment.

    Sampling does not connect separate segments. Longitude is wrapped by PROJ,
    so paths crossing the date line follow the short geodesic. Zero-length
    segments carry no length; no height is inferred from GPX.
    """
    if not math.isfinite(spacing_m) or spacing_m <= 0:
        raise ValueError('采样间距必须为正数，单位米')
    if isinstance(max_samples, bool) or not isinstance(max_samples, int) or max_samples < 1:
        raise ValueError('采样预算无效')
    samples = []
    for segment in segments:
        points = []
        for lon, lat in segment:
            if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError('轨迹坐标无效')
            points.append((lon, lat))
        for (lon1, lat1), (lon2, lat2) in zip(points, points[1:]):
            azimuth, _, distance = GEOD.inv(lon1, lat1, lon2, lat2)
            if distance <= 0:
                continue
            count = math.ceil(distance / spacing_m)
            if count > max_samples - len(samples):
                raise ValueError('轨迹采样超出安全预算，请分块处理')
            length = distance / count
            for index in range(count):
                lon, lat, _ = GEOD.fwd(lon1, lat1, azimuth, (index + .5) * length)
                samples.append((lon, lat, length))
    return samples


def buffered_chunks(segments, buffer_m, *, max_chunk_m=20000, sample_step_m=250,
                    max_chunks=512, max_points=100000):
    """Return date-line-safe GeoJSON corridor chunks, using local AEQD metres.

    Edges are densified on WGS84 geodesics, then buffered in a local azimuthal
    equidistant projection per chunk. This approximates, not guarantees, an
    exact geodesic corridor. Near-pole and over-budget cases are rejected.
    """
    vals = (buffer_m, max_chunk_m, sample_step_m)
    if any(not math.isfinite(v) or v <= 0 for v in vals):
        raise ValueError('缓冲、分块和采样距离必须为正数，单位米')
    if buffer_m > 50000 or max_chunk_m > 50000 or sample_step_m > max_chunk_m:
        raise ValueError('缓冲参数超出安全范围')
    features = []
    point_count = 0

    def emit(points, segment_index):
        if len(features) >= max_chunks:
            raise ValueError('分块数量超出预算')
        lon0, lat0 = points[len(points) // 2]
        if any(abs(lat) > 85 for _, lat in points):
            raise ValueError('极区路线暂不支持局部投影缓冲')
        local = CRS.from_proj4(f'+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m')
        forward = Transformer.from_crs('EPSG:4326', local, always_xy=True).transform
        inverse = Transformer.from_crs(local, 'EPSG:4326', always_xy=True).transform
        projected = [forward(lon, lat) for lon, lat in points]
        geometry = Point(projected[0]) if len(projected) == 1 else LineString(projected)
        polygon = transform(geometry.buffer(buffer_m, quad_segs=16), inverse, interleaved=False)
        # Unwrap around the chunk centre before intersecting the two hemispheres.
        polygon = transform(polygon, lambda x, y: (lon0 + ((x - lon0 + 180) % 360) - 180, y), interleaved=False)
        for shift in (-360, 0, 360):
            piece = affinity.translate(polygon, xoff=shift).intersection(box(-180, -90, 180, 90))
            if not piece.is_empty and piece.area > 0:
                features.append({'type': 'Feature', 'geometry': mapping(piece),
                                 'properties': {'segment_index': segment_index,
                                                'projection': 'local_aeqd',
                                                'buffer_m': buffer_m}})
                if len(features) > max_chunks:
                    raise ValueError('分块数量超出预算')

    for segment_index, segment in enumerate(segments):
        points = list(segment)
        for lon, lat in points:
            if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError('轨迹坐标无效')
        if not points:
            continue
        chunk = [points[0]]
        length_in_chunk = 0.0
        point_count += 1
        for first, second in zip(points, points[1:]):
            azimuth, _, distance = GEOD.inv(*first, *second)
            count = max(1, math.ceil(distance / sample_step_m))
            if point_count + count > max_points:
                raise ValueError('采样点数量超出预算')
            step = distance / count
            for i in range(1, count + 1):
                lon, lat, _ = GEOD.fwd(*first, azimuth, min(distance, i * step))
                point = (lon, lat)
                if length_in_chunk + step > max_chunk_m and len(chunk) > 1:
                    emit(chunk, segment_index)
                    chunk = [chunk[-1]]
                    length_in_chunk = 0
                chunk.append(point)
                length_in_chunk += step
                point_count += 1
        emit(chunk, segment_index)
    if not features:
        raise ValueError('轨迹没有可缓冲的点')
    return {'type': 'FeatureCollection', 'features': features,
            'method': 'WGS84 geodesic densification and local AEQD planar buffer',
            'approximate': True, 'sample_step_m': sample_step_m}
