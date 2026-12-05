"""Start a local-only browser fixture; never reads or writes production catalog data."""
import hashlib
import shutil
import sys
from pathlib import Path

import rasterio
import uvicorn
from shapely.geometry import box

from app.catalog import api
from app.catalog.footprints import register_dem
from app.catalog.repository import add_source
from app.catalog.routes import save_private_route
from app.catalog.store import connect_catalog, create_catalog
from app.main import app

project = Path(__file__).resolve().parents[1]
root = Path(sys.argv[1]).resolve()
root.mkdir(parents=True, exist_ok=False)
dem = root / 'data/dem/synthetic.tif'
dem.parent.mkdir(parents=True)
shutil.copyfile(project / 'backups/route-ui-fixture-v1/data/dem/synthetic.tif', dem)
raw = (project / 'backups/route-ui-fixture-v1/isolated-fixture.gpx').read_bytes()
catalog = root / 'catalog.gpkg'
create_catalog(catalog)
conn = connect_catalog(catalog)
add_source(conn, source_id='synthetic', name='隔离合成 DEM（非真实地形）', license='仅测试',
           version='test-v1', acquired_on='2026-11-19', attribution='合成测试数据')
with rasterio.open(dem) as raster:
    bounds = raster.bounds
    register_dem(conn, dataset_id='synthetic', source_id='synthetic', sha256=hashlib.sha256(dem.read_bytes()).hexdigest(),
                 relative_path='data/dem/synthetic.tif', horizontal_crs=str(raster.crs),
                 vertical_datum='WGS84 ellipsoidal height, metres', resolution_m=222, nodata=raster.nodata,
                 footprint=box(bounds.left, bounds.bottom, bounds.right, bounds.top))
save_private_route(conn, root, raw, display_name='隔离合成测试路线', confirmed=True)
conn.close()
api.CATALOG_PATH, api.PROJECT_ROOT = catalog, root
uvicorn.run(app, host='127.0.0.1', port=18027, log_level='warning')
