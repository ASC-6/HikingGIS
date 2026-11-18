"""Checks independent interpolation and failure handling for FABDEM preparation."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prepare_fabdem.py"
spec = importlib.util.spec_from_file_location("prepare_fabdem", SCRIPT)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_bilinear_point_centered_grid():
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=2, height=2, count=1,
                         dtype="float32", transform=from_origin(0, 2, 1, 1)) as grid:
            grid.write(np.array([[10, 20], [30, 40]], dtype="float32"), 1)
            assert module.bilinear_geoid(grid, 1, 1) == pytest.approx(25)
            assert module.bilinear_geoid(grid, .75, 1.25) == pytest.approx(17.5)
            with pytest.raises(ValueError, match="不能覆盖"):
                module.bilinear_geoid(grid, 0, 0)


def test_reject_existing_outputs_before_reading_inputs(tmp_path):
    (tmp_path / "metadata.json").write_text("original", encoding="utf-8")
    with pytest.raises(FileExistsError, match="拒绝覆盖"):
        module.prepare(Path("missing"), Path("missing"), Path("missing"), tmp_path, 3000)
    assert (tmp_path / "metadata.json").read_text(encoding="utf-8") == "original"


def test_reject_non_positive_buffer(tmp_path):
    with pytest.raises(ValueError, match="缓冲距离"):
        module.prepare(Path("missing"), Path("missing"), Path("missing"), tmp_path, 0)
