import numpy as np
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app.landcover import analyze_landcover, sample_class
from app.main import app


def test_landcover_no_data(monkeypatch):
    monkeypatch.setenv("HIKINGGIS_LANDCOVER_PATH", "Z:/missing/cover.tif")
    client = TestClient(app)
    assert client.get("/api/landcover/status").json()["available"] is False
    gpx = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"/><trkpt lat="0" lon="0.001"/></trkseg></trk></gpx>'
    track_id = client.post("/api/tracks/import", files={"file": ("test.gpx", gpx)}).json()["track_id"]
    response = client.post("/api/landcover/analyze", json={"track_id": track_id})
    assert response.status_code == 409
    assert response.json()["code"] == "LANDCOVER_UNAVAILABLE"


def test_landcover_sampling_keeps_segments_and_nodata():
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=3, height=1, count=1, dtype="uint8", crs="EPSG:4326", transform=from_origin(0, 0.001, 0.001, 0.001), nodata=0) as raster:
            raster.write(np.array([[10, 30, 0]], dtype="uint8"), 1)
            track = {"segments": [[{"lon": 0.0002, "lat": 0.0005, "elevation_m": 1}, {"lon": 0.0018, "lat": 0.0005, "elevation_m": 2}], [{"lon": 0.0025, "lat": 0.0005, "elevation_m": 2}]], "warnings": []}
            result = analyze_landcover(track, raster)
            assert {item["class_code"] for item in result["class_stats"]} == {10, 30}
            assert 0 < result["coverage_pct"] <= 100
            assert sample_class(raster, 0.0025, 0.0005) is None
            assert sample_class(raster, 5, 5) is None


def test_viewpoints_persist_locally(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKINGGIS_VIEWPOINTS_PATH", str(tmp_path / "points.geojson"))
    client = TestClient(app)
    assert client.get("/api/viewpoints").json()["features"] == []
    feature = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [114.16, 27.46]}, "properties": {"name": "测试观景点", "category": "山脊", "note": "合成测试，不是真实地点"}}
    assert client.post("/api/viewpoints", json=feature).status_code == 201
    saved = client.get("/api/viewpoints").json()
    assert len(saved["features"]) == 1
    assert saved["features"][0]["properties"]["name"] == "测试观景点"
    feature["geometry"]["coordinates"] = [200, 0]
    assert client.post("/api/viewpoints", json=feature).status_code == 422
