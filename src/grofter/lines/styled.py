"""Styled line GeoPackage: the output of the line step split by `type` into the layers `ditch` and `stream`, fids kept,
each with a default QGIS style stored in the file (ditches solid blue, streams purple and partly transparent, so ditches
stand out). The stream layer gets no mound and vegetation fields (mound_*, veg_*: not measured for streams). The lines
listed in lines_to_remove.csv are removed. Those are matched by location, because fids change between versions: the
line of the given type nearest to x, y within MATCH_M.
The aggregate step reads the ditch layer of this file, and the delivery step makes the delivered line file from it.
"""

import sqlite3
from pathlib import Path

import click
import pandas as pd
import pyogrio
import shapely
from loguru import logger

from .. import gdal_tools
from ..gpkg_styles import replace_styles

MATCH_M = 5.0
STYLES = {  # layer: (RGB, opacity, width mm)
    "ditch": ("31,120,180", 1.0, 0.5),
    "stream": ("142,68,173", 0.55, 0.35),
}


def qml(rgb, opacity, width):
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.28.0" styleCategories="Symbology">
  <renderer-v2 type="singleSymbol" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1">
    <symbols>
      <symbol type="line" name="0" alpha="{opacity}" clip_to_extent="1" force_rhr="0" frame_rate="10" is_animated="0">
        <layer class="SimpleLine" enabled="1" locked="0" pass="0">
          <Option type="Map">
            <Option type="QString" name="line_color" value="{rgb},255"/>
            <Option type="QString" name="line_width" value="{width}"/>
            <Option type="QString" name="line_width_unit" value="MM"/>
            <Option type="QString" name="capstyle" value="round"/>
            <Option type="QString" name="joinstyle" value="round"/>
          </Option>
        </layer>
      </symbol>
    </symbols>
    <rotation/>
    <sizescale/>
  </renderer-v2>
  <layerGeometryType>1</layerGeometryType>
</qgis>
"""


def make_styled(src, out, remove_csv):
    """Split the line file `src` (one layer, field type = ditch/stream) into `out` (must not exist)."""
    gdal_tools.require("ogr2ogr")
    if Path(out).exists():
        raise click.ClickException(f"{out} exists")
    src, out = str(src), str(out)
    layer = pyogrio.list_layers(src)[0][0]
    for i, t in enumerate(STYLES):
        cmd = [
            "ogr2ogr",
            "-f",
            "GPKG",
            out,
            src,
            layer,
            "-where",
            f"type = '{t}'",
            "-nln",
            t,
            "-preserve_fid",
            "-gt",
            "100000",
        ]
        if i:
            cmd.insert(1, "-update")
        if t == "stream":  # no mound and vegetation fields for the streams
            fields = [f for f in pyogrio.read_info(src, layer=layer)["fields"] if not f.startswith(("mound_", "veg_"))]
            cmd += ["-select", ",".join(fields)]
        gdal_tools.run(cmd)
        logger.info(f"{t}: {pyogrio.read_info(out, layer=t)['features']} lines")

    con = sqlite3.connect(out)
    rm = pd.read_csv(remove_csv)
    for r in rm.itertuples():
        p = shapely.Point(r.x, r.y)
        near = pyogrio.read_dataframe(
            out, layer=r.type, bbox=(r.x - MATCH_M, r.y - MATCH_M, r.x + MATCH_M, r.y + MATCH_M), fid_as_index=True
        )
        near = near[near.distance(p) <= MATCH_M]
        if near.empty:
            logger.info(f"lines_to_remove: nothing within {MATCH_M} m of {r.x}, {r.y} ({r.reason[:40]}...)")
            continue
        fid = int(near.distance(p).idxmin())
        con.execute(f'DELETE FROM "{r.type}" WHERE fid = ?', (fid,))
        logger.info(f"removed {r.type} fid {fid} at {r.x}, {r.y}: {r.reason[:60]}...")
    con.commit()
    con.close()
    replace_styles(out, {t: (qml(*s), f"default style for {t}") for t, s in STYLES.items()})
    logger.info(f"styles stored: {out}")
