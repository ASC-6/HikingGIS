"""Small explicit catalog operations; none delete underlying files."""
import sqlite3

from .footprints import _functions


def add_source(conn: sqlite3.Connection, *, source_id: str, name: str, license: str,
               url: str | None = None, attribution: str | None = None,
               version: str | None = None, acquired_on: str | None = None,
               restrictions: str | None = None) -> None:
    if not all(isinstance(v, str) and v.strip() for v in (source_id, name, license)):
        raise ValueError('数据源标识、名称和许可不能为空')
    with conn:
        conn.execute('INSERT INTO data_sources (source_id,name,license,url,attribution,version,acquired_on,restrictions) VALUES (?,?,?,?,?,?,?,?)',
                     (source_id, name, license, url, attribution, version, acquired_on, restrictions))


def list_sources(conn: sqlite3.Connection) -> list[dict]:
    keys = ('source_id', 'name', 'license', 'url', 'attribution', 'version', 'acquired_on', 'restrictions')
    return [dict(zip(keys, row)) for row in conn.execute(
        'SELECT source_id,name,license,url,attribution,version,acquired_on,restrictions FROM data_sources ORDER BY source_id')]


def list_datasets(conn: sqlite3.Connection) -> list[dict]:
    keys = ('dataset_id', 'source_id', 'sha256', 'relative_path', 'horizontal_crs',
            'vertical_datum', 'resolution_m', 'nodata')
    return [dict(zip(keys, row)) for row in conn.execute(
        'SELECT dataset_id,source_id,sha256,relative_path,horizontal_crs,vertical_datum,resolution_m,nodata '
        'FROM dem_datasets ORDER BY dataset_id')]


def add_route(conn: sqlite3.Connection, *, route_id: str, name: str,
              source_sha256: str, privacy: str) -> None:
    import re
    if not route_id.strip() or not name.strip() or not privacy.strip() or not re.fullmatch(r'[0-9a-f]{64}', source_sha256):
        raise ValueError('路线元数据无效')
    with conn:
        conn.execute('INSERT INTO routes_3d (route_id,name,source_sha256,privacy) VALUES (?,?,?,?)', (route_id, name, source_sha256, privacy))


def link_route_product(conn: sqlite3.Connection, route_id: str, product_id: str) -> None:
    with conn:
        conn.execute('INSERT INTO route_terrain_links (route_id,product_id) VALUES (?,?)', (route_id, product_id))


def delete_dataset(conn: sqlite3.Connection, dataset_id: str) -> None:
    """Remove catalog entries only when unreferenced, without touching source files."""
    _functions(conn)
    with conn:
        exists = conn.execute('SELECT 1 FROM dem_datasets WHERE dataset_id=?', (dataset_id,)).fetchone()
        if not exists:
            raise KeyError('数据集不存在')
        if (conn.execute('SELECT 1 FROM terrain_products WHERE dataset_id=?', (dataset_id,)).fetchone()
                or conn.execute('SELECT 1 FROM tin_models WHERE dataset_id=?', (dataset_id,)).fetchone()):
            raise ValueError('数据集仍被地形产品或 TIN 引用')
        conn.execute('DELETE FROM dem_footprints WHERE dataset_id=?', (dataset_id,))
        conn.execute('DELETE FROM dem_datasets WHERE dataset_id=?', (dataset_id,))
