"""The delivered GeoPackages (delivery of 01.12.2026), with Norwegian field names and QGIS styles stored in the files.

Lines, from the styled line file (grofter.lines.styled), in LINES_FILE:
  layer grofter: the ditch lines, fields DITCH + LASER below (in that order)
  layer bekker:  the stream lines, fields COMMON + LASER (no mound and vegetation fields)
  Fids are kept from the styled file (= the line step's fids). Styles:
  grofter: graduated in shades of red (ColorBrewer «Reds») by usikkerhet (normalised mutual information, %, line mean),
           classes under 1, 1-1.5, 1.5-2.5, 2.5-6 and from 6 %
  bekker:  blue #0000ff, 25 % opacity (as the bekk part of the raster's alpha band)
  The values are copied unchanged: the line step already rounds every float field to 2 decimals (float32) and the
  vegetation fields to 2 decimals, and the laser point densities are whole or one-decimal numbers. The output is checked
  for that, so the stated rounding holds for every delivered value.

Polygons and kommuner, from the GeoPackage of the aggregate step:
  FLATER, layer `flater`: the forest/mire polygons of Nasjonalt grunnkart for arealanalyse with ditch lines
      (ditch_length_m > 0), in the order of their fid in the aggregate and numbered 1..N, with the grunnkart attributes
      arealdekkeniva1 and grunnforhold (joined back by a point inside each polygon: the aggregated polygons are the
      grunnkart faces, only clipped at the outline of Norway; the join is checked against the polygon's arealdekkekode,
      kommunenummer and grunnforhold) followed by the ditch summaries (OURS).
  KOMMUNER, layer `kommuner`: the layer `kommuner` of the aggregate (sums per kommune for myr and skog, from all
      polygons, also those without lines), selected and renamed.
  Styles:
  flater:   rule-based by arealdekkeniva1, myr in shades of red and skog in shades of green, on tetthet_m_ha classes under
            25, 25-100, 100-200, 200-400 and from 400 m/ha; an empty density (polygons under 0.1 ha) is drawn in the
            lowest class
  kommuner: graduated shades of red by tetthet_m_ha_myr, same classes

Next to the files: styling/<layer>.qml (the same styles as files, for loading by hand) and SHA256SUMS.txt.
"""

import concurrent.futures as cf
import hashlib
import os
import sqlite3
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from loguru import logger

from . import gdal_tools
from .gpkg_styles import read_default_style, upsert_styles

LINES_FILE = "grofter_linjer_norge_2006-2025_25833.gpkg"

# ---------------------------------------------------------------- lines
COMMON = [
    ("type", "type"),
    ("arealdekkekode", "arealdekkekode"),
    ("ditch_mean", "groft_sanns"),
    ("stream_mean", "bekk_sanns"),
    ("model_disagreement_mean", "usikkerhet"),
    ("depth_mean", "dybde"),
    ("width_mean", "bredde"),
    ("ditch_length", "lengden"),
]
DITCH = COMMON + [
    ("volume_m3", "volum"),
    ("volume_density_mean", "groft_vol_m"),
    ("mound_height_mean", "voll_hoyde"),
    ("mound_vol_density_mean", "voll_volum"),
    ("veg_cover_r1", "kronedekning"),
    ("veg_h50t_r1", "veg_hoyde_m"),
]
LASER = [("laser_project", "laser_prj"), ("laser_year", "laser_aar"), ("laser_density", "laser_pkt")]
LAYERS = {"grofter": ("ditch", DITCH + LASER), "bekker": ("stream", COMMON + LASER)}
# ColorBrewer «Reds» (decided 26.11.2026: top class from 6 %: 3 % of the lines)
REDS_USIKKERHET = [
    (0, 1, "#fcbba1", "under 1 %"),
    (1, 1.5, "#fc9272", "1–1.5 %"),
    (1.5, 2.5, "#fb6a4a", "1.5–2.5 %"),
    (2.5, 6, "#cb181d", "2.5–6 %"),
    (6, 100, "#67000d", "6 % og mer"),
]
DECIMALS = 2


def sym(name, color, opacity, width):
    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return (
        f'<symbol type="line" name="{name}" alpha="{opacity}" clip_to_extent="1" force_rhr="0"><layer class="SimpleLine" enabled="1" locked="0" pass="0"><Option type="Map">'
        f'<Option type="QString" name="line_color" value="{r},{g},{b},255"/><Option type="QString" name="line_width" value="{width}"/>'
        '<Option type="QString" name="line_width_unit" value="MM"/><Option type="QString" name="capstyle" value="round"/><Option type="QString" name="joinstyle" value="round"/>'
        "</Option></layer></symbol>"
    )


def qml_grofter():
    ranges = "".join(
        f'<range lower="{lo}" upper="{hi}" symbol="{i}" label="{lab}" render="true"/>'
        for i, (lo, hi, c, lab) in enumerate(REDS_USIKKERHET)
    )
    syms = "".join(sym(str(i), c, 1, 0.5) for i, (lo, hi, c, lab) in enumerate(REDS_USIKKERHET))
    return (
        "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n<qgis version=\"3.28.0\" styleCategories=\"Symbology\">"
        '<renderer-v2 type="graduatedSymbol" attr="usikkerhet" graduatedMethod="GraduatedColor" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1">'
        f"<ranges>{ranges}</ranges><symbols>{syms}</symbols>"
        "<source-symbol>"
        + sym("0", REDS_USIKKERHET[2][2], 1, 0.5)
        + '</source-symbol><mode name="manual"/><labelformat format="%1 - %2" decimalplaces="1" trimtrailingzeroes="1"/>'
        "</renderer-v2><layerGeometryType>1</layerGeometryType></qgis>\n"
    )


def qml_bekker():
    return (
        "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n<qgis version=\"3.28.0\" styleCategories=\"Symbology\">"
        '<renderer-v2 type="singleSymbol" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1"><symbols>'
        + sym("0", "#0000ff", 0.25, 0.5)
        + "</symbols></renderer-v2><layerGeometryType>1</layerGeometryType></qgis>\n"
    )


LINE_STYLES = {
    "grofter": (qml_grofter, "Grøfter i rødtoner etter usikkerhet"),
    "bekker": (qml_bekker, "Bekker, blå og delvis gjennomsiktige"),
}


def write_line_styles(out):
    """Default style of each layer in layer_styles (inserted, or replaced if the layer has one)."""
    upsert_styles(out, {lay: (qml(), desc) for lay, (qml, desc) in LINE_STYLES.items()})


def check_decimals(out):
    """Every float field of the delivery has at most DECIMALS decimals (float32 values within their precision)."""
    con = sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    bad = {}
    for lay in LAYERS:
        cols = [c[1] for c in con.execute(f'PRAGMA table_info("{lay}")') if c[2] in ("FLOAT", "REAL", "DOUBLE")]
        n = con.execute(
            f'SELECT {", ".join(f"""sum(abs("{c}" - round("{c}", {DECIMALS})) > 1e-6 * max(1, abs("{c}")))""" for c in cols)} FROM "{lay}"'
        ).fetchone()
        bad.update({f"{lay}.{c}": k for c, k in zip(cols, n) if k})
    con.close()
    assert not bad, f"values with more than {DECIMALS} decimals: {bad}"
    logger.info(f"all float fields at most {DECIMALS} decimals")


def make_delivery_lines(src, out):
    """The delivered line file `out` (must not exist) from the styled line file `src`."""
    gdal_tools.require("ogr2ogr")
    src, out = str(src), str(out)
    assert not Path(out).exists(), out
    for i, (lay, (old, fields)) in enumerate(LAYERS.items()):
        sql = "SELECT fid, " + ", ".join(f'"{a}" AS "{b}"' for a, b in fields) + f', geom FROM "{old}"'
        cmd = [
            "ogr2ogr",
            "-f",
            "GPKG",
            out,
            src,
            "-sql",
            sql,
            "-nln",
            lay,
            "-preserve_fid",
            "-gt",
            "200000",
            "-nlt",
            "LINESTRING",
            "-a_srs",
            "EPSG:25833",
        ]
        if i:
            cmd.insert(1, "-update")
        gdal_tools.run(cmd)
        logger.info(f"{lay} written")
    write_line_styles(out)
    con = sqlite3.connect(out)
    for lay, (_old, fields) in LAYERS.items():
        have = [c[1] for c in con.execute(f'PRAGMA table_info("{lay}")')][2:]
        assert have == [b for a, b in fields], (lay, have)
        logger.info(f"{lay} {con.execute(f'SELECT count(*), min(fid), max(fid) FROM "{lay}"').fetchone()}")
    con.close()
    check_decimals(out)


# ---------------------------------------------------------------- polygons and kommuner
FLATER, KOMMUNER = "grofter_flater_norge_2006-2025_25833.gpkg", "grofter_kommuner_norge_2006-2025_25833.gpkg"
WITH_LINES = "ditch_length_m > 0"  # only the polygons with some ditch line on them (25.11.2026)
INCLUDE = ("31", "32", "33", "34", "35", "60", "61", "62", "63", "64", "65")
GK_KEEP = ["arealdekkeniva1", "grunnforhold"]  # only these two grunnkart fields in the delivery (26.11.2026)
GK_CHECK = ["arealdekkekode", "kommunenummer", "lokalid"]  # read to check the join
OURS = [
    ("area_ha", "areal_ha"),
    ("ditch_length_m", "groft_lengden"),
    ("density_m_ha", "tetthet_m_ha"),
    ("depth_mean", "dybde"),
    ("width_mean", "bredde"),
    ("ditch_v_m3", "volum"),
    ("ditch_mean", "sannsynlighet"),
    ("model_disagreement_mean", "usikkerhet"),
    ("veg_cover_r1", "kronedekning"),
    ("veg_h50t_r1", "veg_hoyde_m"),
    ("near_ditch_share", "naer_groft_andel"),
    ("density_class", "tetthetsklasse"),
    ("roughness", "ruhet"),
]
KOM_ID = [
    ("kommunenummer", "kommunenummer"),
    ("kommunenavn", "kommunenavn"),
    ("fylkesnummer", "fylkesnummer"),
    ("fylkesnavn", "fylkesnavn"),
]
KOM_EACH = [
    ("area_ha", "areal_ha"),
    ("ditch_km", "groft_km"),
    ("density_m_ha", "tetthet_m_ha"),
    ("ditch_sure_km", "sikker_groft_km"),
    ("near_ditch_ha", "naer_groft_ha"),
    ("near_ditch_share", "naer_groft_andel"),
    ("depth_mean", "dybde"),
    ("width_mean", "bredde"),
    ("ditch_v_m3", "volum"),
    ("ditch_mean", "sannsynlighet"),
    ("model_disagreement_mean", "usikkerhet"),
    ("veg_cover_r1", "kronedekning"),
    ("veg_h50t_r1", "veg_hoyde_m"),
]
KOM_MYR = [
    ("ingen_grofter_ha_myr", "ingen_grofter_ha_myr"),
    ("lav_tetthet_ha_myr", "lav_tetthet_ha_myr"),
    ("middels_tetthet_ha_myr", "middels_tetthet_ha_myr"),
    ("hoy_tetthet_ha_myr", "hoy_tetthet_ha_myr"),
]
KOM_SKOG = [("organisk_area_ha_skog", "organisk_areal_ha_skog"), ("organisk_ditch_km_skog", "organisk_groft_km_skog")]
KOM_COLS = (
    [o for o, n in KOM_ID]
    + [f"{o}_myr" for o, n in KOM_EACH]
    + [o for o, n in KOM_MYR]
    + [f"{o}_skog" for o, n in KOM_EACH]
    + [o for o, n in KOM_SKOG]
)
KOM_NAMES = (
    [n for o, n in KOM_ID]
    + [f"{n}_myr" for o, n in KOM_EACH]
    + [n for o, n in KOM_MYR]
    + [f"{n}_skog" for o, n in KOM_EACH]
    + [n for o, n in KOM_SKOG]
)
STEP = 20000.0  # m; tiles of the grunnkart read


def read_tile(gk, tb):
    g = pyogrio.read_dataframe(
        gk,
        layer="grunnkartflate",
        columns=GK_KEEP + GK_CHECK,
        bbox=tb,
        where="arealdekkekode IN ('" + "','".join(INCLUDE) + "')",
    )
    if len(g):
        g["geometry"] = shapely.make_valid(g.geometry.values)
    return g


def match(item):
    gk, tb, pts = item
    g = read_tile(gk, tb)
    if g.empty:
        return pd.DataFrame(columns=["i"] + GK_KEEP + GK_CHECK)
    j = gpd.sjoin(pts, g, predicate="intersects", how="left")
    j = j[
        ~j.index.duplicated(keep="first")
    ]  # a point on a shared edge can hit two faces: keep the first, checked below
    return j.drop(columns=["geometry", "index_right"]).reset_index(names="i")


def _fill(n, c):
    r, gg, b = (int(c[k : k + 2], 16) for k in (1, 3, 5))
    return (
        f'<symbol type="fill" name="{n}" alpha="1" clip_to_extent="1" force_rhr="0"><layer class="SimpleFill" enabled="1" locked="0" pass="0"><Option type="Map">'
        f'<Option type="QString" name="color" value="{r},{gg},{b},255"/><Option type="QString" name="outline_color" value="120,120,120,255"/>'
        '<Option type="QString" name="outline_width" value="0.1"/><Option type="QString" name="outline_width_unit" value="MM"/><Option type="QString" name="style" value="solid"/>'
        "</Option></layer></symbol>"
    )


def qml(attr, classes):
    """Graduated style on attr (kommuner)."""
    ranges = "".join(
        f'<range lower="{lo}" upper="{hi}" symbol="{i}" label="{lab}" render="true"/>'
        for i, (lo, hi, c, lab) in enumerate(classes)
    )
    syms = "".join(_fill(str(i), c) for i, (lo, hi, c, lab) in enumerate(classes))
    return (
        "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n<qgis version=\"3.28.0\" styleCategories=\"Symbology\">"
        f'<renderer-v2 type="graduatedSymbol" attr="{attr}" graduatedMethod="GraduatedColor" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1">'
        f'<ranges>{ranges}</ranges><symbols>{syms}</symbols><source-symbol>{_fill("0", classes[2][2])}</source-symbol><mode name="manual"/>'
        '<labelformat format="%1 - %2" decimalplaces="0" trimtrailingzeroes="1"/></renderer-v2><layerGeometryType>2</layerGeometryType></qgis>\n'
    )


REDS_TETTHET = [
    (0, 25, "#fee5d9", "under 25 m/ha"),
    (25, 100, "#fcae91", "25–100 m/ha"),
    (100, 200, "#fb6a4a", "100–200 m/ha"),
    (200, 400, "#de2d26", "200–400 m/ha"),
    (400, 1e9, "#a50f15", "400 m/ha og mer"),
]
GREENS = [
    (lo, hi, c, lab)
    for (lo, hi, _, lab), c in zip(REDS_TETTHET, ("#edf8e9", "#bae4b3", "#74c476", "#31a354", "#006d2c"))
]


def qml_by_cover(attr):
    """Rule-based style (26.11.2026): myr in shades of red, skog in shades of green, same density classes; empty density (< 0.1 ha) in the lowest class."""

    def q(s):
        return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")

    rules, syms, n = [], [], 0
    for cover, label, ramp in (("myr", "Myr", REDS_TETTHET), ("skog", "Skog", GREENS)):
        kids = []
        for lo, hi, c, lab in ramp:
            f = (
                f'"{attr}" < {hi} OR "{attr}" IS NULL'
                if lo == 0
                else f'"{attr}" >= {lo}' + (f' AND "{attr}" < {hi}' if hi < 1e8 else "")
            )  # no density (< 0.1 ha) counts as lowest class
            kids.append(f'<rule key="{{{cover}{n}}}" filter="{q(f)}" symbol="{n}" label="{lab}"/>')
            syms.append(_fill(str(n), c))
            n += 1
        rules.append(
            f'<rule key="{{{cover}}}" filter="{q(chr(34) + "arealdekkeniva1" + chr(34) + " = " + repr(cover))}" label="{label}">{"".join(kids)}</rule>'
        )
    return (
        "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n<qgis version=\"3.28.0\" styleCategories=\"Symbology\">"
        '<renderer-v2 type="RuleRenderer" symbollevels="0" enableorderby="0" forceraster="0" referencescale="-1">'
        f'<rules key="{{root}}">{"".join(rules)}</rules><symbols>{"".join(syms)}</symbols></renderer-v2><layerGeometryType>2</layerGeometryType></qgis>\n'
    )


STYLES = {
    FLATER: (
        "flater",
        lambda: qml_by_cover("tetthet_m_ha"),
        "Flater farget etter grøftetetthet, myr i rødtoner og skog i grønntoner",
    ),
    KOMMUNER: ("kommuner", lambda: qml("tetthet_m_ha_myr", REDS_TETTHET), "Kommuner farget etter grøftetetthet i myr"),
}


def write_style(f):
    """Default style of the file's layer in layer_styles (inserted, or replaced if the layer has one)."""
    layer, style, desc = STYLES[os.path.basename(f)]
    upsert_styles(f, {layer: (style(), desc)})


def make_delivery_flater(agg, gk, outdir, workers, layer=None):
    """FLATER and KOMMUNER in `outdir` (they must not exist) from the aggregate `agg`; `gk`: the Grunnkart file."""
    agg, gk, outdir = str(agg), str(gk), str(outdir)
    os.makedirs(outdir, exist_ok=True)
    fl, ko = os.path.join(outdir, FLATER), os.path.join(outdir, KOMMUNER)
    assert not os.path.exists(fl) and not os.path.exists(ko), (fl, ko)
    layer = layer or next(n for n, _ in pyogrio.list_layers(agg) if n not in ("kommuner", "layer_styles"))
    a = pyogrio.read_dataframe(agg, layer=layer, fid_as_index=True, where=WITH_LINES).sort_index()
    logger.info(f"polygons with lines {len(a)} (layer {layer})")
    pts = gpd.GeoDataFrame(geometry=shapely.point_on_surface(a.geometry.values), index=a.index, crs=a.crs)
    key = (
        (np.floor(pts.geometry.x / STEP)).astype(int).astype(str)
        + "_"
        + (np.floor(pts.geometry.y / STEP)).astype(int).astype(str)
    )
    items = []
    for k, idx in pts.groupby(key).groups.items():
        p = pts.loc[idx]
        x0, y0 = (np.floor(p.geometry.x.min() / STEP)) * STEP, (np.floor(p.geometry.y.min() / STEP)) * STEP
        items.append((gk, (x0, y0, x0 + STEP, y0 + STEP), p))
    logger.info(f"tiles {len(items)}")
    res = []
    with cf.ProcessPoolExecutor(workers) as ex:
        for n, r in enumerate(ex.map(match, items), 1):
            res.append(r)
            if n % 100 == 0:
                logger.info(f"  {n}/{len(items)} tiles")
    m = pd.concat(res).set_index("i").reindex(a.index)
    miss = m["lokalid"].isna().sum()
    bad = (
        (m["arealdekkekode"] != a["arealdekkekode"])
        | (m["kommunenummer"] != a["kommunenummer"])
        | (m["grunnforhold"].fillna("") != a["grunnforhold"].fillna(""))
    ).sum()
    logger.info(f"matched {len(m) - miss}, not matched {miss}, code/kommune/grunnforhold different {bad}")
    assert miss == 0 and bad == 0
    out = m[GK_KEEP].copy()
    for o, n in OURS:
        out[n] = a[o].values
    out = gpd.GeoDataFrame(out, geometry=a.geometry.values, crs=a.crs)
    pyogrio.write_dataframe(out.reset_index(drop=True), fl, layer="flater", driver="GPKG", geometry_type="MultiPolygon")
    write_style(fl)
    k = pyogrio.read_dataframe(agg, layer="kommuner")
    kk = gpd.GeoDataFrame(k[KOM_COLS].set_axis(KOM_NAMES, axis=1), geometry=k.geometry.values, crs=k.crs)
    pyogrio.write_dataframe(kk, ko, layer="kommuner", driver="GPKG", geometry_type="MultiPolygon")
    write_style(ko)
    logger.info(f"written {fl} {ko}")


# ---------------------------------------------------------------- styling files and checksums
def export_styles(outdir):
    """styling/<layer>.qml: the default style of each delivered layer, as a file (the same text as in the GeoPackage)."""
    sd = Path(outdir) / "styling"
    sd.mkdir(parents=True, exist_ok=True)
    for f, lay in ((LINES_FILE, "grofter"), (LINES_FILE, "bekker"), (FLATER, "flater"), (KOMMUNER, "kommuner")):
        q = read_default_style(Path(outdir) / f, lay)
        assert q, f"no default style for {lay} in {f}"
        (sd / f"{lay}.qml").write_text(q, encoding="utf-8")


def sha256sums(folder, names):
    """SHA256SUMS.txt in `folder` for the given files (format of sha256sum, so `sha256sum -c SHA256SUMS.txt` checks them)."""
    lines = []
    for n in names:
        h = hashlib.sha256()
        with open(Path(folder) / n, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 24), b""):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {n}\n")
    (Path(folder) / "SHA256SUMS.txt").write_text("".join(lines), encoding="utf-8")


def run_delivery(cfg, workers=None):
    """The three delivered GeoPackages, styling/ and SHA256SUMS.txt in <out>/leveranse/grofter_norge_gpkg."""
    out = cfg.out
    d = out.delivery_gpkg
    d.mkdir(parents=True, exist_ok=True)
    lines = d / LINES_FILE
    if lines.exists():
        logger.info(f"delivery: {lines} exists, kept")
    else:
        make_delivery_lines(out.styled, lines)
    if (d / FLATER).exists() and (d / KOMMUNER).exists():
        logger.info(f"delivery: {d / FLATER} and {d / KOMMUNER} exist, kept")
    else:
        make_delivery_flater(out.aggregated, cfg.paths.grunnkart, d, workers or cfg.delivery.workers)
    export_styles(d)
    sha256sums(d, [LINES_FILE, FLATER, KOMMUNER])
    return d
