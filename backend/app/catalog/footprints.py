"""Transactional DEM metadata and GeoPackage footprint registration."""
import sqlite3
import struct
import math
import re
from pathlib import PurePosixPath

from shapely import from_wkb, to_wkb
from shapely.geometry import MultiPolygon, Polygon, box


def _geometry(blob):
    if not blob or blob[:2] != b'GP' or len(blob) < 40:
        raise ValueError('无效 GeoPackage geometry')
    return from_wkb(blob[40:])


def _functions(conn):
    conn.create_function('ST_IsEmpty', 1, lambda blob: int(_geometry(blob).is_empty))
    for name, index in [('ST_MinX', 0), ('ST_MinY', 1), ('ST_MaxX', 2), ('ST_MaxY', 3)]:
        conn.create_function(name, 1, lambda blob, i=index: _geometry(blob).bounds[i])


def register_dem(conn: sqlite3.Connection, *, dataset_id: str, source_id: str,
                 sha256: str, relative_path: str, horizontal_crs: str,
                 vertical_datum: str, resolution_m: float, nodata: float | None,
                 footprint: Polygon | MultiPolygon, valid_ratio: float | None = None) -> None:
    """Register a valid EPSG:4326 footprint and its metadata atomically."""
    if isinstance(footprint, Polygon):
        footprint = MultiPolygon([footprint])
    if not isinstance(footprint, MultiPolygon) or footprint.is_empty or not footprint.is_valid:
        raise ValueError('DEM footprint 无效')
    west, south, east, north = footprint.bounds
    if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError('DEM footprint 经纬度无效')
    relative = PurePosixPath(relative_path)
    if (not dataset_id or not source_id or not vertical_datum or not horizontal_crs
            or not math.isfinite(resolution_m) or resolution_m <= 0
            or (valid_ratio is not None and (not math.isfinite(valid_ratio) or not 0 <= valid_ratio <= 1))
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or '\\' in relative_path or ':' in relative_path or relative.is_absolute()
            or not relative_path or any(part in ('.', '..') for part in relative.parts)):
        raise ValueError('DEM 元数据无效')
    # Standard little endian header, XY envelope, EPSG:4326, followed by WKB.
    geom = b'GP\x00\x03' + struct.pack('<i4d', 4326, west, east, south, north) + to_wkb(footprint, byte_order=1)
    _functions(conn)
    with conn:
        source = conn.execute('SELECT license FROM data_sources WHERE source_id=?', (source_id,)).fetchone()
        if not source or not source[0] or not source[0].strip():
            raise ValueError('数据源缺少许可信息')
        conn.execute('INSERT INTO dem_datasets (dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum,resolution_m,nodata,valid_ratio) VALUES (?,?,?,?,?,?,?,?,?)',
                     (dataset_id, source_id, sha256, relative_path, horizontal_crs,
                      vertical_datum, resolution_m, nodata, valid_ratio))
        conn.execute('INSERT INTO dem_footprints(dataset_id, geom) VALUES (?,?)', (dataset_id, geom))


def find_dems(conn: sqlite3.Connection, bounds: tuple[float, float, float, float]) -> list[str]:
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError('查询范围无效；跨日期变更线须先拆分')
    rows = conn.execute('''SELECT f.dataset_id,f.geom FROM dem_footprints f
        JOIN rtree_dem_footprints_geom r ON r.id=f.fid
        WHERE r.maxx>=? AND r.minx<=? AND r.maxy>=? AND r.miny<=?''',
        (west, east, south, north)).fetchall()
    area = box(west, south, east, north)
    return sorted(dataset for dataset, geom in rows if _geometry(geom).intersects(area))


def list_datasets(conn: sqlite3.Connection) -> list[dict]:
    """List metadata without reading, changing or exposing source data."""
    rows = conn.execute('''SELECT d.dataset_id,d.display_name,d.source_id,s.name,s.license,
        d.horizontal_crs,d.vertical_datum,d.resolution_m,d.sha256,d.relative_path,
        d.nodata,d.valid_ratio,d.unit,s.acquired_on,s.attribution,s.restrictions,s.version
        FROM dem_datasets d JOIN data_sources s ON s.source_id=d.source_id ORDER BY d.dataset_id''')
    keys = ('dataset_id', 'display_name', 'source_id', 'source_name', 'license',
            'horizontal_crs', 'vertical_datum', 'resolution_m', 'sha256', 'relative_path',
            'nodata', 'valid_ratio', 'unit', 'acquired_on', 'attribution', 'restrictions', 'source_version')
    return [dict(zip(keys, row)) for row in rows]


def get_dataset(conn: sqlite3.Connection, dataset_id: str) -> dict | None:
    return next((item for item in list_datasets(conn) if item['dataset_id'] == dataset_id), None)


def update_dataset_label(conn: sqlite3.Connection, dataset_id: str, label: str) -> None:
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        raise ValueError('数据集名称无效')
    with conn:
        changed = conn.execute('UPDATE dem_datasets SET display_name=? WHERE dataset_id=?',
                               (label.strip(), dataset_id)).rowcount
        if not changed:
            raise ValueError('数据集不存在')
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('rename','dem',?)", (dataset_id,))


def dataset_dependencies(conn: sqlite3.Connection, dataset_id: str) -> dict:
    if conn.execute('SELECT 1 FROM dem_datasets WHERE dataset_id=?', (dataset_id,)).fetchone() is None:
        raise ValueError('数据集不存在')
    return {'terrain_products': conn.execute('SELECT count(*) FROM terrain_products WHERE dataset_id=?', (dataset_id,)).fetchone()[0],
            'tin_models': conn.execute('SELECT count(*) FROM tin_models WHERE dataset_id=?', (dataset_id,)).fetchone()[0]}


def delete_dataset(conn: sqlite3.Connection, dataset_id: str, *, confirmed: bool = False) -> None:
    """Remove an unreferenced registration only; never delete its source file."""
    if confirmed is not True:
        raise ValueError('删除登记前须明确确认')
    _functions(conn)
    with conn:
        if any(dataset_dependencies(conn, dataset_id).values()):
            raise ValueError('数据集仍被产品引用，无法删除登记')
        conn.execute('DELETE FROM dem_footprints WHERE dataset_id=?', (dataset_id,))
        conn.execute('DELETE FROM dem_datasets WHERE dataset_id=?', (dataset_id,))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('remove_registration','dem',?)", (dataset_id,))
