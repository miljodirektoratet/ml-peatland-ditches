"""The raster step: the delivered 5-band Cloud Optimized GeoTIFF and its two QGIS styles.

year.py   50 m raster of the laser year behind the 50 cm terrain model (band 4)
alpha.py  the alpha band (band 5) at every pyramid level
cog.py    pyramid, 5-band VRT, COG, styles and checks
"""

from pathlib import Path

from loguru import logger

from .cog import NAME, make_cog
from .year import make_year_raster


def run_raster(cfg):
    """Year raster (kept if it exists), then the COG and its styles in <out>/leveranse/grofter_norge_geotiff."""
    from ..delivery import sha256sums

    out, r = cfg.out, cfg.raster
    if out.year_raster.exists():
        logger.info(f"raster: {out.year_raster} exists, kept")
    else:
        make_year_raster(out.year_raster, cfg.paths.pred_raw, cfg.paths.laser)
    tif = make_cog(
        cfg.paths.pred_raw,
        out.year_raster,
        out.raster_work,
        out.delivery_tif,
        NAME,
        threads=r.threads,
        processes=r.processes,
        cachemax=r.cachemax,
        level=r.zstd_level,
        min_free_gb=r.min_free_gb,
        checks=r.checks,
    )
    sha256sums(out.delivery_tif, [Path(tif).name, f"{NAME}.qml", f"{NAME}_laseraar.qml"])
    return tif
