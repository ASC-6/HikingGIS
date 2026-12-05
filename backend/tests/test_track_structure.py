import pytest

from app.gpx import GPXError, parse_gpx
from app.terrain.track_structure import parse_track_structure


def test_track_segment_lineage_and_invalid_breaks():
    data = b'''<gpx><trk><trkseg><trkpt lat="0" lon="0"/><trkpt lat="99" lon="0"/>
    <trkpt lat="1" lon="1"/><trkpt lat="99" lon="0"/></trkseg><trkseg/></trk>
    <trk><trkseg><trkpt lat="2" lon="2"/></trkseg></trk><trk/></gpx>'''
    result = parse_track_structure(data)
    assert result['track_count'] == 3
    assert [t['segment_count'] for t in result['tracks']] == [2, 1, 0]
    assert [(s['track_index'], s['source_segment_index'], s['part_index'], s['source_point_indices'])
            for s in result['segments']] == [(0, 0, 0, [0]), (0, 0, 1, [2]),
                                              (0, 0, 2, []), (0, 1, 0, []), (1, 0, 0, [0])]


def test_mismatched_parsed_result_and_unsafe_xml_rejected():
    data = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"/></trkseg></trk></gpx>'
    parsed = parse_gpx(data)
    parsed['segments'][0][0]['lat'] = 3
    with pytest.raises(GPXError, match='不一致'):
        parse_track_structure(data, parsed=parsed)
    with pytest.raises(GPXError):
        parse_track_structure(b'<!DOCTYPE gpx [<!ENTITY x "x">]><gpx>&x;</gpx>')
