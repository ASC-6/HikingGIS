import base64
import numpy as np
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app import landcover_area
from app.landscape import api


def test_surface_cover(tmp_path, monkeypatch):
    dem = tmp_path / "dem.tif"
    tile = tmp_path / "cover.tif"
    for path, dim in [(dem, 3), (tile, 5)]:
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            count=1,
            width=dim,
            height=dim,
            crs="EPSG:4326",
            transform=from_origin(0, 1, 0.125, 0.125),
            dtype="uint8",
            nodata=0,
        ) as f:
            data = np.full((dim, dim), 10, dtype=np.uint8)
            data[0, :2] = [0, 255]
            f.write(data, 1)
    import hashlib

    digest = hashlib.sha256(dem.read_bytes()).hexdigest()
    monkeypatch.setattr(api, "_verified_source", lambda _: ({"sha256": digest}, dem))
    monkeypatch.setattr(
        landcover_area, "worldcover_metadata", lambda: {"sha256": "fixture"}
    )
    monkeypatch.setattr(landcover_area, "WORLD_COVER", tile)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    url = "/api/landscape/surface-cover/fixture"
    r = client.get(url)
    assert r.status_code == 200
    payload = r.json()
    assert payload["source_sha256"] == digest and payload["preview"]["width"] == 3
    with (
        MemoryFile(base64.b64decode(payload["png_base64"])) as memory,
        memory.open() as img,
    ):
        assert img.read(4)[0].tolist() == [0, 0, 255]
    monkeypatch.setattr(landcover_area, "_MAX_PIXELS", 8)
    assert client.get(url).status_code == 409
