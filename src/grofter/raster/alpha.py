"""Alpha band (band 5) of the delivery raster, precomputed for every pyramid level in parallel.

    alfa = min(254, round(interp(grøft, [0, 5, 25, 100], [0, 0, 255, 255])) + round(interp(bekk, [0, 5, 25, 100], [0, 0, 64, 64])))
    alfa = 0 where grøft is nodata (255)

A ditch is opaque from 25 %, a stream at most 25 % opaque (64 of 255). The cap at 254 keeps the band free of the nodata value
255 (a GeoTIFF has one nodata value for all its bands). Every level gets the formula applied to bands 2 and 3 of that level: the
alpha of a pyramid level is never an average of alphas.

Worker processes read bands 2 and 3 of SRC (full resolution and each overview level of SRC) in row strips of 4096 px and write
one tiled GTiff per strip; chunks that are all zero are not written (read back as 0). Per level the strips are mosaicked
into alpha_<tag>.vrt (tag = full, 01, 02, ...), and alpha.vrt is the full-resolution mosaic with the levels as its overviews:
the single source of band 5 in cog.py. A strip that exists is kept, so an interrupted run can be started again.

A VRT pixel function would compute the same on the fly, but GDAL 3.8 evaluates it in one thread (about 30 h for Norway); here
24 processes took 13 min (26.11.2026).
SRC: the three raw bands with their pyramid; in cog.py raw3.vrt, whose average overviews are in raw3.vrt.ovr.
"""

import concurrent.futures as cf
import os
import time

import numpy as np
import rasterio as rio
from loguru import logger
from rasterio.windows import Window

from .. import gdal_tools

T0, T1 = 5, 25  # grøft / bekk in %: transparent up to T0, full alpha from T1
KG, KB = 255, 64  # full alpha of a ditch and of a stream
AMAX = 254  # cap of the sum
STRIP, CHUNK = 4096, 8192
_V = np.arange(256, dtype=float)
LUT_G = np.floor(np.interp(_V, [0, T0, T1, 100], [0, 0, KG, KG]) + 0.5).astype(np.uint16)
LUT_B = np.floor(np.interp(_V, [0, T0, T1, 100], [0, 0, KB, KB]) + 0.5).astype(np.uint16)
DESC = f"alfa 0-{AMAX} (grøft dekkende fra {T1} %, bekk høyst {round(100 * KB / 255)} % dekkende)"  # band description in the COG


def alpha(g, k):
    """Alpha from grøft and bekk (uint8 arrays, probability 0-100, 255 = nodata)."""
    a = np.minimum(LUT_G[g] + LUT_B[k], AMAX).astype(np.uint8)
    a[g == 255] = 0
    return a


_ds = {}  # per worker process: SRC opened once per level


def _level(src, lvl):
    if lvl not in _ds:
        _ds[lvl] = rio.open(src) if lvl < 0 else rio.open(src, overview_level=lvl)
    return _ds[lvl]


def _strip(task):
    src, out, lvl, tag, y0, y1, W, transform, crs = task
    f = os.path.join(out, tag, f"alpha_{tag}_{y0:08d}.tif")
    if os.path.exists(f):
        return f
    d = _level(src, lvl)
    tmp = f + ".part"
    prof = dict(
        driver="GTiff",
        width=W,
        height=y1 - y0,
        count=1,
        dtype="uint8",
        crs=crs,
        transform=rio.Affine(transform.a, 0.0, transform.c, 0.0, transform.e, transform.f + y0 * transform.e),
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="zstd",
        zstd_level=1,
        bigtiff="IF_SAFER",
    )
    with rio.open(tmp, "w", **prof) as o:
        for x0 in range(0, W, CHUNK):
            w = min(CHUNK, W - x0)
            win = Window(x0, y0, w, y1 - y0)
            a = alpha(d.read(2, window=win), d.read(3, window=win))
            if a.any():  # all-zero chunks are left out
                o.write(a, 1, window=Window(x0, 0, w, y1 - y0))
    os.replace(tmp, f)
    return f


def make_alpha(src, out, processes=8):
    """Writes OUT/alpha.vrt (and the strips and level VRTs under OUT); returns its path."""
    gdal_tools.require("gdalbuildvrt")
    src, out = os.path.abspath(src), os.path.abspath(out)
    with rio.open(src) as d:
        W0, H0, t0, crs = d.width, d.height, d.transform, d.crs
        factors = d.overviews(1)
    tasks, meta = [], {}
    for lvl in range(-1, len(factors)):
        if lvl < 0:
            W, H = W0, H0
        else:
            with rio.open(src, overview_level=lvl) as o:
                W, H = o.width, o.height
        res = W0 / W
        tag = "full" if lvl < 0 else f"{lvl + 1:02d}"
        os.makedirs(os.path.join(out, tag), exist_ok=True)
        meta[tag] = (W, H)
        tr = rio.Affine(t0.a * res, 0.0, t0.c, 0.0, t0.e * res, t0.f)
        tasks += [(src, out, lvl, tag, y0, min(H, y0 + STRIP), W, tr, crs) for y0 in range(0, H, STRIP)]
    logger.info(f"alpha: {len(tasks)} strips on {len(meta)} levels, {processes} processes")
    t = time.time()
    done = 0
    with cf.ProcessPoolExecutor(processes) as ex:
        for _ in ex.map(_strip, tasks, chunksize=1):
            done += 1
            if done % 50 == 0 or done == len(tasks):
                logger.info(f"  {done}/{len(tasks)} strips, {(time.time() - t) / 60:.1f} min")
    for tag, (W, H) in meta.items():
        files = sorted(os.path.join(out, tag, x) for x in os.listdir(os.path.join(out, tag)) if x.endswith(".tif"))
        vrt = os.path.join(out, f"alpha_{tag}.vrt")
        gdal_tools.run(["gdalbuildvrt", "-q", "-overwrite", vrt] + files)
        with rio.open(vrt) as v:
            assert (v.width, v.height) == (W, H), (tag, v.width, v.height, W, H)
    W, H = meta["full"]
    ovr = "".join(
        f'<Overview><SourceFilename relativeToVRT="1">alpha_{tag}.vrt</SourceFilename><SourceBand>1</SourceBand></Overview>'
        for tag in meta
        if tag != "full"
    )
    s = crs.to_wkt().replace("&", "&amp;").replace("<", "&lt;")
    gt0 = (t0.c, t0.a, t0.b, t0.f, t0.d, t0.e)
    main = os.path.join(out, "alpha.vrt")
    with open(main + ".tmp", "w") as f:
        f.write(
            f'<VRTDataset rasterXSize="{W}" rasterYSize="{H}">\n<SRS>{s}</SRS>\n<GeoTransform>{", ".join(repr(float(x)) for x in gt0)}</GeoTransform>\n'
            f'<VRTRasterBand dataType="Byte" band="1"><SimpleSource><SourceFilename relativeToVRT="1">alpha_full.vrt</SourceFilename><SourceBand>1</SourceBand>'
            f'<SrcRect xOff="0" yOff="0" xSize="{W}" ySize="{H}" /><DstRect xOff="0" yOff="0" xSize="{W}" ySize="{H}" /></SimpleSource>{ovr}</VRTRasterBand>\n</VRTDataset>\n'
        )
    os.replace(main + ".tmp", main)
    with rio.open(main) as v:
        n = len(v.overviews(1))
    assert n == len(meta) - 1, (n, len(meta) - 1)
    logger.info(f"alpha done: {main}")
    return main
