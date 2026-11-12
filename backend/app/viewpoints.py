"""Private, local GeoJSON storage for manually marked viewpoints."""

import json
import os
from math import isfinite
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field


class PointGeometry(BaseModel):
    type: str = "Point"
    coordinates: tuple[float, float]


class ViewpointProperties(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(default="观景点", max_length=50)
    note: str = Field(default="", max_length=1000)
    photo_path: str | None = None


class ViewpointIn(BaseModel):
    type: str = "Feature"
    geometry: PointGeometry
    properties: ViewpointProperties


def storage_path():
    value = os.getenv("HIKINGGIS_VIEWPOINTS_PATH")
    return Path(value).expanduser().resolve() if value else Path(__file__).resolve().parents[1] / "storage/viewpoints.geojson"


def read_viewpoints():
    path = storage_path()
    if not path.exists():
        return {"type": "FeatureCollection", "features": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("观景点文件无法读取或 JSON 格式无效") from exc
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
        raise ValueError("观景点文件不是 GeoJSON FeatureCollection")
    return data


def add_viewpoint(item: ViewpointIn):
    if item.type != "Feature" or item.geometry.type != "Point":
        raise ValueError("观景点必须是 GeoJSON Point Feature")
    lon, lat = item.geometry.coordinates
    if not (isfinite(lon) and isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("观景点坐标超出 WGS84 范围")
    collection = read_viewpoints()
    feature = item.model_dump()
    feature["id"] = str(uuid4())
    collection["features"].append(feature)
    path = storage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(collection, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return feature
