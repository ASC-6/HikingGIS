"""Recover source track/segment lineage without changing the GPX parser."""
from math import isfinite

from defusedxml import ElementTree as ET

from app.gpx import GPXError, parse_gpx


def _name(element):
    return element.tag.rsplit('}', 1)[-1]


def parse_track_structure(data, *, parsed=None):
    """Map every parsed segment to source indices, rejecting inconsistent input.

    Source indices count only trk/trkseg/trkpt elements. Each bad coordinate
    closes the current nonempty run; each source segment also has a final run,
    including empty runs, exactly as the existing parser behaves.
    """
    authoritative = parse_gpx(data)
    if parsed is not None and parsed != authoritative:
        raise GPXError('轨迹解析结果与原始 GPX 不一致')
    root = ET.fromstring(data)  # validated by parse_gpx, including XML protections
    mapping = []
    tracks = []
    for track_index, track in enumerate(child for child in root if _name(child) == 'trk'):
        source_segments = [child for child in track if _name(child) == 'trkseg']
        tracks.append({'track_index': track_index, 'segment_count': len(source_segments)})
        for source_index, segment in enumerate(source_segments):
            run = []
            part_index = 0

            def emit():
                nonlocal part_index
                output_index = len(mapping)
                if output_index >= len(authoritative['segments']):
                    raise GPXError('轨迹分段映射数量不一致')
                actual = authoritative['segments'][output_index]
                coords = [(p['lon'], p['lat']) for p in actual]
                if coords != [(p[1], p[2]) for p in run]:
                    raise GPXError('轨迹分段映射坐标不一致')
                mapping.append({'output_segment_index': output_index,
                                'track_index': track_index, 'source_segment_index': source_index,
                                'part_index': part_index,
                                'source_point_indices': [p[0] for p in run]})
                part_index += 1

            for point_index, point in enumerate(child for child in segment if _name(child) == 'trkpt'):
                try:
                    lon, lat = float(point.attrib['lon']), float(point.attrib['lat'])
                    if not (isfinite(lon) and isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                        raise ValueError('invalid coordinate')
                except (KeyError, ValueError):
                    if run:
                        emit()
                        run = []
                    continue
                run.append((point_index, lon, lat))
            emit()
    if len(mapping) != len(authoritative['segments']):
        raise GPXError('轨迹分段映射数量不一致')
    return {'track_count': len(tracks), 'tracks': tracks, 'segments': mapping, 'parsed': authoritative}
