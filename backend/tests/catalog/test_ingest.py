import hashlib

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from app.catalog.footprints import find_dems
from app.catalog.ingest import register_existing_dem
from app.catalog.repository import add_source
from app.catalog.store import connect_catalog, create_catalog


def test_register_mask_footprint_without_modifying_raster(tmp_path):
    raster = tmp_path / 'source.tif'
    with rasterio.open(raster, 'w', driver='GTiff', height=3, width=3, count=1,
                       dtype='float32', crs='EPSG:4326', transform=from_origin(0, 3, 1, 1), nodata=-9999) as dst:
        dst.write(np.array([[1, 1, 1], [1, -9999, 1], [1, 1, 1]], dtype='float32'), 1)
    before = hashlib.sha256(raster.read_bytes()).hexdigest()
    path = tmp_path / 'catalog.gpkg'
    create_catalog(path)
    conn = connect_catalog(path)
    add_source(conn, source_id='s', name='synthetic', license='fixture')
    result = register_existing_dem(conn, root=tmp_path, relative_path='source.tif', dataset_id='d',
                                   source_id='s', vertical_datum='test', resolution_m=30)
    assert result['sha256'] == before == hashlib.sha256(raster.read_bytes()).hexdigest()
    assert result['valid_ratio'] == pytest.approx(8 / 9)
    assert conn.execute("SELECT valid_ratio FROM dem_datasets WHERE dataset_id='d'").fetchone()[0] == pytest.approx(8 / 9)
    assert find_dems(conn, (.1, .1, .9, .9)) == ['d']
    assert find_dems(conn, (1.1, 1.1, 1.9, 1.9)) == []
    conn.close()


def test_register_refuses_invalid_or_outside_path(tmp_path):
    with pytest.raises(ValueError):
        register_existing_dem(None, root=tmp_path, relative_path='../outside.tif', dataset_id='d',
                              source_id='s', vertical_datum='test', resolution_m=30)
