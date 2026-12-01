from pathlib import Path

import pytest

import grofter  # noqa: F401 -- first: points PROJ at rasterio's own database (see grofter/__init__.py)

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture
def styling():
    """The QGIS styles of the delivery of 01.12.2026 (grofter_norge_gpkg/styling and the two raster styles)."""
    return DATA / "styling"
