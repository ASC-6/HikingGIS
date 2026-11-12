import json

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app.dem import describe_dem, sample_dem
from app.main import app


def test_dem_missing_configuration(monkeypatch):
    monkeypatch.delenv("HIKINGGIS_DEM_PATH", raising=False)
    status = describe_dem()
    assert status["available"] is False
    assert "未配置" in status["message"]
    assert TestClient(app).get("/api/dem/status").json()["available"] is False


def test_dem_nodata_outside_and_crs_transform():
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=2, height=2, count=1, dtype="float32", crs="EPSG:3857", transform=from_origin(-1000, 1000, 1000, 1000), nodata=-9999) as raster:
            raster.write(np.array([[123, -9999], [200, 300]], dtype="float32"), 1)
            assert sample_dem(raster, -0.004, 0.004) == 123
            assert sample_dem(raster, 0.004, 0.004) is None
            assert sample_dem(raster, 30, 30) is None


def test_dem_metadata_and_api(tmp_path, monkeypatch):
    path = tmp_path / "dem.tif"
    with rasterio.open(path, "w", driver="GTiff", width=2, height=2, count=1, dtype="float32", crs="EPSG:4326", transform=from_origin(-0.01, 0.01, 0.01, 0.01), nodata=-9999) as raster:
        raster.write(np.full((2, 2), 150, dtype="float32"), 1)
    path.with_suffix(".metadata.json").write_text(json.dumps({"source": "合成测试", "license": "仅测试", "acquired_on": "2026-10-30", "vertical_datum": "合成基准"}), encoding="utf-8")
    monkeypatch.setenv("HIKINGGIS_DEM_PATH", str(path))
    client = TestClient(app)
    assert client.get("/api/dem/status").json()["available"] is True
    gpx = b'<gpx><trk><trkseg><trkpt lat="0" lon="0"><ele>1</ele></trkpt><trkpt lat="0" lon="0.001"><ele>2</ele></trkpt></trkseg></trk></gpx>'
    imported = client.post("/api/tracks/import", files={"file": ("test.gpx", gpx)}).json()
    result = client.get(f"/api/tracks/{imported['track_id']}/analysis?elevation_source=dem")
    assert result.status_code == 200
    assert result.json()["elevation_source"] == "本地 DEM"
    assert result.json()["min_elevation_m"] == 150
