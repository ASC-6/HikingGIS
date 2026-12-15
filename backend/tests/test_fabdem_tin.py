import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin, rowcol

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'generate_fabdem_tin.py'
spec = importlib.util.spec_from_file_location('generate_fabdem_tin', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class TinTests(unittest.TestCase):
    def test_existing_outputs_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'tin.json'
            metadata = output.with_suffix('.metadata.json')
            for existing in (output, metadata):
                existing.write_text('preserve', encoding='utf-8')
                result = subprocess.run(
                    [sys.executable, str(SCRIPT), 'unused.tif', str(output)],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('already exists', result.stderr)
                self.assertEqual(existing.read_text(encoding='utf-8'), 'preserve')
                existing.unlink()

    def test_nodata_hole_and_sampling(self):
        data = np.arange(49, dtype=float).reshape(7, 7)
        valid = np.ones((7, 7), dtype=bool)
        valid[3, 3] = False
        vertices, triangles, stats = module.create_tin(data, valid, from_origin(114, 28, 0.001, 0.001), 'EPSG:4326', 2)
        self.assertEqual(stats['projection'], 'EPSG:32650')
        self.assertGreater(stats['triangles_rejected'], 0)
        self.assertGreater(len(triangles), 0)
        for triangle in triangles:
            positions = [rowcol(from_origin(114, 28, 0.001, 0.001), vertices[i][0], vertices[i][1]) for i in triangle]
            rows, cols = zip(*positions)
            self.assertFalse(min(rows) <= 3 <= max(rows) and min(cols) <= 3 <= max(cols))
            self.assertLessEqual(max(rows) - min(rows), 2)
            self.assertLessEqual(max(cols) - min(cols), 2)

    def test_insufficient_valid_points(self):
        with self.assertRaises(ValueError):
            module.create_tin(np.zeros((2, 2)), np.zeros((2, 2), dtype=bool), from_origin(114, 28, 0.001, 0.001), 'EPSG:4326', 1)

    def test_real_output_heights_and_hash(self):
        root = Path(__file__).resolve().parents[2]
        dem = root / 'data/dem/processed/wugongshan/fabdem_wgs84_ellipsoidal.tif'
        tin = root / 'data/dem/processed/wugongshan/fabdem_tin.json'
        meta = tin.with_suffix('.metadata.json')
        if not (dem.exists() and tin.exists() and meta.exists()):
            self.skipTest('Local derived data is not present')
        document = json.loads(tin.read_text(encoding='utf-8'))
        metadata = json.loads(meta.read_text(encoding='utf-8'))
        self.assertEqual(module.sha256(tin), metadata['output_sha256'])
        self.assertEqual(module.sha256(dem), metadata['input_sha256'])
        self.assertEqual(len(document['triangles']), metadata['triangle_count'])
        self.assertEqual(len(document['vertices_lon_lat_ellipsoidal_m']), metadata['vertex_count'])
        with rasterio.open(dem) as src:
            data = src.read(1)
            for lon, lat, height in document['vertices_lon_lat_ellipsoidal_m']:
                row, col = src.index(lon, lat)
                self.assertEqual(height, float(data[row, col]))


if __name__ == '__main__':
    unittest.main()
