"""50 m raster with the year of the laser data behind the 50 cm terrain model: the source of band 4 of the delivery raster.

Same footprints and tile logic as grofter.laser: every tile of the terrain model takes the year from the footprints of the
run that made it, as listed per tile in tile_sources.parquet; where neighbouring tiles overlap (10 m), the later tile in
the VRT is on top. 0 = no laser data or no tile.

Grid: the grid of the raw prediction (`grid`) in 50 m cells from its upper-left corner, UInt16, nodata 0, ZSTD with
predictor 2, 512 px blocks, mode overviews 2-64. Rows are made in `bands` row bands so that the memory stays small (the
whole country at once needs about 5 GB); every cell only depends on its own centre, so the number of bands does not
change the result. With `bounds` only the cells of the grid that cover that window are made.
"""

from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
import rasterio as rio
import shapely
from loguru import logger
from rasterio.features import rasterize
from rasterio.windows import Window

RES = 50.0  # m; band 4 of the delivery is defined on this grid
BANDS = 8


def make_year_raster(out, grid, laser, res=RES, bands=BANDS, bounds=None):
    """Write the year raster `out` on the grid of the raster `grid`. `laser`: config.LaserPaths."""
    with rio.open(grid) as r:
        b = r.bounds
    x0, y1, W, Hh = b.left, b.top, int(np.ceil((b.right - b.left) / res)), int(np.ceil((b.top - b.bottom) / res))
    if bounds:
        bd = bounds
        c0, r0, c1, r1 = (
            int(np.floor((bd[0] - b.left) / res)),
            int(np.floor((b.top - bd[3]) / res)),
            int(np.ceil((bd[2] - b.left) / res)),
            int(np.ceil((b.top - bd[1]) / res)),
        )
        x0, y1, W, Hh = b.left + c0 * res, b.top - r0 * res, c1 - c0, r1 - r0
    tiles = gpd.read_parquet(laser.tile_sources).sort_values("vrt_order")
    paths = {k: str(p) for k, p in laser.footprints().items()}
    code = {k: i + 1 for i, k in enumerate(paths)}
    fps = {}
    for k, f in paths.items():
        t = (
            gpd.read_parquet(f)[["AARSTALL", "geometry"]]
            if f.endswith(".parquet")
            else pyogrio.read_dataframe(f, columns=["AARSTALL"])
        )
        fps[k] = [
            (g, int(y)) for g, y in zip(shapely.force_2d(t.geometry.values), t.AARSTALL, strict=True) if g is not None
        ]
    tile_shapes = list(zip(tiles.geometry.values, tiles.footprints.map(code), strict=True))
    prof = dict(
        driver="GTiff",
        width=W,
        height=Hh,
        count=1,
        dtype="uint16",
        crs=rio.crs.CRS.from_epsg(25833),
        transform=rio.transform.from_origin(x0, y1, res, res),
        nodata=0,
        compress="zstd",
        predictor=2,
        tiled=True,
        blockxsize=512,
        blockysize=512,
    )
    km2 = {}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with rio.open(out, "w", **prof) as d:
        rows = np.linspace(0, Hh, max(1, min(bands, Hh)) + 1).astype(int)
        for ra, rb in zip(rows[:-1], rows[1:], strict=True):
            shape, T = (rb - ra, W), rio.transform.from_origin(x0, y1 - ra * res, res, res)
            src = rasterize(
                tile_shapes, shape, transform=T, dtype="uint8", fill=0
            )  # which footprints apply where; the later tile in the VRT is drawn on top
            yr = np.zeros(shape, "uint16")
            for k, shp in fps.items():
                c = rasterize(shp, shape, transform=T, dtype="uint16", fill=0)
                np.copyto(yr, c, where=src == code[k])
            d.write(yr, 1, window=Window(0, ra, W, rb - ra))
            v, n = np.unique(yr[yr > 0], return_counts=True)
            for vv, nn in zip(v.tolist(), n.tolist(), strict=True):
                km2[vv] = km2.get(vv, 0) + nn
            logger.info(f"year raster rows {ra}-{rb} done")
        d.set_band_description(1, "aar for laserprosjektet bak 50 cm terrengmodellen")
    with rio.open(out, "r+") as d:  # levels 2-64 (a small test grid gets only the levels that have at least 1 px)
        d.build_overviews([f for f in (2, 4, 8, 16, 32, 64) if min(W, Hh) / f >= 1], rio.enums.Resampling.mode)
    logger.info(
        f"year raster {out}: km2 per year { ({k: round(v * res * res / 1e6) for k, v in sorted(km2.items())}) }"
    )
    return out
