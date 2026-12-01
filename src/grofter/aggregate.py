"""Aggregate the ditch lines onto Grunnkart forest/mire polygons, kommuner and fylker.

For each forest/mire polygon (Grunnkart `grunnkartflate`, arealdekkekode in the include set: skog 31-35,
myr 60-65) it computes, from the ditch lines of the line step (type == "ditch" lines only; "stream" lines
are excluded from every summary below):
    - ditch_length_m    : total ditch length inside the polygon
    - density_m_ha      : ditch length per hectare (empty for polygons under MIN_DENSITY_AREA_HA: slivers
                          along a ditch otherwise give thousands of m/ha)
    - ditch_v_m3        : ditch volume inside the polygon (each line's volume_m3 split by its length share)
    - mound_v_m3        : spoil-mound volume inside the polygon (mound_volume_m3, split the same way)
    - mound_ditch_ratio : mound_v_m3 / ditch_v_m3, whether the spoil next to the ditches could refill them
                          (the mound volumes are experimental)
    - length-weighted means of the line attributes that are present: depth_mean, width_mean,
      mound_height_mean, ditch_mean (mean ditch probability), model_disagreement_mean and every veg_*
      column (veg_cover_r1, veg_h50t_r1 from grofter.vegetation). Missing line values are left out of the mean, and a polygon without
      ditches gets an empty value (not 0).
    - low_conf_share    : share of the ditch length with ditch_mean < LOW_CONF (0.5); in the validation
                          about half of that length was not a ditch
    - density_sure_m_ha : like density_m_ha, but only ditch lines with ditch_mean >= LOW_CONF (validation
                          precision about 0.9 instead of about 0.5 below it)
    - near_ditch_share  : share of the polygon within NEAR_DITCH_M (25 m) of those ditch lines. The water table
                          rose out to 12.7-24.8 m from filled ditches on three raised bogs (NINA Report 2443, p. 25)
    - density_class     : mire polygons (60-65) only, from density_sure_m_ha: «ingen påviste grøfter» (no such
                          lines), «lav grøftetetthet», «middels grøftetetthet», «høy grøftetetthet» (DENSITY_LIMITS;
                          the top limit is Gram 2002's 40-50 m per dekar for effective drainage, the lower one a
                          judgement call). The classes describe the ditch density in the map only, not the effect on
                          the vegetation
and, from the 1 m DTM:
    - roughness         : std of the detrended DTM (elevation minus a Gaussian trend), a slope-independent
                          micro-roughness of the surface. DTM values outside DTM_RANGE are treated as nodata
                          (the 2023 filled 1 m DTM has cells down to -3.3 million m)
The polygons keep the Grunnkart `grunnforhold`: forest on «organiskeJordlag» (organic layer thicker than 30 cm) is
probably former mire, and the summaries give its area and ditch length separately. They also keep `kommunenummer`
(every face lies in one kommune). Their sums per kommune go into
the layer `kommuner` of the same GeoPackage, and the sums per fylke (last row: Norge) into <output>_fylker.csv for
the table in the report, for myr and skog separately (see admin_summary). A line that runs through both is split
at the polygon border.

Memory-safe at any scale: the AOI is a vector polygon, the Grunnkart code filter is pushed into the read,
the ditch lines are read and intersected tile by tile (each line piece is clipped to its tile, so it is
counted once), and roughness is streamed from the DTM in large tiles. Tiles run in parallel (aggregate.workers).
"""

import concurrent.futures as cf
import os
import time
from contextlib import contextmanager
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio as rio
import shapely
from loguru import logger
from rasterio.features import rasterize
from rasterio.windows import Window
from scipy.ndimage import gaussian_filter
from shapely import STRtree, get_parts, make_valid, unary_union, wkb
from shapely.geometry import box
from tqdm import tqdm

# Fixed analysis parameters (not paths -- edit here if the methodology changes).
GRUNNKART_LAYER = "grunnkartflate"
CODE_FIELD = "arealdekkekode"
KOMMUNE_FIELD = "kommunenummer"
GROUND_FIELD = "grunnforhold"
ORGANIC = "organiskeJordlag"  # in forest: organic layer thicker than 30 cm (AR5), so probably former mire
MI_COLUMN = "model_disagreement_mean"  # from skeletonize.py; high = ensemble models disagree
INCLUDE_CODES = (31, 32, 33, 34, 35, 60, 61, 62, 63, 64, 65)  # skog + myr
ROUGHNESS_DETREND_M = 20.0  # gaussian sigma removing regional relief before measuring roughness
GRUNNKART_TILE_M = 20000.0  # bbox tile size for the parallel Grunnkart read and the line aggregation
MIN_DENSITY_AREA_HA = 0.1  # no density for smaller polygons (slivers)
LOW_CONF = 0.5  # ditch_mean below this: about half of the length is not a ditch (validation 2026)
DTM_RANGE = (-50.0, 2600.0)  # plausible elevations in Norway; anything else is a DTM artefact
MEAN_COLS = ["depth_mean", "width_mean", "mound_height_mean", "ditch_mean", MI_COLUMN]  # + veg_* if present
SUM_COLS = {"ditch_v_m3": "volume_m3", "mound_v_m3": "mound_volume_m3"}
NEAR_DITCH_M = 25.0  # m on each side of a ditch line (NINA Report 2443, p. 25)
DENSITY_LIMITS = (100.0, 400.0)  # m/ha of sure ditch lines: below 100 lav, 100-400 middels, from 400 høy
MIRE_CODES = (60, 61, 62, 63, 64, 65)
DENSITY_CLASSES = {
    "ingen påviste grøfter": "ingen_grofter_ha",
    "lav grøftetetthet": "lav_tetthet_ha",
    "middels grøftetetthet": "middels_tetthet_ha",
    "høy grøftetetthet": "hoy_tetthet_ha",
}


@contextmanager
def organize_polygons_ccw():
    """Grunnkart has many-part lake/built-up faces; full polygon organization is ~4x slower than trusting the geonorge
    ring convention (holes CCW). Set for the reads of this step only (inherited by its worker processes), as in 2026."""
    old = os.environ.get("OGR_ORGANIZE_POLYGONS")
    os.environ.setdefault("OGR_ORGANIZE_POLYGONS", "ONLY_CCW")
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("OGR_ORGANIZE_POLYGONS", None)
        else:
            os.environ["OGR_ORGANIZE_POLYGONS"] = old


def load_aoi(aoi_path, crs):
    """AOI extent as (geom, bounds) in `crs`. Vector -> dissolved polygon; raster -> (None, bounds)."""
    p = str(aoi_path)
    if p.lower().endswith((".tif", ".tiff", ".vrt")):
        with rio.open(p) as a:
            return None, tuple(a.bounds)
    geom = make_valid(gpd.read_file(p).to_crs(crs).union_all())
    if geom.geom_type not in ("Polygon", "MultiPolygon"):  # dissolve slivers -> GeometryCollection
        geom = unary_union([g for g in get_parts(geom) if g.geom_type in ("Polygon", "MultiPolygon")])
    return geom, tuple(geom.bounds)


def _grunnkart_tiles(bounds, aoi_geom, step):
    """Non-overlapping bbox tiles covering the AOI (skipping those outside the polygon)."""
    left, bottom, right, top = bounds
    tiles, y = [], bottom
    while y < top:
        x = left
        while x < right:
            tb = (x, y, min(x + step, right), min(y + step, top))
            if aoi_geom is None or box(*tb).intersects(aoi_geom):
                tiles.append(tb)
            x += step
        y += step
    return tiles


_AOI = {}


def _init_grunnkart(aoi_geom):
    _AOI["geom"] = aoi_geom


def _polygonal(geoms):
    """Only the polygon parts of each geometry (make_valid and clipping can also leave lines and points)."""
    geoms = np.array(geoms, dtype=object)
    for i in np.nonzero(~np.isin(shapely.get_type_id(geoms), (3, 6)))[0]:
        parts = [q for q in get_parts(get_parts(geoms[i])) if q.geom_type == "Polygon"] if geoms[i] is not None else []
        geoms[i] = unary_union(parts) if parts else None
    return geoms


def _read_grunnkart_tile(item):
    """Forest/mire faces in one bbox tile, clipped to the AOI, fid as index (for cross-tile dedup)."""
    grunnkart_file, tb = item
    g = gpd.read_file(
        grunnkart_file,
        layer=GRUNNKART_LAYER,
        columns=[CODE_FIELD, KOMMUNE_FIELD, GROUND_FIELD],
        bbox=tb,
        fid_as_index=True,
    )
    g = g[g[CODE_FIELD].astype(str).isin({str(c) for c in INCLUDE_CODES})]
    if g.empty:
        return g
    geoms = _polygonal(shapely.make_valid(g.geometry.values))  # Grunnkart has self-inconsistent faces
    # only the faces on the AOI border are cut: cutting all faces of the country takes hours
    aoi = _AOI["geom"].intersection(box(*g.total_bounds).buffer(1.0))
    shapely.prepare(aoi)
    border = ~shapely.contains_properly(aoi, geoms) & ~shapely.is_missing(geoms)
    if border.any():
        geoms[border] = _polygonal(shapely.intersection(geoms[border], aoi))
    return g.set_geometry(gpd.GeoSeries(geoms, index=g.index, crs=g.crs))


def load_polygons(grunnkart_file, aoi_geom, bounds, crs, workers):
    """Grunnkart forest/mire faces clipped to the AOI, with poly_id and area_ha.

    The full layer is 18 M faces; reading the AOI bbox in parallel tiles (each face filtered
    to the include codes in-process) keeps it tractable. A face straddling a tile border is
    returned by both tiles, so duplicates are dropped on the fid index.
    """
    _init_grunnkart(aoi_geom if aoi_geom is not None else box(*bounds))
    tiles = [(grunnkart_file, tb) for tb in _grunnkart_tiles(bounds, aoi_geom, GRUNNKART_TILE_M)]
    parts = []
    if workers > 1:
        with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_grunnkart, initargs=(_AOI["geom"],)) as ex:
            for g in tqdm(ex.map(_read_grunnkart_tile, tiles), total=len(tiles), desc="Grunnkart"):
                if len(g):
                    parts.append(g)
    else:
        for it in tqdm(tiles, desc="Grunnkart"):
            g = _read_grunnkart_tile(it)
            if len(g):
                parts.append(g)

    g = (
        pd.concat(parts)
        if parts
        else gpd.GeoDataFrame(columns=[CODE_FIELD, KOMMUNE_FIELD, GROUND_FIELD, "geometry"], crs=crs)
    )
    g = gpd.GeoDataFrame(g[~g.index.duplicated()], geometry="geometry", crs=crs)
    g = g[~g.geometry.is_empty & g.geometry.notna()].reset_index(drop=True)
    g["poly_id"] = np.arange(len(g))
    g["area_ha"] = g.geometry.area / 1e4
    logger.info(f"{len(g)} forest/mire polygons in AOI")
    return g


def _line_tile(item):
    """Partial per-polygon sums for the ditch line pieces inside one tile."""
    skeleton_file, tb, cols, ids, wkbs = item
    z = NEAR_DITCH_M
    # read NEAR_DITCH_M wider: lines just outside the tile still put near-ditch area inside it
    lines = pyogrio.read_dataframe(
        skeleton_file, bbox=(tb[0] - z, tb[1] - z, tb[2] + z, tb[3] + z), where="type = 'ditch'", columns=cols
    )
    if lines.empty:
        return None
    full_len = lines["ditch_length"].where(lines["ditch_length"] > 0, shapely.length(lines.geometry.values))
    geoms = shapely.clip_by_rect(lines.geometry.values, *tb)  # each piece belongs to exactly one tile
    polys = shapely.from_wkb(wkbs)
    zone = None
    if "ditch_mean" in cols:
        sure = lines["ditch_mean"].values >= LOW_CONF
        if sure.any():
            near = shapely.clip_by_rect(lines.geometry.values[sure], tb[0] - z, tb[1] - z, tb[2] + z, tb[3] + z)
            zone = shapely.clip_by_rect(shapely.union_all(shapely.buffer(near, z)), *tb)  # zone counted once per tile
    li, pj = STRtree(polys).query(geoms, predicate="intersects")
    if len(li) == 0:
        return None
    ln = shapely.length(shapely.intersection(geoms[li], polys[pj]))
    ok = ln > 0
    li, pj, ln = li[ok], pj[ok], ln[ok]
    d = pd.DataFrame({"poly_id": np.asarray(ids)[pj], "L": ln})
    frac = ln / full_len.values[li]
    for out_col, src in SUM_COLS.items():
        d[out_col] = lines[src].values[li] * frac
    for c in cols:
        if c in MEAN_COLS or c.startswith("veg_"):
            v = lines[c].values[li].astype(float)
            has = np.isfinite(v)
            d[f"sw_{c}"] = np.where(has, ln * v, 0.0)
            d[f"w_{c}"] = np.where(has, ln, 0.0)
    if "ditch_mean" in cols:
        d["L_low"] = np.where(lines["ditch_mean"].values[li] < LOW_CONF, ln, 0.0)
        d["L_sure"] = ln - d["L_low"].values
    d = d.groupby("poly_id").sum()
    if zone is not None and not zone.is_empty:
        k = STRtree(polys).query(zone, predicate="intersects")
        if len(k):
            a = pd.Series(shapely.area(shapely.intersection(polys[k], zone)), index=np.asarray(ids)[k])
            d = d.join(a.groupby(level=0).sum().rename("A_near"), how="outer")
    return d


def aggregate_lines(skeleton_file, polys, aoi_geom, bounds, workers):
    """Length, volumes and length-weighted means per polygon, from the ditch lines, tile by tile.

    Restricted to `type == "ditch"` lines. Volumes are prorated from each line's total `volume_m3` /
    `mound_volume_m3` by the share of the line's length (`ditch_length`) that falls in the polygon, so a
    line straddling several polygons splits its volume instead of being double-counted. Means skip missing
    line values (e.g. values set to null by a quality rule).
    """
    info = pyogrio.read_info(skeleton_file)
    fields = list(info["fields"])
    numeric = {f for f, dt in zip(info["fields"], info["dtypes"]) if dt.startswith(("float", "int"))}
    cols = [
        "ditch_length",
        *SUM_COLS.values(),
        *[c for c in fields if c in MEAN_COLS or (c.startswith("veg_") and c in numeric)],
    ]
    cols = list(dict.fromkeys(c for c in cols if c in fields))
    geoms = polys.geometry.values
    tree = STRtree(geoms)
    items = []
    for tb in _grunnkart_tiles(bounds, aoi_geom, GRUNNKART_TILE_M):
        qi = tree.query(box(*tb), predicate="intersects")
        if len(qi):
            items.append((skeleton_file, tb, cols, polys["poly_id"].to_numpy()[qi], shapely.to_wkb(geoms[qi])))
    if workers > 1:
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(tqdm(ex.map(_line_tile, items), total=len(items), desc="Ditch lines"))
    else:
        parts = [_line_tile(it) for it in tqdm(items, desc="Ditch lines")]
    parts = [p for p in parts if p is not None]
    if not parts:
        return pd.DataFrame(columns=["ditch_length_m"])
    s = pd.concat(parts).groupby(level=0).sum()
    out = pd.DataFrame({"ditch_length_m": s["L"]})
    for out_col in SUM_COLS:
        out[out_col] = s[out_col]
    for c in [c[3:] for c in s.columns if c.startswith("sw_")]:
        out[c] = s[f"sw_{c}"] / s[f"w_{c}"].replace(0, np.nan)
    if "L_low" in s:
        out["low_conf_share"] = s["L_low"] / s["L"].replace(0, np.nan)
        out["L_sure"] = s["L_sure"]
    if "A_near" in s:
        out["A_near"] = s["A_near"]
    return out


# --- Tiled streaming roughness (CIFS-friendly: large block reads, each DTM byte read once) ---
# The DTM is a 1.1 TB CIFS-hosted raster, so per-polygon windowed reads (millions of tiny
# requests) are infeasible. Instead we stream it in big square tiles, detrend each tile, and
# accumulate per-polygon sum/sumsq/count. Tiles are read with an `ov` overlap so the gaussian
# trend is correct near tile borders, but only the non-overlap core is accumulated (no double
# counting). Tiles with no forest/mire polygon are skipped entirely (never read).
DTM_TILE_PX = 4096
_SRC = {}


def _init_worker(dtm_file):
    _SRC["dtm"] = rio.open(dtm_file)


def _zonal_tile(item):
    """Per-polygon (sum, sumsq, count) of the detrended DTM over one tile's core region."""
    ec0, er0, ew, eh, cc, cr, cw, ch, ids, wkbs = item
    src = _SRC["dtm"]
    res = src.res[0]
    win = Window(ec0, er0, ew, eh)
    dtm = src.read(1, window=win).astype(np.float32)
    transform = src.window_transform(win)

    valid = np.isfinite(dtm) & (dtm > DTM_RANGE[0]) & (dtm < DTM_RANGE[1])  # also drops DTM artefacts
    if src.nodata is not None:
        valid &= dtm != src.nodata
    if not valid.any():
        return []

    # Gaussian trend on hole-filled data, then residual; overlap margins keep borders unbiased.
    filled = np.where(valid, dtm, float(dtm[valid].mean()))
    resid = (filled - gaussian_filter(filled, sigma=ROUGHNESS_DETREND_M / res)).astype(np.float64)

    labels = rasterize(
        ((wkb.loads(b), i + 1) for i, b in enumerate(wkbs)),
        out_shape=dtm.shape,
        transform=transform,
        fill=0,
        dtype="int32",
    )
    core = np.zeros(dtm.shape, bool)
    core[cr : cr + ch, cc : cc + cw] = True  # accumulate only this tile's own (non-overlap) area
    sel = (labels > 0) & valid & core
    if not sel.any():
        return []
    idx = labels[sel] - 1
    r = resid[sel]
    n = len(ids)
    s = np.bincount(idx, weights=r, minlength=n)
    s2 = np.bincount(idx, weights=r * r, minlength=n)
    c = np.bincount(idx, minlength=n)
    return [(int(ids[k]), float(s[k]), float(s2[k]), int(c[k])) for k in np.nonzero(c)[0]]


def dtm_zonal(dtm_file, polys, workers):
    """Per-polygon roughness (std of detrended DTM), streamed tile by tile."""
    geoms = list(polys.geometry.values)
    tree = STRtree(geoms)
    with rio.open(dtm_file) as src:
        st, W, H, res = src.transform, src.width, src.height, src.res[0]
        ov = int(np.ceil(3.0 * ROUGHNESS_DETREND_M / res))
        aw = rio.windows.from_bounds(*polys.total_bounds, transform=st).round_offsets().round_lengths()
        aw = aw.intersection(Window(0, 0, W, H))
        col0, row0, ncol, nrow = int(aw.col_off), int(aw.row_off), int(aw.width), int(aw.height)

        tiles = []
        for r in range(row0, row0 + nrow, DTM_TILE_PX):
            for c in range(col0, col0 + ncol, DTM_TILE_PX):
                ch, cw = min(DTM_TILE_PX, row0 + nrow - r), min(DTM_TILE_PX, col0 + ncol - c)
                qi = tree.query(box(*rio.windows.bounds(Window(c, r, cw, ch), st)), predicate="intersects")
                if len(qi) == 0:
                    continue
                ec0, er0 = max(0, c - ov), max(0, r - ov)
                ec1, er1 = min(W, c + cw + ov), min(H, r + ch + ov)
                tiles.append(
                    (
                        ec0,
                        er0,
                        ec1 - ec0,
                        er1 - er0,
                        c - ec0,
                        r - er0,
                        cw,
                        ch,
                        polys["poly_id"].to_numpy()[qi],
                        [geoms[i].wkb for i in qi],
                    )
                )

    n = len(polys)
    S, S2, C = np.zeros(n), np.zeros(n), np.zeros(n)
    if workers > 1:
        with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(dtm_file,)) as ex:
            parts = tqdm(ex.map(_zonal_tile, tiles), total=len(tiles), desc="DTM roughness")
            results = list(parts)
    else:
        _init_worker(dtm_file)
        results = [_zonal_tile(t) for t in tqdm(tiles, desc="DTM roughness")]

    for part in results:
        for pid, s, s2, c in part:
            S[pid] += s
            S2[pid] += s2
            C[pid] += c
    mean = S / np.maximum(C, 1)
    rough = np.sqrt(np.maximum(S2 / np.maximum(C, 1) - mean**2, 0.0))
    rough[C < 2] = np.nan
    return pd.DataFrame({"roughness": rough, "n_px": C}, index=polys["poly_id"].values)


def admin_summary(polys, key):
    """Sums of the polygon table per `key` (a Series aligned with polys), for myr and skog side by side.

    Per land cover (suffix _myr / _skog): area_ha, ditch_km, density_m_ha, ditch_sure_km (lines with ditch_mean
    >= LOW_CONF), near_ditch_ha and near_ditch_share (NEAR_DITCH_M zone), ditch_v_m3, mound_v_m3 and the
    length-weighted means. For myr also the area per density class (polygons under MIN_DENSITY_AREA_HA have none),
    for skog also the area and ditch length on organic soil (organisk_*).
    """
    code = pd.to_numeric(polys[CODE_FIELD], errors="coerce")
    means = [c for c in MEAN_COLS if c in polys] + sorted(c for c in polys if c.startswith("veg_"))
    parts = []
    for lc, sel in (("myr", code.isin(MIRE_CODES)), ("skog", code.between(31, 35))):
        p, k = polys[sel], key[sel]
        L = p["ditch_length_m"]
        d = pd.DataFrame(
            {
                "area_ha": p["area_ha"],
                "ditch_km": L / 1000,
                "ditch_v_m3": p["ditch_v_m3"],
                "mound_v_m3": p["mound_v_m3"],
            },
            index=p.index,
        )
        if "L_sure" in p:
            d["ditch_sure_km"] = p["L_sure"].fillna(0.0) / 1000
            d["near_ditch_ha"] = p["near_ditch_share"] * p["area_ha"]
            if lc == "myr":
                for cls, col in DENSITY_CLASSES.items():
                    d[col] = p["area_ha"].where(p["density_class"] == cls, 0.0)
        if lc == "skog":
            organic = p[GROUND_FIELD] == ORGANIC
            d["organisk_area_ha"], d["organisk_ditch_km"] = (
                p["area_ha"].where(organic, 0.0),
                (L / 1000).where(organic, 0.0),
            )
        w = {}
        for c in means:
            has = p[c].notna()
            d[f"sw_{c}"], d[f"w_{c}"] = (L * p[c]).where(has, 0.0), L.where(has, 0.0)
        d = d.groupby(k).sum()
        w = pd.DataFrame(index=d.index)
        w["area_ha"], w["ditch_km"] = d["area_ha"], d["ditch_km"]
        w["density_m_ha"] = d["ditch_km"] * 1000 / d["area_ha"]
        if "ditch_sure_km" in d:
            w["ditch_sure_km"], w["near_ditch_ha"] = d["ditch_sure_km"], d["near_ditch_ha"]
            w["near_ditch_share"] = d["near_ditch_ha"] / d["area_ha"]
        for c in means:
            w[c] = d[f"sw_{c}"] / d[f"w_{c}"].replace(0, np.nan)
        w["ditch_v_m3"], w["mound_v_m3"] = d["ditch_v_m3"], d["mound_v_m3"]
        for col in (*DENSITY_CLASSES.values(), "organisk_area_ha", "organisk_ditch_km"):
            if col in d:
                w[col] = d[col]
        parts.append(w.add_suffix(f"_{lc}"))
    return pd.concat(parts, axis=1)


def write_admin_summaries(polys, output_file, kommune_file, fylke_file):
    """Layer `kommuner` in the output GeoPackage, and <output>_fylker.csv with the fylker and Norge."""
    kommune = polys[KOMMUNE_FIELD].astype(str).str.zfill(4)
    k = gpd.read_file(kommune_file, layer="kommune")[["kommunenummer", "kommunenavn", "geometry"]]
    f = pyogrio.read_dataframe(fylke_file, layer="fylke", read_geometry=False)[["fylkesnummer", "fylkesnavn"]]
    k["kommunenummer"], f["fylkesnummer"] = k["kommunenummer"].astype(str), f["fylkesnummer"].astype(str)
    missing = sorted(set(kommune) - set(k["kommunenummer"]))
    if missing:
        logger.warning(f"kommunenummer not in {Path(kommune_file).name}, so not in `kommuner`: {missing}")

    def num(d):
        return d.select_dtypes("number").columns

    k["fylkesnummer"] = k["kommunenummer"].str[:2]
    t = k.merge(f, on="fylkesnummer", how="left").merge(
        admin_summary(polys, kommune), left_on="kommunenummer", right_index=True, how="left"
    )
    t[num(t)] = t[num(t)].round(3)
    t = t.sort_values("kommunenummer")[[c for c in t if c != "geometry"] + ["geometry"]]
    t.to_file(output_file, layer="kommuner", driver="GPKG")

    t = f.sort_values("fylkesnummer").merge(
        admin_summary(polys, kommune.str[:2]), left_on="fylkesnummer", right_index=True, how="outer"
    )
    land = admin_summary(polys, pd.Series("Norge", index=polys.index)).rename_axis("fylkesnavn").reset_index()
    t = pd.concat([t, land], ignore_index=True)
    t[num(t)] = t[num(t)].round(3)
    t.to_csv(Path(output_file).with_name(Path(output_file).stem + "_fylker.csv"), index=False)


def aggregate(skeleton_file, aoi_path, dtm_file, grunnkart_file, output_file, workers, kommune_file, fylke_file):
    """Polygons with their ditch summaries in `output_file`, its layer `kommuner`, and <output>_fylker.csv."""
    with organize_polygons_ccw():
        _aggregate(
            str(skeleton_file),
            aoi_path,
            str(dtm_file),
            str(grunnkart_file),
            str(output_file),
            workers,
            str(kommune_file),
            str(fylke_file),
        )


def density_class(density_sure, mire):
    """Density class of each polygon from its density of sure ditch lines (m/ha); empty where `mire` is False."""
    dens = density_sure
    names = list(DENSITY_CLASSES)
    cls = np.select([dens <= 0, dens < DENSITY_LIMITS[0], dens < DENSITY_LIMITS[1]], names[:3], names[3])
    return pd.Series(cls, index=dens.index).where(mire)


def _aggregate(skeleton_file, aoi_path, dtm_file, grunnkart_file, output_file, workers, kommune_file, fylke_file):
    t0 = time.time()
    crs = pyogrio.read_info(grunnkart_file, layer=GRUNNKART_LAYER)["crs"]  # working CRS from the data

    aoi_geom, bounds = load_aoi(aoi_path, crs)
    logger.info(f"AOI {tuple(round(b) for b in bounds)} [{crs}]")

    polys = load_polygons(grunnkart_file, aoi_geom, bounds, crs, workers)

    logger.info("Aggregating ditch vectors...")
    lines_agg = aggregate_lines(skeleton_file, polys, aoi_geom, bounds, workers)
    logger.info("Computing DTM roughness...")
    dtm_agg = dtm_zonal(dtm_file, polys, workers)

    out = polys.set_index("poly_id").join(lines_agg).join(dtm_agg)
    for col in ("ditch_length_m", *SUM_COLS):  # amounts: 0 where there are no ditches
        out[col] = out[col].fillna(0.0) if col in out else 0.0
    out["density_m_ha"] = (out["ditch_length_m"] / out["area_ha"]).where(out["area_ha"] >= MIN_DENSITY_AREA_HA)
    out["mound_ditch_ratio"] = out["mound_v_m3"] / out["ditch_v_m3"].replace(0, np.nan)
    if "L_sure" in out:
        big = out["area_ha"] >= MIN_DENSITY_AREA_HA
        out["density_sure_m_ha"] = (out["L_sure"].fillna(0.0) / out["area_ha"]).where(big)
        out["near_ditch_share"] = (out.get("A_near", 0.0) / (out["area_ha"] * 1e4)).fillna(0.0).clip(0, 1)
        mire = pd.to_numeric(out[CODE_FIELD], errors="coerce").isin(MIRE_CODES) & big
        out["density_class"] = density_class(out["density_sure_m_ha"], mire)
    # means (depth, width, ...) stay empty where there are no ditches: 0 would read as a measured value

    out = gpd.GeoDataFrame(out.reset_index(drop=True), geometry="geometry", crs=polys.crs)
    means = [c for c in MEAN_COLS if c in out] + sorted(c for c in out if c.startswith("veg_"))
    admin_in = pd.DataFrame(out.drop(columns="geometry"))  # unrounded, with L_sure
    cols = [
        CODE_FIELD,
        GROUND_FIELD,
        KOMMUNE_FIELD,
        "area_ha",
        "ditch_length_m",
        "density_m_ha",
        *means,
        "low_conf_share",
        "density_sure_m_ha",
        "near_ditch_share",
        "density_class",
        "ditch_v_m3",
        "mound_v_m3",
        "mound_ditch_ratio",
        "roughness",
        "geometry",
    ]
    out = out[[c for c in cols if c in out]]
    for c in out.select_dtypes("float64").columns:
        out[c] = out[c].round(3).astype("float32")

    logger.info(f"Writing {len(out)} polygons to {output_file}...")
    out.to_file(output_file, driver="GPKG")
    try:  # the polygons are finished: never lose them for the summaries
        write_admin_summaries(admin_in, output_file, kommune_file, fylke_file)
    except Exception as e:
        logger.warning(f"kommune/fylke summaries not written: {e!r}")
    logger.info(f"Total: {time.time() - t0:.1f}s  |  {output_file}")
