"""Synthetic acceptance cases for the stateless PC comparison endpoint."""
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from app.analysis import GEOD
from app.main import app, track_sources, tracks

client = TestClient(app)
POINTS_A = [
    [(114.160, 27.410, 100), (114.161, 27.410, 110), (114.162, 27.410, 105)],
    [(114.163, 27.410, 105), (114.164, 27.410, 125)],
]
POINTS_B = [POINTS_A[0], [*POINTS_A[1], (114.165, 27.410, 135)]]


def gpx(segments):
    parts = []
    for segment in segments:
        points = []
        for lon, lat, elevation in segment:
            attrs = f'lon="{lon}"' if lat is None else f'lon="{lon}" lat="{lat}"'
            ele = f"<ele>{elevation}</ele>" if elevation is not None else ""
            points.append(f"<trkpt {attrs}>{ele}</trkpt>")
        parts.append(f"<trkseg>{''.join(points)}</trkseg>")
    return f"<gpx><trk>{''.join(parts)}</trk></gpx>".encode()


def submit(method, data, name="synthetic.gpx"):
    return client.post(f"/api/tracks/{method}", files={"file": (name, data)})


def test_comparison_matches_single_route_and_does_not_overwrite_duplicate_id():
    for points in (POINTS_A, POINTS_B):
        raw = gpx(points)
        track_id = submit("import", raw, "single-active.gpx").json()["track_id"]
        stored = tracks[track_id]
        names_before = dict(tracks)
        sources_before = dict(track_sources)
        single = client.get(f"/api/tracks/{track_id}/analysis").json()
        response = submit("compare", raw, "same-bytes-different-name.gpx+xml")
        assert (response.status_code, response.headers["cache-control"]) == (200, "no-store")
        compared = response.json()
        assert compared == submit("compare", raw, "different-slot.gpx").json()
        assert tracks == names_before and track_sources == sources_before
        assert tracks[track_id] is stored
        assert client.get(f"/api/tracks/{track_id}").json()["metadata"]["name"] == "single-active"
        assert compared["segment_count"] == 2
        assert compared["point_count"] == sum(map(len, points))
        assert compared["parameters"]["spacing_m"] == 20
        for key in compared.keys() - {"segment_count", "point_count"}:
            assert compared[key] == single[key]
        edges = [
            GEOD.inv(lon1, lat1, lon2, lat2)[2]
            for segment in points
            for (lon1, lat1, _), (lon2, lat2, _) in zip(segment, segment[1:])
        ]
        assert compared["distance_m"] == round(sum(edges), 2)

    unseen = gpx([[(3, 4, 15)]])
    unseen_id = sha256(unseen).hexdigest()[:16]
    assert submit("compare", unseen).status_code == 200
    assert client.get("/api/route-session", params={"track_id": unseen_id}).json() == {"active": False}
    assert client.get(f"/api/tracks/{unseen_id}/analysis").json()["code"] == "TRACK_NOT_FOUND"


def test_comparison_handles_missing_elevation_and_keeps_empty_segments():
    partial = submit("compare", gpx([[], [(0, 0, 100), (.001, 0, None), (.002, 0, 120)]])).json()
    assert partial["segment_count"] == 2 and partial["point_count"] == 3
    assert 0 < partial["elevation_coverage_pct"] < 100
    assert partial["highest_point"]["segment_index"] == 1
    assert partial["highest_point"]["elevation_m"] == 120
    assert partial["lowest_point"]["elevation_m"] == 100

    absent = submit("compare", gpx([[(0, 0, None), (.001, 0, "not-a-number"), (.002, 0, "NaN")]])).json()
    assert absent["distance_m"] > 0
    assert absent["elevation_coverage_pct"] == 0
    for key in ("ascent_m", "descent_m", "highest_point", "lowest_point", "max_elevation_m", "min_elevation_m"):
        assert absent[key] is None


def test_invalid_coordinates_cannot_bridge_a_gap():
    raw = gpx([[(0, 0, 12), (0, None, 77), (.001, 0, 15), (.002, 99, 60)]])
    result = submit("compare", raw).json()
    assert result["point_count"] == 2
    assert result["segment_count"] == 3
    assert result["distance_m"] == 0
    assert result["highest_point"]["elevation_m"] == 15
    assert any("2 个无效坐标点" in warning for warning in result["warnings"])


@pytest.mark.parametrize("raw", [
    b"", b"<gpx>", b"<gpx/>", b"<gpx><trk><trkseg/></trk></gpx>",
    b'<gpx><trk><trkseg><trkpt lat="99" lon="0"/></trkseg></trk></gpx>',
    b'<!DOCTYPE gpx [<!ENTITY x "x">]><gpx>&x;</gpx>',
    gpx([[(0, 0, "-1e308"), (.001, 0, "1e308")]]),
])
def test_invalid_documents_get_json_errors(raw):
    response = submit("compare", raw)
    assert response.status_code == 422
    assert response.json()["message"]


def test_comparison_reuses_upload_limits():
    invalid = submit("compare", b"<gpx/>", "wrong.xml")
    oversized = submit("compare", b" " * (10 * 1024 * 1024 + 1))
    assert (invalid.status_code, invalid.json()["code"]) == (400, "INVALID_FILE")
    assert (oversized.status_code, oversized.json()["code"]) == (413, "FILE_TOO_LARGE")
