from fastapi.testclient import TestClient
from app.main import app
from app.route_clock import timing


def samples(*times):
    return [
        {"lon": i * 0.0001, "lat": 0, "time": t and "2026-01-02T" + t + "+00:00"}
        for i, t in enumerate(times)
    ]


def test_partial():
    for t in (
        ("00:00:00", None, "00:00:20"),
        (None, "00:00:10", "00:00:20"),
        ("00:00:00", "00:00:00", "00:00:20"),
        ("00:00:00", "00:00:30", "00:00:20"),
    ):
        r = timing([samples(*t)])
        assert not r["reliable"]
        assert r["total"] == (20 if t[0] is not None else None)
    r = timing([samples("00:00:00", "00:00:01", "00:04:00")])
    assert r["moving"] is None and r["stopped"] is None and r["coverage"] == 0
    bad = samples("00:00:00", "00:00:05")
    bad[0]["time"] = "1970-01-01T00:00:00+00:00"
    assert timing([bad])["total"] is None


def test_endpoint_span_and_segment_boundaries_are_independent_of_internal_clock():
    a = samples("00:00:00", "00:00:00", "00:00:20")
    b = samples("00:00:35", "00:00:45", "00:00:55")
    row = timing([a, b])
    assert row["version"] == "clock-v2"
    assert (row["total"], row["gap"], row["moving"], row["reliable"]) == (55, 15, 40, False)
    a[-1]["time"] = None
    row = timing([a, b])
    assert row["total"] == 55 and row["gap"] is None and not row["reliable"]
    assert timing([samples("00:01:00", "00:00:59")])["total"] is None


def test_compare_contract():
    pts = samples("00:00:00", "00:00:10", "00:00:40")
    pts[2]["lon"] = pts[1]["lon"]
    segments = [pts, samples("00:01:00", "00:01:10")]
    assert timing(segments)["stopped"] == 30
    body = "<gpx><trk>"
    for run in segments:
        body += (
            "<trkseg>"
            + "".join(
                f'<trkpt lon="{p["lon"]}" lat="0"><ele>1</ele><time>{p["time"]}</time></trkpt>'
                for p in run
            )
            + "</trkseg>"
        )
    r = TestClient(app).post(
        "/api/tracks/compare", files={"file": ("a.gpx", body + "</trk></gpx>")}
    )
    assert r.status_code == 200
    t = r.json()["timing"]
    assert t["total"] == 70 and t["moving"] == 20 and t["gap"] == 20 and t["reliable"]
    assert t["coverage"] == 100 and r.json()["distance_m"] == 22.26
    assert all(
        p["slope_pct"] in (0, None) and "time" not in p for p in r.json()["profile"]
    )


def test_density_gaps_and_unzoned():
    from app.analysis import analyze
    from app.gpx import parse_gpx

    def route(step, missing=False):
        body = "<gpx><trk><trkseg>"
        for i in range(0, 201, step):
            ele = "" if missing and i == 25 else f"<ele>{0.15 * i}</ele>"
            body += f'<trkpt lat="0" lon="{i / 111319.49079327357}">{ele}<time>2026-01-02T00:00:00</time></trkpt>'
        return analyze(parse_gpx((body + "</trkseg></trk></gpx>").encode()))

    a, b = route(5), route(20)
    assert a["timing"]["total"] is None
    assert a["ascent_m"] == 24
    for key in ["distance_m", "ascent_m", "descent_m", "slope_summary"]:
        if key != "slope_summary":
            assert a[key] == b[key]
    assert [p["slope_pct"] for p in a["profile"]] == [
        p["slope_pct"] for p in b["profile"]
    ]
    assert any(p.get("gap") for p in route(5, True)["profile"])
