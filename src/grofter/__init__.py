"""Grøfter i myr: the national map of ditches in Norwegian mires and forests (Miljødirektoratet, 2026).

Steps, each a subcommand of ``grofter`` (see cli.py):

    predict    the ensemble of the three trained models -> 1 m probability rasters (grofter.predict)
    lines      probability + terrain -> ditch and stream lines with depth, width, volume, spoil mounds,
               vegetation and laser fields (grofter.lines, grofter.vegetation, grofter.laser)
    aggregate  lines summed per forest/mire polygon, per kommune and per fylke (grofter.aggregate)
    delivery   the delivered GeoPackages with Norwegian field names and QGIS styles (grofter.delivery)
    raster     the delivered 5-band Cloud Optimized GeoTIFF and its styles (grofter.raster)
"""

import os
from pathlib import Path

# Some machines export PROJ_LIB/PROJ_DATA pointing at a system proj.db older than what the wheels expect; GDAL then loses
# EPSG resolution. rasterio bundles a current copy: use it (the 2026 run did the same). The system GDAL tools that some
# steps call get the environment without these variables (grofter.gdal_tools).
_bundled = Path(__import__("rasterio").__file__).parent / "proj_data"
if _bundled.exists():
    os.environ["PROJ_LIB"] = os.environ["PROJ_DATA"] = str(_bundled)

__version__ = "1.0.0"
