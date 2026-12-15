from math import isclose

import pytest
from fastapi.testclient import TestClient
from pyproj import Geod

from app.analysis import analyze
from app.main import app
from app.main import slope_summary
from app.gpx import parse_gpx


def point(lon, lat, elevation):
    return {"lon": lon, "lat": lat, "elevation_m": elevation}


def test_cross_segment_gap_not_counted():
    track = {"segments": [[point(0, 0, 100), point(0.001, 0, 110)], [point(5, 5, 200), point(5.001, 5, 210)]], "warnings": []}
    result = analyze(track, 20)
    assert 200 < result["distance_m"] < 230
    assert {p["segment_index"] for p in result["profile"]} == {0, 1}
    assert next(p for p in result["profile"] if p["segment_index"] == 1)["slope_pct"] is None


def test_public_synthetic_gpx_measures_distance_and_climb_within_each_segment():
    geod = Geod(ellps='WGS84')
    series = [
        (0, [100, 100, 100, 120, 140, 160, 160, 160]),
        (8, [500, 500, 500, 475, 450, 430, 430, 430]),
    ]
    segments = []
    for start, heights in series:
        points = []
        for index, height in enumerate(heights):
            lon, lat, _ = geod.fwd(start, 0, 90, index * 20)
            points.append(f'<trkpt lon="{lon}" lat="{lat}"><ele>{height}</ele></trkpt>')
        segments.append('<trkseg>' + ''.join(points) + '</trkseg>')
    gpx = ('<gpx><trk>' + ''.join(segments) + '</trk></gpx>').encode()
    track = parse_gpx(gpx)
    result = analyze(track, 20)
    assert [len(segment) for segment in track['segments']] == [8, 8]
    # Seven 20 m edges in each segment. The end plateaus preserve the net
    # 60 m rise and 70 m fall through the five-sample median filter.
    assert result['distance_m'] == pytest.approx(280, abs=.02)
    assert result['ascent_m'] == pytest.approx(60, abs=.02)
    assert result['descent_m'] == pytest.approx(70, abs=.02)
    second_start = next(sample for sample in result['profile'] if sample['segment_index'] == 1)
    assert second_start['distance_m'] == pytest.approx(140, abs=.02)
    assert second_start['slope_pct'] is None


def test_missing_elevation_and_zero_distance():
    track = {"segments": [[point(0, 0, None), point(0, 0, None), point(0.001, 0, None)]], "warnings": []}
    result = analyze(track)
    assert result["ascent_m"] is None
    assert all(p["slope_pct"] is None for p in result["profile"])
    assert any("没有可用 GPX GPS 高程" in w for w in result["warnings"])


def test_geodesic_distance():
    result = analyze({"segments": [[point(0, 0, 100), point(0.001, 0, 100)]], "warnings": []})
    assert isclose(result["distance_m"], 111.319, abs_tol=0.05)


def test_analysis_api_validation():
    client = TestClient(app)
    response = client.get("/api/tracks/unknown/analysis")
    assert response.status_code == 404
    data = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"><ele>1</ele></trkpt><trkpt lat="0" lon="0.001"><ele>5</ele></trkpt></trkseg></trk></gpx>'
    imported = client.post("/api/tracks/import", files={"file": ("small.gpx", data)}).json()
    track_id = imported["track_id"]
    assert client.get(f"/api/tracks/{track_id}/analysis?spacing_m=0").status_code == 422
    result = client.get(f"/api/tracks/{track_id}/analysis?spacing_m=20")
    assert result.status_code == 200
    assert result.json()["elevation_source"] == "GPX GPS"


def test_route_metadata_waypoints_and_segment_slope_summary():
    data = b'<gpx><wpt lat="27.45" lon="114.15"><name>Real marker</name></wpt><trk><name>Route A</name><trkseg><trkpt lat="27.45" lon="114.15"><ele>10</ele><time>2026-10-06T00:00:00Z</time></trkpt><trkpt lat="27.45" lon="114.151"><ele>20</ele></trkpt></trkseg><trkseg><trkpt lat="27.46" lon="114.16"><ele>100</ele></trkpt><trkpt lat="27.46" lon="114.161"><ele>110</ele></trkpt></trkseg></trk></gpx>'
    parsed = parse_gpx(data)
    result = analyze(parsed)
    summary = slope_summary(result["profile"])
    assert parsed["name"] == "Route A"
    assert parsed["start_time"] == "2026-10-06T00:00:00+00:00"
    assert len(parsed["waypoints"]) == 1
    assert len(parsed["segments"]) == 2
    assert summary["slope_covered_m"] <= result["distance_m"]
    assert summary["max_abs_slope_pct"] is not None


def test_slope_thresholds_distance_weighting_and_missing_intervals():
    def sample(distance, slope, segment=0, elevation=100):
        return {"distance_m": distance, "slope_pct": slope, "segment_index": segment, "elevation_m": elevation}
    profile = [sample(0, None), sample(20, 5), sample(25, -5), sample(125, 0),
               sample(125, None, 1), sample(145, None, 1, None), sample(165, None, 1)]
    result = slope_summary(profile)
    assert result['uphill_m'] == 20
    assert result['downhill_m'] == 5
    assert result['level_m'] == 100
    assert result['slope_covered_m'] == 125
    assert result['mean_abs_slope_pct'] == 1
    assert sum(result[k] for k in ('uphill_pct', 'level_pct', 'downhill_pct')) == 100
    assert result['max_uphill_point']['distance_m'] == 20
    assert result['max_downhill_point']['distance_m'] == 25


def test_rounded_percentages_and_empty_coverage():
    profile = [{"distance_m": i * 20, "slope_pct": slope, "segment_index": 0, "elevation_m": 100}
               for i, slope in enumerate([None, 5, 0, -5])]
    result = slope_summary(profile)
    assert [result[k] for k in ('uphill_pct', 'level_pct', 'downhill_pct')] == [33.4, 33.3, 33.3]
    empty = analyze({"segments": [[point(0, 0, None), point(.001, 0, None)]], "warnings": []})
    assert empty['slope_coverage_pct'] == empty['elevation_coverage_pct'] == 0
    assert empty['highest_point'] is None
    assert empty['elevation_range_m'] is None
    single = analyze({"segments": [[point(0, 0, 100)]], "warnings": []})
    assert single['ascent_m'] is None
    assert any('正长度' in w for w in single['warnings'])


@pytest.mark.real_data
def test_real_gpx_unchanged_climb_regression():
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'data/raw/wugongshan-original.gpx'
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        pytest.skip('未提供私有武功山 GPX，仅此真实数据回归跳过')
    result = analyze(parse_gpx(data))
    assert result['distance_m'] == 20497.27
    assert result['ascent_m'] == 1664.75
    assert result['descent_m'] == 1668.25
    assert len(result['profile']) == 1033
    assert result['highest_point']['elevation_m'] == 1930
    assert result['lowest_point']['elevation_m'] == 588


def test_valid_first_endpoint_next_to_missing_elevation():
    result = analyze({"segments": [[point(0, 0, 100), point(.001, 0, None)]], "warnings": []})
    assert result['profile'][0]['elevation_m'] == 100
    assert all(p['elevation_m'] is None for p in result['profile'][1:])
    assert all(p['slope_pct'] is None for p in result['profile'])
    assert result['ascent_m'] is None


def test_valid_last_endpoint_next_to_missing_elevation():
    result = analyze({"segments": [[point(0, 0, None), point(.001, 0, 100)]], "warnings": []})
    assert result['profile'][-1]['elevation_m'] == 100
    assert all(p['elevation_m'] is None for p in result['profile'][:-1])
    assert result['slope_summary']['slope_covered_m'] == 0


def test_internal_missing_elevation_is_not_interpolated_across():
    result = analyze({"segments": [[point(0, 0, 100), point(.001, 0, None), point(.002, 0, 200)]], "warnings": []})
    assert result['profile'][0]['elevation_m'] == 100
    assert result['profile'][-1]['elevation_m'] == 200
    assert all(p['elevation_m'] is None for p in result['profile'][1:-1])
    assert all(p['slope_pct'] is None for p in result['profile'])
    assert result['ascent_m'] is result['descent_m'] is None


def test_all_missing_endpoints_remain_unavailable():
    result = analyze({"segments": [[point(0, 0, None), point(.001, 0, None)]], "warnings": []})
    assert all(p['elevation_m'] is None for p in result['profile'])
    assert result['highest_point'] is result['lowest_point'] is None
    assert result['elevation_coverage_pct'] == 0
