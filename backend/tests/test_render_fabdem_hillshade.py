"""Hillshade is a non-destructive visualization, never an elevation substitute."""
from pathlib import Path
import importlib.util
import struct
import zlib

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

script = Path(__file__).resolve().parents[1] / 'scripts/render_fabdem_hillshade.py'
spec = importlib.util.spec_from_file_location('render_fabdem_hillshade', script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def make_dem(path, data, nodata=-9999):
    with rasterio.open(path, 'w', driver='GTiff', width=data.shape[1], height=data.shape[0],
                       count=1, dtype='float32', crs='EPSG:4326',
                       transform=from_origin(114, 28, 0.001, 0.001), nodata=nodata) as dst:
        dst.write(data.astype('float32'), 1)


def test_hillshade_represents_slope_and_preserves_source(tmp_path):
    source, output = tmp_path / 'dem.tif', tmp_path / 'hillshade.png'
    data = np.array([[0, 5, 20], [0, 5, 20], [0, 5, 20]], dtype='float32')
    make_dem(source, data)
    before = source.read_bytes()
    result = module.render(source, output)
    assert source.read_bytes() == before
    assert result['purpose'] == 'display hillshade only; not elevation data'
    png = output.read_bytes()
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    idat_start = png.index(b'IDAT')
    length = struct.unpack('>I', png[idat_start - 4:idat_start])[0]
    pixels = zlib.decompress(png[idat_start + 4:idat_start + 4 + length])
    assert pixels[1:4] != pixels[7:10]  # pixels with different slope shade differently
    with pytest.raises(FileExistsError):
        module.render(source, output)


def test_hillshade_rejects_nodata(tmp_path):
    source = tmp_path / 'dem.tif'
    data = np.zeros((3, 3), dtype='float32')
    data[1, 1] = -9999
    make_dem(source, data)
    with pytest.raises(ValueError, match='NoData'):
        module.render(source, tmp_path / 'image.png')
