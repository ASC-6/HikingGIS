import hashlib

import numpy as np
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.transform import from_origin

from app.landscape import api


def test_ridges(tmp_path, monkeypatch):
    path = tmp_path / "ridges.tif"

    def install(data, step):
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            count=1,
            width=len(data),
            height=len(data),
            crs="EPSG:4326",
            transform=from_origin(0, 1, step, step),
            dtype="float32",
            nodata=-9999,
        ) as f:
            f.write(data, 1)
        item = dict(
            dataset_id="d",
            source_name="test",
            license="fixture",
            vertical_datum="WGS84 ellipsoidal height, metres",
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        monkeypatch.setattr(api, "_verified_source", lambda _: (item, path))
        return item["sha256"]

    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    url = "/api/landscape/viewshed-plan"
    data = np.zeros((7, 7), dtype="float32")
    data[:, [2, 4]] = 10
    data[2, 3] = 50
    data[0, 0] = -9999
    payload = {
        "dataset_id": "d",
        "source_sha256": install(data, 0.0001),
        "radius_m": 500,
        "points": [dict(longitude=x * 0.0001, latitude=0.99965) for x in (1.5, 5.5)],
    }
    r = client.post(url, json=payload)
    assert r.status_code == 200
    plan = r.json()
    assert plan["budget"] == 98

    def one(p):
        v = client.post(
            "/api/landscape/viewshed?comparison=true",
            json=dict(**p, dataset_id="d", radius_m=500),
        )
        assert v.status_code == 200
        assert (
            v.json()
            == client.post(
                "/api/landscape/viewshed", json=dict(**p, dataset_id="d", radius_m=500)
            ).json()
        )
        return np.array(v.json()["cells"])

    left, right = map(one, payload["points"])
    assert (left[2, 3], right[2, 3]) == (1, 1)
    assert (left[3, 0], right[3, 0]) == (1, 0)
    assert (left[3, 3], right[3, 3]) == (0, 0)
    assert left[0, 0] == right[0, 0] == -2
    common = (left >= 0) & (right >= 0)
    area = np.array(plan["areas"])
    hz = left + right
    sums = [float(area[common & (hz == n)].sum()) for n in range(3)]
    print(
        "ridge",
        sums,
        "common",
        area[common].sum(),
        "extra",
        area[common & (left == 0) & (right == 1)].sum(),
    )
    assert np.isclose(sum(sums), area[common].sum())
    for change in [
        dict(points=payload["points"][:1] * 2),
        dict(source_sha256="bad"),
        dict(points=[payload["points"][0], dict(longitude=0.00005, latitude=0.99995)]),
    ]:
        assert client.post(url, json=payload | change).status_code == 409
    assert (
        client.post(url, json=payload | dict(points=payload["points"] * 3)).status_code
        == 422
    )
    payload.update(
        source_sha256=install(np.zeros((200, 200), dtype="float32"), 0.00001)
    )
    r = client.post(url, json=payload)
    assert r.status_code == 409 and "60000" in r.text
