"""Position lineage must reuse the original segment and WGS84 distance axis."""
from pathlib import Path

import pytest

from app.analysis import GEOD, analyze
from app.gpx import parse_gpx


def verify_location(track, point):
    loc = point['location']
    segment = track['segments'][point['segment_index']]
    assert loc['segment_index'] == point['segment_index']
    a, b = segment[loc['left_point_index']], segment[loc['right_point_index']]
    assert loc['segment_start_m'] + loc['segment_distance_m'] == pytest.approx(point['distance_m'])
    assert loc['segment_start_m'] <= point['distance_m'] <= loc['segment_end_m']
    assert loc['left_distance_m'] <= loc['segment_distance_m'] <= loc['right_distance_m']
    if loc['method'] == 'original_point':
        assert a is b
        assert (point['lon'], point['lat']) == pytest.approx((a['lon'], a['lat']), abs=1e-10)
    else:
        assert loc['right_point_index'] == loc['left_point_index'] + 1
        azimuth, _, length = GEOD.inv(a['lon'], a['lat'], b['lon'], b['lat'])
        lon, lat, _ = GEOD.fwd(a['lon'], a['lat'], azimuth, loc['segment_distance_m'] - loc['left_distance_m'])
        assert (point['lon'], point['lat']) == pytest.approx((lon, lat), abs=1e-10)
        assert length * loc['fraction'] == pytest.approx(loc['segment_distance_m'] - loc['left_distance_m'])


@pytest.mark.parametrize('filename', ['wugongshan-original.gpx', '26430泰山红门↑东御道↓.gpx'])
def test_real_extrema_and_all_profile_positions(filename):
    path = Path(__file__).resolve().parents[2] / 'data/raw' / filename
    if not path.exists():
        pytest.skip('Private local GPX not available')
    track = parse_gpx(path.read_bytes())
    result = analyze(track)
    for point in result['profile']:
        verify_location(track, point)
    for key in ['highest_point', 'lowest_point']:
        verify_location(track, result[key])


def test_segment_boundaries_missing_coordinates_and_elevation():
    track = parse_gpx(b'<gpx><trk><trkseg><trkpt lon="0" lat="0"><ele>10</ele></trkpt><trkpt lon="0.001" lat="0"/><trkpt lat="0"/><trkpt lon="40" lat="20"><ele>100</ele></trkpt><trkpt lon="40.001" lat="20"><ele>200</ele></trkpt></trkseg></trk></gpx>')
    assert len(track['segments']) == 2  # bad coordinate breaks, never bridged
    result = analyze(track)
    for point in result['profile']:
        verify_location(track, point)
    first_end = [p for p in result['profile'] if p['segment_index'] == 0][-1]
    next_start = [p for p in result['profile'] if p['segment_index'] == 1][0]
    assert first_end['distance_m'] == next_start['distance_m']
    assert first_end['lon'] < 1 and next_start['lon'] == 40
    assert first_end['elevation_m'] is None


def test_exact_endpoints_singleton_and_repeated_coordinates():
    for coordinates in [[(0, 0, 10)], [(0, 0, 10), (0, 0, 20), (.001, 0, 30)]]:
        track = {'segments': [[{'lon': x, 'lat': y, 'elevation_m': z} for x, y, z in coordinates]], 'warnings': []}
        result = analyze(track)
        for point in result['profile']:
            verify_location(track, point)
        assert result['profile'][0]['location']['method'] == 'original_point'
        assert result['profile'][-1]['location']['method'] == 'original_point'
        assert result['profile'][-1]['location']['right_point_index'] == len(coordinates) - 1


def test_missing_heights_do_not_create_extrema():
    track = parse_gpx(b'<gpx><trk><trkseg><trkpt lon="0" lat="0"/><trkpt lon="0.001" lat="0"/></trkseg></trk></gpx>')
    result = analyze(track)
    assert result['highest_point'] is result['lowest_point'] is None
    for point in result['profile']:
        verify_location(track, point)
