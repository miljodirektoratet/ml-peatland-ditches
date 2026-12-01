"""Vegetation along the ditch lines, from the canopy height model (CHM), for restoration screening. Ditch lines only.

    veg_cover_r1  canopy cover: share of the usable CHM pixels in the near ring with CHM >= VEG_TREE_M
    veg_h50t_r1   median CHM of those tree pixels (m); empty with fewer than VEG_MIN_TREE_PX tree pixels

Near ring: from the ditch edge (width_mean / 2 from the centreline) out to VEG_NEAR_M; each pixel belongs to its
nearest ditch line. Unusable: CHM nodata, flags bit 1 (DSM nodata: CHM set to 0) and bit 4 (DTM nodata), CHM > max.
Where two lines are equally near a ring pixel or cross the same pixel, their order in the file decides, so the values of
a few lines depend on the line order (a run over a smaller area can differ slightly for some lines).
"""

import concurrent.futures as cf
import os
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import rasterio as rio
import shapely
from loguru import logger
from rasterio.features import rasterize
from scipy.ndimage import distance_transform_edt
from tqdm import tqdm

VEG_NEAR_M = 5.0  # m; outer edge of the near ring, measured from the ditch edge (was 10 m until 24.11.2026)
VEG_TREE_M = 2.0  # m; CHM at or above this is tree canopy (below: field layer, shrubs, DSM-DTM noise on mires)
VEG_MAX_CHM_M = 50.0  # m; higher CHM values are artefacts (national maximum 582 m)
VEG_MIN_TREE_PX = 10  # tree pixels needed for a median tree height
VEG_CELL_M = 1024.0  # m; work unit: each ditch line is measured in the cell holding its bbox centre
VEG_PAD_M = 30.0  # m; > 2 x the ring reach, so every line that could claim a ring pixel is in the window

_SRC = {}  # per-worker open rasters


def _init_veg_worker(chm_file, flags_file):
    _SRC["chm"] = rio.open(chm_file)
    _SRC["chm_flags"] = rio.open(flags_file)


def _veg_cell(args):
    """veg_cover_r1 and veg_h50t_r1 for the ditch lines whose bbox centre lies in one VEG_CELL_M cell."""
    gpkg, layer, i, j = args
    x0, y0 = i * VEG_CELL_M, j * VEG_CELL_M
    x1, y1 = x0 + VEG_CELL_M, y0 + VEG_CELL_M
    out = pd.DataFrame(
        {"fid": np.array([], np.int64), "veg_cover_r1": np.array([], float), "veg_h50t_r1": np.array([], float)}
    )
    wb = (x0 - VEG_PAD_M, y0 - VEG_PAD_M, x1 + VEG_PAD_M, y1 + VEG_PAD_M)
    lines = pyogrio.read_dataframe(
        gpkg, layer=layer, bbox=wb, where="type = 'ditch'", columns=["width_mean"], fid_as_index=True
    )
    if lines.empty:
        return out
    b = lines.geometry.bounds
    cx, cy = (b.minx + b.maxx).values / 2, (b.miny + b.maxy).values / 2
    own = (cx >= x0) & (cx < x1) & (cy >= y0) & (cy < y1)
    if not own.any():
        return out
    chm_src, flags_src = _SRC["chm"], _SRC["chm_flags"]
    win = rio.windows.from_bounds(*wb, transform=chm_src.transform).round_offsets().round_lengths()
    nod = chm_src.nodata
    chm = chm_src.read(1, window=win, boundless=True, fill_value=nod if nod is not None else np.nan)
    flags = flags_src.read(1, window=win, boundless=True, fill_value=1)
    valid = np.isfinite(chm) & (chm >= 0) & (chm <= VEG_MAX_CHM_M) & ((flags & 5) == 0)
    if nod is not None:
        valid &= chm != nod
    n = len(lines)
    ids = rasterize(
        ((g, k + 1) for k, g in enumerate(lines.geometry.values)),
        out_shape=chm.shape,
        transform=chm_src.window_transform(win),
        fill=0,
        dtype="int32",
        all_touched=True,
    )
    dist, (iy, ix) = distance_transform_edt(ids == 0, return_indices=True)
    near = ids[iy, ix]  # nearest ditch line, 1-based
    beyond = dist - np.concatenate([[0.0], lines["width_mean"].fillna(0).values / 2])[near]
    ring = (beyond > 0) & (beyond <= VEG_NEAR_M) & valid
    line, h = near[ring] - 1, chm[ring]
    tree = h >= VEG_TREE_M
    n_valid = np.bincount(line, minlength=n)
    n_tree = np.bincount(line[tree], minlength=n)
    cover = np.full(n, np.nan)
    cover[n_valid > 0] = n_tree[n_valid > 0] / n_valid[n_valid > 0]
    h50t = np.full(n, np.nan)
    if tree.any():
        t = pd.DataFrame({"l": line[tree], "h": h[tree]}).groupby("l").h.agg(["median", "size"])
        t = t[t["size"] >= VEG_MIN_TREE_PX]
        h50t[t.index.values] = t["median"].values
    return pd.DataFrame(
        {"fid": lines.index.values[own].astype(np.int64), "veg_cover_r1": cover[own], "veg_h50t_r1": h50t[own]}
    )


def _gpkg_sql_functions(con):
    """The GeoPackage functions GDAL's R-tree triggers call (plain sqlite3 lacks them; an attribute-only UPDATE
    never runs them, but SQLite needs them to compile the triggers)."""

    def geom(blob):
        if blob is None:
            return None
        flags = blob[3]
        if flags & 0x10:
            return None  # empty-geometry flag
        return shapely.from_wkb(bytes(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7] :]))

    def bound(i):
        return lambda b: None if (g := geom(b)) is None else float(g.bounds[i])

    con.create_function("ST_IsEmpty", 1, lambda b: 1 if geom(b) is None or geom(b).is_empty else 0, deterministic=True)
    for name, i in (("ST_MinX", 0), ("ST_MinY", 1), ("ST_MaxX", 2), ("ST_MaxY", 3)):
        con.create_function(name, 1, bound(i), deterministic=True)


def add_vegetation(gpkg, spool, workers, chm_file, flags_file):
    """Add veg_cover_r1 and veg_h50t_r1 (NULL for streams) to a finished GeoPackage. Resumable from spool/veg."""
    gpkg = str(gpkg)
    layer = pyogrio.list_layers(gpkg)[0][0]
    b = pyogrio.read_dataframe(gpkg, layer=layer, where="type = 'ditch'", columns=[]).geometry.bounds
    cells = np.unique(
        np.c_[
            np.floor((b.minx + b.maxx).values / 2 / VEG_CELL_M), np.floor((b.miny + b.maxy).values / 2 / VEG_CELL_M)
        ].astype(np.int64),
        axis=0,
    )
    cells = cells[np.lexsort((cells[:, 0], -cells[:, 1]))]  # row by row: neighbours share CHM blocks
    del b
    veg_dir = Path(spool) / "veg"
    veg_dir.mkdir(parents=True, exist_ok=True)
    chunks = [cells[k : k + 1000] for k in range(0, len(cells), 1000)]
    todo = [k for k in range(len(chunks)) if not (veg_dir / f"{k}.parquet").exists()]
    logger.info(
        f"Vegetation: {len(cells)} cells of {VEG_CELL_M:.0f} m with ditch lines, {len(todo)} of {len(chunks)} chunks to do"
    )
    with cf.ProcessPoolExecutor(
        max_workers=workers, initializer=_init_veg_worker, initargs=(str(chm_file), str(flags_file))
    ) as ex:
        for k in tqdm(todo, desc="Vegetation", mininterval=30):
            res = list(ex.map(_veg_cell, [(gpkg, layer, int(i), int(j)) for i, j in chunks[k]], chunksize=4))
            tmp = veg_dir / f"{k}.tmp"
            pd.concat(res, ignore_index=True).to_parquet(tmp)
            os.replace(tmp, veg_dir / f"{k}.parquet")
    v = pd.concat([pd.read_parquet(p) for p in sorted(veg_dir.glob("*.parquet"))], ignore_index=True)
    assert v.fid.is_unique, "a ditch line was measured in two cells"
    rows = [
        (None if np.isnan(c) else round(float(c), 2), None if np.isnan(h) else round(float(h), 2), int(f))
        for f, c, h in zip(v.fid.values, v.veg_cover_r1.values, v.veg_h50t_r1.values)
    ]
    con = sqlite3.connect(gpkg)
    _gpkg_sql_functions(con)
    have = {r[1] for r in con.execute(f'PRAGMA table_info("{layer}")')}
    for col in ("veg_cover_r1", "veg_h50t_r1"):
        if col not in have:
            con.execute(f'ALTER TABLE "{layer}" ADD COLUMN "{col}" REAL')
    con.executemany(f'UPDATE "{layer}" SET veg_cover_r1 = ?, veg_h50t_r1 = ? WHERE fid = ?', rows)
    con.commit()
    con.close()
    logger.info(
        f"Vegetation written for {len(rows)} ditch lines "
        f"({int(v.veg_cover_r1.isna().sum())} without near-ring pixels, {int(v.veg_h50t_r1.isna().sum())} without a tree height)"
    )
