"""The delivery raster (grofter_sannsynlighet_norge_2006-2025_25833.tif) and its two QGIS styles.

Cloud Optimized GeoTIFF, 1 m, EPSG:25833, 5 Byte bands, ZSTD level 9, 512 px blocks, internal overviews made per band:
  band 1-3  bakgrunn, grøft, bekk: the three bands of the raw prediction, unchanged (probability 0-100, nodata 255)
  band 4    laser year minus 2000 of the laser data behind the 50 cm terrain model, nearest from the 50 m year raster
            (year.py); 0 = no laser data
  band 5    alpha (colour interpretation Alpha, alpha.py): grøft opaque from 25 %, bekk at most 25 % opaque, 0 where
            there is no prediction; 0-254, so that no band holds 255 except as nodata in bands 1-3 (GeoTIFF keeps one nodata
            value for the whole file, so gdalinfo shows 255 on all five bands)
Overviews: levels 2, 4, 8, ... down to a smallest side of at least 256 px (12 levels for Norway). Bands 1-3 are averaged
(gdaladdo -r average on a 3-band VRT, external raw3.vrt.ovr), band 4 is taken from the 50 m year raster and its mode overviews
(never averaged), band 5 is the alpha formula applied to bands 2 and 3 of the same level. Every band of the 5-band VRT has one
source with these levels, so the VRT shows them as its own overviews, and the COG driver copies them (OVERVIEWS=FORCE_USE_EXISTING).
Styles: NAME.qml (grøft red, band 2 stretched 0-50; bekk blue, band 3 stretched 0-100; band 5 as alpha) and NAME_laseraar.qml
(band 4 in classes of laser years).

Steps; a step whose result exists is skipped, so a stopped run can be started again:
  1  year_b.tif         Byte copy of the year raster (year - 2000) for the extent of the raw raster, with mode overviews
  2  raw3.vrt (+.ovr)   the three raw bands and their average overviews
  3  alpha/alpha.vrt    alpha at every level, computed in parallel (alpha.py)
  4  NAME.vrt           the 5-band VRT that is converted; NAME.qml and NAME_laseraar.qml (in the delivery folder)
  5  NAME.tif           the COG in the delivery folder (written as NAME.tif.tmp.tif, renamed when complete)
  6  checks             gdalinfo, COG validator (if the system GDAL Python has it), sample windows against the sources at full
                        resolution, alpha and years in the overview levels; the log ends with "ALL OK" when everything passed
For Norway (25./26.11.2026) step 2 took 2.9 h, step 3 13 min with 24 processes and step 5 7 h with 4 threads; the work folder
needs about 40 GB (raw3.vrt.ovr) + 25 GB (alpha), the delivery folder 115 GB (the COG). Every GDAL command runs with nice 19
and idle IO priority, and the run stops by itself if the free space on the work disk falls below min_free_gb.
Needs the GDAL >= 3.8 command-line tools (grofter.gdal_tools).
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time

import numpy as np
import rasterio as rio
from loguru import logger
from rasterio.windows import Window

from .. import gdal_tools
from . import alpha as A

NAME = "grofter_sannsynlighet_norge_2006-2025_25833"
DESC = [
    "bakgrunn (sannsynlighet 0-100)",
    "grøft (sannsynlighet 0-100)",
    "bekk (sannsynlighet 0-100)",
    "laserår minus 2000 for laserdataene bak 50 cm terrengmodellen, oppløsning 50 m (0 = ingen laserdata)",
    A.DESC,
]
COLOR = ["Gray", "Undefined", "Undefined", "Undefined", "Alpha"]
VALIDATOR = "osgeo_utils.samples.validate_cloud_optimized_geotiff"  # run with the system python3 of GDAL, if present

# ---------------------------------------------------------------- QGIS styles
QML_HEAD = """<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.28.0-Firenze" styleCategories="Symbology">
  <pipe>
    <provider><resampling enabled="false" maxOversampling="2" zoomedInResamplingMethod="nearestNeighbour" zoomedOutResamplingMethod="nearestNeighbour"/></provider>
"""
QML_TAIL = """    <brightnesscontrast brightness="0" contrast="0" gamma="1"/>
    <huesaturation colorizeOn="0" colorizeRed="255" colorizeGreen="128" colorizeBlue="128" colorizeStrength="100" grayscaleMode="0" saturation="0" invertColors="0"/>
    <rasterresampler maxOversample="2"/>
    <resamplingStage>resamplingFilter</resamplingStage>
  </pipe>
  <blendMode>0</blendMode>
</qgis>
"""
QML_MM = (
    "<minMaxOrigin><limits>None</limits><extent>WholeRaster</extent><statAccuracy>Estimated</statAccuracy><cumulativeCutLower>0.02</cumulativeCutLower>"
    "<cumulativeCutUpper>0.98</cumulativeCutUpper><stdDevFactor>2</stdDevFactor></minMaxOrigin>"
)
YEAR_CLASSES = [
    (9, "#8c510a", "2006-2009"),
    (12, "#bf812d", "2010-2012"),
    (15, "#dfc27d", "2013-2015"),
    (17, "#f6e8c3", "2016-2017"),
    (19, "#c7eae5", "2018-2019"),
    (21, "#80cdc1", "2020-2021"),
    (23, "#35978f", "2022-2023"),
    (100, "#01665e", "2024-2025"),
]  # band 4 = year - 2000; upper bound of each class


def qml_main():
    """Default style: grøft red, bekk blue, band 5 as alpha."""
    return (
        QML_HEAD
        + f"""    <rasterrenderer type="multibandcolor" redBand="2" greenBand="-1" blueBand="3" alphaBand="5" opacity="1" nodataColor="">
      <rasterTransparency/>{QML_MM}
      <redContrastEnhancement><minValue>0</minValue><maxValue>50</maxValue><algorithm>StretchToMinimumMaximum</algorithm></redContrastEnhancement>
      <blueContrastEnhancement><minValue>0</minValue><maxValue>100</maxValue><algorithm>StretchToMinimumMaximum</algorithm></blueContrastEnhancement>
    </rasterrenderer>
"""
        + QML_TAIL
    )


def qml_year():
    """Band 4 in classes of laser years (0 = no laser data, transparent)."""
    return (
        QML_HEAD
        + f"""    <rasterrenderer type="singlebandpseudocolor" band="4" alphaBand="-1" opacity="1" nodataColor="" classificationMin="0" classificationMax="100">
      <rasterTransparency/>{QML_MM}
      <rastershader><colorrampshader colorRampType="DISCRETE" classificationMode="1" clip="0" minimumValue="0" maximumValue="100" labelPrecision="0">
        <item value="0" color="#000000" alpha="0" label="ikke dekket"/>
"""
        + "".join(
            f'        <item value="{v}" color="{c}" alpha="255" label="{label}"/>\n' for v, c, label in YEAR_CLASSES
        )
        + """      </colorrampshader></rastershader>
    </rasterrenderer>
"""
        + QML_TAIL
    )


# ---------------------------------------------------------------- VRT text
def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;")


def levels(WX, WY):
    """Overview factors: 2, 4, ... while the smallest side of the level is at least 256 px."""
    L = []
    while min(WX, WY) / 2 ** (len(L) + 1) >= 256:
        L.append(2 ** (len(L) + 1))
    return L


def year_grid(gt, WX, WY, ygt, ysize):
    """Position of the raw raster in the year raster: fractional offset (c0, r0) and the whole cells (ci, rj, nc, nr) that cover it."""
    R = ygt[1]
    c0, r0 = (gt[0] - ygt[0]) / R, (ygt[3] - gt[3]) / R
    ci, rj = int(c0), int(r0)
    nc = min(ysize[0], int(-(-(c0 + WX / R) // 1))) - ci
    nr = min(ysize[1], int(-(-(r0 + WY / R) // 1))) - rj
    return R, c0, r0, ci, rj, nc, nr


def year_b_vrt(year, srs, ygt, R, ci, rj, nc, nr):
    """Byte copy of the year raster part (ScaleOffset -2000; year 0 stays 0 because Byte clamps at 0)."""
    return (
        f'<VRTDataset rasterXSize="{nc}" rasterYSize="{nr}">\n<SRS>{esc(srs)}</SRS>\n<GeoTransform>{ygt[0] + ci * R}, {R}, 0.0, {ygt[3] - rj * R}, 0.0, {-R}</GeoTransform>\n'
        f'<VRTRasterBand dataType="Byte" band="1"><ComplexSource><SourceFilename relativeToVRT="0">{year}</SourceFilename><SourceBand>1</SourceBand>'
        f'<SrcRect xOff="{ci}" yOff="{rj}" xSize="{nc}" ySize="{nr}" /><DstRect xOff="0" yOff="0" xSize="{nc}" ySize="{nr}" />'
        f"<ScaleOffset>-2000</ScaleOffset><ScaleRatio>1</ScaleRatio></ComplexSource></VRTRasterBand>\n</VRTDataset>\n"
    )


def main_vrt(src3, year_b, alpha_vrt, srs, gt, WX, WY, R, c0, r0, ci, rj):
    """The 5-band VRT: one SimpleSource per band, so each band shows the overview levels of its source."""

    def simple(f, b, srect=None):
        sr = srect or f'<SrcRect xOff="0" yOff="0" xSize="{WX}" ySize="{WY}" />'
        return (
            f'<SimpleSource><SourceFilename relativeToVRT="0">{f}</SourceFilename><SourceBand>{b}</SourceBand>'
            f'{sr}<DstRect xOff="0" yOff="0" xSize="{WX}" ySize="{WY}" /></SimpleSource>'
        )

    def band(i, body, nod):
        return (
            f'<VRTRasterBand dataType="Byte" band="{i}">'
            + ("<NoDataValue>255</NoDataValue>" if nod else "")
            + f"<ColorInterp>{COLOR[i - 1]}</ColorInterp><Description>{DESC[i - 1]}</Description>{body}</VRTRasterBand>\n"
        )

    v = f'<VRTDataset rasterXSize="{WX}" rasterYSize="{WY}">\n<SRS>{esc(srs)}</SRS>\n<GeoTransform>{gt[0]}, 1.0, 0.0, {gt[3]}, 0.0, -1.0</GeoTransform>\n'
    v += band(1, simple(src3, 1), True) + band(2, simple(src3, 2), True) + band(3, simple(src3, 3), True)
    v += band(
        4,
        simple(
            year_b,
            1,
            f'<SrcRect xOff="{c0 - ci:.6f}" yOff="{r0 - rj:.6f}" xSize="{WX / R:.6f}" ySize="{WY / R:.6f}" />',
        ),
        False,
    )
    v += band(5, simple(alpha_vrt, 1), False)
    return v + "</VRTDataset>\n"


# ---------------------------------------------------------------- run
def make_cog(
    raw, year, work, dest, name=NAME, threads=4, processes=8, cachemax=2048, level=9, min_free_gb=100.0, checks=40
):
    """Steps 1-6 of the module docstring. raw: the raw prediction (3 Byte bands, nodata 255, 1 m; better on local disk);
    year: the 50 m year raster (year.py); work: folder for the intermediate files; dest: folder of the COG and styles."""
    gdal_tools.require("gdal_translate", "gdaladdo", "gdalinfo", "gdalbuildvrt")
    W = os.path.abspath(work)
    os.makedirs(W, exist_ok=True)
    D = os.path.abspath(dest)
    os.makedirs(D, exist_ok=True)
    RAW, YEAR = os.path.abspath(raw), os.path.abspath(year)
    ENV = dict(GDAL_NUM_THREADS=str(threads), GDAL_CACHEMAX=str(cachemax), OMP_NUM_THREADS="1")
    PRE = gdal_tools.nice_prefix()
    T_START = time.time()

    def free_gb():
        return shutil.disk_usage(W).free / 1e9

    def run(cmd):
        """Run one command at idle priority; stop it if the disk gets too full."""
        cmd = [str(c) for c in cmd]
        logger.info("run: " + " ".join(cmd))
        t = time.time()
        proc = subprocess.Popen(PRE + cmd, env=gdal_tools.env(**ENV))
        stop = []  # noqa: S603

        def guard():
            while proc.poll() is None:
                if free_gb() < min_free_gb:
                    stop.append(free_gb())
                    proc.terminate()
                    return
                time.sleep(30)

        threading.Thread(target=guard, daemon=True).start()
        rc = proc.wait()
        if stop:
            sys.exit(f"STOPPED: only {stop[0]:.0f} GB free on the work disk (limit {min_free_gb:.0f} GB)")
        if rc != 0:
            sys.exit(f"FAILED (exit {rc}): {' '.join(cmd)}")
        logger.info(f"  done in {time.time() - t:.0f} s, {free_gb():.0f} GB free")

    def info(f):
        return json.loads(
            subprocess.run(
                PRE + ["gdalinfo", "-json", f],
                env=gdal_tools.env(**ENV),
                check=True,  # noqa: S603
                capture_output=True,
                text=True,
            ).stdout
        )

    # ------------------------------------------------------------ 0. inputs
    ri, yi = info(RAW), info(YEAR)
    WX, WY = ri["size"]
    gt, ygt = ri["geoTransform"], yi["geoTransform"]
    assert len(ri["bands"]) == 3 and all(b["type"] == "Byte" and b.get("noDataValue") == 255 for b in ri["bands"]), (
        "raw: expected 3 Byte bands with nodata 255"
    )
    assert gt[1] == 1.0 and gt[5] == -1.0 and ygt[1] == -ygt[5], "raw: expected 1 m pixels, year: square pixels"
    R, c0, r0, ci, rj, nc, nr = year_grid(gt, WX, WY, ygt, yi["size"])
    assert c0 >= 0 and r0 >= 0 and nc > 0 and nr > 0, (
        "the year raster does not cover the upper-left corner of the raw raster"
    )
    LEVELS = levels(WX, WY)
    logger.info(
        f"raw {WX} x {WY}, origin {gt[0]}, {gt[3]} | year raster part {nc} x {nr} px of {R:g} m from col {ci}, row {rj} | overview levels {LEVELS} | {free_gb():.0f} GB free"
    )
    srs = ri["coordinateSystem"]["wkt"]

    # ------------------------------------------------------------ 1. Byte year raster (year - 2000)
    YB = f"{W}/year_b.tif"
    if not os.path.exists(YB):
        with open(f"{W}/year_b.vrt", "w") as fh:
            fh.write(year_b_vrt(YEAR, srs, ygt, R, ci, rj, nc, nr))
        run(
            [
                "gdal_translate",
                "-q",
                "-co",
                "TILED=YES",
                "-co",
                "BLOCKXSIZE=512",
                "-co",
                "BLOCKYSIZE=512",
                "-co",
                "COMPRESS=ZSTD",
                f"{W}/year_b.vrt",
                YB + ".tmp.tif",
            ]
        )
        run(
            ["gdaladdo", "-q", "-r", "mode", YB + ".tmp.tif"]
            + [str(level) for level in LEVELS if min(nc, nr) / level >= 1]
        )
        os.replace(YB + ".tmp.tif", YB)

    # ------------------------------------------------------------ 2. the three raw bands with average overviews
    SRC = f"{W}/raw3.vrt"
    if not os.path.exists(SRC + ".ovr.done"):
        run(["gdal_translate", "-q", "-of", "VRT", RAW, SRC])
        run(["gdaladdo", "-q", "-clean", SRC])  # drops an .ovr left by an interrupted run
        run(
            [
                "gdaladdo",
                "-r",
                "average",
                "--config",
                "COMPRESS_OVERVIEW",
                "ZSTD",
                "--config",
                "ZSTD_LEVEL_OVERVIEW",
                "1",
                "--config",
                "BIGTIFF_OVERVIEW",
                "YES",
                "--config",
                "INTERLEAVE_OVERVIEW",
                "PIXEL",
                "--config",
                "GDAL_TIFF_OVR_BLOCKSIZE",
                "512",
                SRC,
            ]
            + [str(level) for level in LEVELS]
        )
        with open(SRC + ".ovr.done", "w") as fh:
            fh.write(time.strftime("%F %T\n"))

    # ------------------------------------------------------------ 3. alpha at every level
    AV = f"{W}/alpha/alpha.vrt"
    if not os.path.exists(AV):
        A.make_alpha(SRC, f"{W}/alpha", processes)

    # ------------------------------------------------------------ 4. the 5-band VRT and the styles
    VRT = f"{W}/{name}.vrt"
    with open(VRT, "w") as fh:
        fh.write(main_vrt(SRC, YB, AV, srs, gt, WX, WY, R, c0, r0, ci, rj))
    vi = info(VRT)
    novr = [len(b.get("overviews", [])) for b in vi["bands"]]
    assert novr == [len(LEVELS)] * 5, (
        f"the VRT shows {novr} overview levels per band, expected {len(LEVELS)}: do not convert (the COG driver would not get the per-band levels)"
    )
    logger.info(
        f"VRT ok: 5 bands, {novr[0]} overview levels, smallest {vi['bands'][0]['overviews'][-1]['size'] if novr[0] else '-'}"
    )
    for f, txt in ((f"{D}/{name}.qml", qml_main()), (f"{D}/{name}_laseraar.qml", qml_year())):
        with open(f, "w") as fh:
            fh.write(txt)

    # ------------------------------------------------------------ 5. COG
    OUT = f"{D}/{name}.tif"
    if not os.path.exists(OUT):
        run(
            [
                "gdal_translate",
                "-of",
                "COG",
                "-co",
                "COMPRESS=ZSTD",
                "-co",
                f"LEVEL={level}",
                "-co",
                "BLOCKSIZE=512",
                "-co",
                "BIGTIFF=YES",
                "-co",
                f"NUM_THREADS={threads}",
                "-co",
                "OVERVIEWS=FORCE_USE_EXISTING",
                VRT,
                OUT + ".tmp.tif",
            ]
        )
        os.replace(OUT + ".tmp.tif", OUT)
    logger.info(f"COG {os.path.getsize(OUT) / 1e9:.2f} GB")

    # ------------------------------------------------------------ 6. checks
    oi = info(OUT)
    ob = oi["bands"]
    assert (
        oi["metadata"].get("IMAGE_STRUCTURE", {}).get("LAYOUT") == "COG"
        and oi["metadata"]["IMAGE_STRUCTURE"].get("COMPRESSION") == "ZSTD"
    ), "not a ZSTD COG"
    assert oi["size"] == [WX, WY] and oi["geoTransform"] == ri["geoTransform"], (
        "size or georeference differ from the raw raster"
    )
    assert len(ob) == 5 and all(
        b["type"] == "Byte" and b["block"] == [512, 512] and b.get("noDataValue") == 255 for b in ob
    ), "bands: expected 5 Byte bands, 512 blocks, nodata 255"
    assert ob[4]["colorInterpretation"] == "Alpha" and [b.get("description", "") for b in ob] == DESC, (
        "alpha interpretation or band descriptions wrong"
    )
    assert [len(b.get("overviews", [])) for b in ob] == [len(LEVELS)] * 5, "overview levels missing in the COG"
    has_validator = (
        shutil.which("python3")
        and subprocess.run(["python3", "-c", f"import {VALIDATOR}"], capture_output=True, check=False).returncode == 0
    )  # noqa: S607
    if has_validator:
        val = subprocess.run(
            PRE + ["python3", "-m", VALIDATOR, OUT],
            env=gdal_tools.env(**ENV),
            capture_output=True,
            text=True,
            check=False,
        )  # noqa: S603
        assert val.returncode == 0 and "is a valid cloud optimized GeoTIFF" in val.stdout, (
            "COG validation failed:\n" + val.stdout + val.stderr
        )
        logger.info(
            "gdalinfo ok (5 Byte bands, nodata 255, band 5 Alpha, delivered band descriptions, 512 blocks, ZSTD, layout COG); validator: valid COG"
        )
    else:
        logger.warning(
            "gdalinfo ok (layout COG), but the COG validator of GDAL's Python (osgeo_utils) was not found, so it did not run"
        )

    with rio.open(OUT) as d, rio.open(RAW) as s, rio.open(YEAR) as y:
        rng = np.random.default_rng(1)
        n = 2048
        nwin = bad = 0
        tries = 0
        while nwin < checks and tries < checks * 60:
            tries += 1
            x0 = int(rng.integers(0, max(1, WX - n)))
            y0 = int(rng.integers(0, max(1, WY - n)))
            w, h = min(n, WX), min(n, WY)
            raw_ = s.read(window=Window(x0, y0, w, h))
            if (raw_[0] == 255).all() and tries % 20:  # mostly windows with data, now and then an empty one
                continue
            nwin += 1
            o = d.read(window=Window(x0, y0, w, h))
            yc, yr_ = (
                int(c0 + x0 / R),
                int(r0 + y0 / R),
            )  # year cells under the window (nearest: the cell that holds the centre of the 1 m pixel)
            yy = y.read(
                1,
                window=Window(
                    yc,
                    yr_,
                    min(y.width - yc, int(c0 + (x0 + w) / R) - yc + 1),
                    min(y.height - yr_, int(r0 + (y0 + h) / R) - yr_ + 1),
                ),
            )
            yy = yy[(np.floor(r0 + (y0 + np.arange(h) + 0.5) / R) - yr_).astype(int)][
                :, (np.floor(c0 + (x0 + np.arange(w) + 0.5) / R) - yc).astype(int)
            ]
            ok = bool(
                (o[:3] == raw_).all()
                and (o[3] == np.where(yy > 0, yy.astype(int) - 2000, 0)).all()
                and (o[4] == A.alpha(raw_[1], raw_[2])).all()
            )
            bad += not ok
        assert bad == 0 and nwin > 0, f"{bad} of {nwin} sample windows differ from the sources at full resolution"
        logger.info(
            f"full resolution: {nwin} sample windows of {n} px equal the raw bands, year - 2000 and the alpha formula"
        )
        yr_all = y.read(1, window=Window(ci, rj, nc, nr)) if nc * nr < 4e8 else None
        years = (
            set(np.unique(yr_all).tolist())
            if yr_all is not None
            else set(
                np.concatenate(
                    [np.unique(y.read(1, window=Window(ci, rj + k, nc, min(5000, nr - k)))) for k in range(0, nr, 5000)]
                ).tolist()
            )
        )
    allowed = {0} | {v_ - 2000 for v_ in years if v_ > 0}
    for k, lv in enumerate(LEVELS):
        with rio.open(OUT, overview_level=k) as ovd:
            ow, oh = ovd.width, ovd.height
            m = min(1024, ow, oh)
            bad = 0
            nw = 0
            for _ in range(12):
                x0 = int(rng.integers(0, ow - m + 1))
                y0 = int(rng.integers(0, oh - m + 1))
                g, b3, yr, al = (ovd.read(b, window=Window(x0, y0, m, m)) for b in (2, 3, 4, 5))
                nw += 1
                bad += not (bool((al == A.alpha(g, b3)).all()) and set(np.unique(yr).tolist()) <= allowed)
        assert bad == 0, f"overview 1:{lv}: alpha or year wrong in {bad} of {nw} windows"
    logger.info(
        f"overviews: in all {len(LEVELS)} levels alpha equals the formula on bands 2 and 3 of the level and band 4 holds only real years"
        + (f"; size of the last level {ow} x {oh}" if LEVELS else "")
    )
    logger.info(f"ALL OK: {OUT} ({os.path.getsize(OUT) / 1e9:.2f} GB) in {(time.time() - T_START) / 3600:.2f} h")
    return OUT
