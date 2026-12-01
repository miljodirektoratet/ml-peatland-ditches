"""Laser-project metadata per line (in place): which laser project the 50 cm terrain model comes from along each line.
Columns: laser_project, laser_year, laser_density (points per m²), laser_dekn (dekningsnummer) and laser_n (number of
projects the line touches).

A line inside one project gets that project. A line crossing several projects (0.4 % of the ditch lines) gets the project
covering most of its length, and laser_n > 1 marks it.

The 50 cm model (20261102) is the tiles of the first run, replaced by the v2 tiles where those exist, so a line gets its
project from the footprints of the run that made the tile at its centre. Which footprints that is, is listed per tile in
tile_sources.parquet (scripts/build_tile_sources.py, from the production logs): first-run tiles of the batches of
27.3-10.4.2026 the 20260326 footprints, first-run tiles of the batches from 23.4.2026 the 20260423 footprints, v2 units of
9.10 and 12.10.2026 the prioritisation of 9.10.2026 (reconstructed: the file was overwritten,
scripts/reconstruct_v2_priority.py) and v2 units of 2.11.2026 the footprints_prioritized.parquet of v2/work. The
footprints do not overlap after prioritising. A line outside every tile gets no project. Where a gap in the 50 cm model
was filled from the 1 m model, the project is still that of the 50 cm tile.
"""

import sqlite3

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from loguru import logger
from shapely.strtree import STRtree

COLS = {
    "laser_project": "TEXT",
    "laser_year": "INTEGER",
    "laser_density": "REAL",
    "laser_dekn": "TEXT",
    "laser_n": "INTEGER",
}


def load(laser):
    """Footprints by key (with their dekningsnummer) and the tile table. `laser`: config.LaserPaths."""
    paths = {k: str(p) for k, p in laser.footprints().items()}
    fps = {k: gpd.read_parquet(p) if p.endswith(".parquet") else gpd.read_file(p) for k, p in paths.items()}
    dekn = dict(zip(fps["march"].PROSJNAVN, fps["march"].DEKNNUM, strict=True))
    # every delivery, before prioritising: the v2 parquets have no DEKNNUM
    raw = pyogrio.read_dataframe(laser.footprints_all, columns=["PROSJNAVN", "DEKNNUM"], read_geometry=False)
    nhm = gpd.read_file(laser.nhm_prosjektdekning)[["PROSJNAVN", "DEKNNUM"]]
    for t in (raw, nhm):
        dekn.update({p: d for p, d in zip(t.PROSJNAVN, t.DEKNNUM, strict=True) if p not in dekn})
    for g in fps.values():
        g["geometry"] = shapely.force_2d(g.geometry.values)
        g["dekn"] = g.PROSJNAVN.map(dekn)
    tiles = gpd.read_parquet(laser.tile_sources).sort_values("vrt_order").reset_index(drop=True)
    return fps, tiles


def lookup(x, y, boxes, fids, fps, tiles, trees, read_geom):
    """Project of each line. boxes: the lines' bounding boxes (shapely); read_geom(fids) -> {fid: geometry}, only used for lines
    whose bounding box touches more than one project."""
    pts = shapely.points(x, y)
    n = len(pts)
    out = {k: np.full(n, None, dtype=object) for k in ("proj", "year", "pkt", "dekn")}
    nn = np.zeros(n, int)
    a, b = trees["tiles"].query(pts, predicate="within")
    top = (
        pd.Series(b, index=a).groupby(level=0).max()
    )  # neighbours overlap by 10 m: the later tile in the VRT is on top
    src = np.full(n, None, dtype=object)
    src[top.index.values] = tiles.footprints.values[top.values]
    multi = []
    for key, f in fps.items():
        t = trees[key]
        sel = np.where(src == key)[0]
        if not len(sel):
            continue
        a, b = t.query(boxes[sel], predicate="intersects")
        hits = pd.Series(b, index=sel[a]).groupby(level=0).agg(list)
        for i, ks in hits.items():
            nn[i] = len(ks)
            if len(ks) > 1:
                multi.append((i, key, ks))
            else:
                k = ks[0]
                out["proj"][i], out["year"][i], out["pkt"][i], out["dekn"][i] = (
                    f.PROSJNAVN.values[k],
                    f.AARSTALL.values[k],
                    f.PKTTETTHET.values[k],
                    f.dekn.values[k],
                )
    if multi:
        geoms = read_geom([int(fids[i]) for i, _, _ in multi])
        for i, key, ks in multi:
            f = fps[key]
            g = geoms.get(int(fids[i]))
            lens = [(g.intersection(f.geometry.values[k]).length if g is not None else 0.0) for k in ks]
            order = np.argsort(lens)[::-1]
            inside = [k for k, length in zip(ks, lens) if length > 0]
            nn[i] = max(len(inside), 1) if g is not None else len(ks)
            k = ks[order[0]]
            out["proj"][i], out["year"][i], out["pkt"][i], out["dekn"][i] = (
                f.PROSJNAVN.values[k],
                f.AARSTALL.values[k],
                f.PKTTETTHET.values[k],
                f.dekn.values[k],
            )
    out["n"] = nn
    return out


def add_laser_metadata(path, laser, types="ditch,stream", batch=200000):
    """Fill the COLS of every line layer of the GeoPackage `path` (in place). `laser`: config.LaserPaths."""
    fps, tiles = load(laser)
    trees = {k: STRtree(f.geometry.values) for k, f in fps.items()}
    trees["tiles"] = STRtree(tiles.geometry.values)
    layers = [name for name, _ in pyogrio.list_layers(str(path)) if name != "layer_styles"]
    con = sqlite3.connect(str(path))
    # GDAL's R-tree triggers name these functions; an attribute-only UPDATE never runs them
    con.create_function("ST_IsEmpty", 1, lambda b: 1, deterministic=True)
    for nm in ("ST_MinX", "ST_MaxX", "ST_MinY", "ST_MaxY"):
        con.create_function(nm, 1, lambda b: 0.0, deterministic=True)
    for layer in layers:
        have = {r[1] for r in con.execute(f'PRAGMA table_info("{layer}")')}
        for c, t in COLS.items():
            if c not in have:
                con.execute(f'ALTER TABLE "{layer}" ADD COLUMN "{c}" {t}')
        con.commit()
        where = (" and l.type in (" + ",".join(f"'{t}'" for t in types.split(",")) + ")") if "type" in have else ""
        last, done, miss = -1, 0, 0
        while True:
            r = con.execute(
                f'select r.id,(r.minx+r.maxx)/2,(r.miny+r.maxy)/2,r.minx,r.miny,r.maxx,r.maxy from "rtree_{layer}_geom" r '
                f'join "{layer}" l on l.fid=r.id where r.id>?{where} order by r.id limit ?',
                (last, batch),
            ).fetchall()
            if not r:
                break
            ids = np.array([q[0] for q in r])
            x = np.array([q[1] for q in r])
            y = np.array([q[2] for q in r])
            last = int(ids[-1])
            boxes = shapely.box(*[np.array([q[k] for q in r]) for k in (3, 4, 5, 6)])

            def read_geom(fs, _l=layer, _c=con):
                o = {}
                for k in range(0, len(fs), 900):
                    for fid, blob in _c.execute(
                        f'select fid, geom from "{_l}" where fid in ({",".join(map(str, fs[k : k + 900]))})'
                    ):
                        env = (blob[3] >> 1) & 7
                        o[fid] = shapely.from_wkb(bytes(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[env] :]))
                return o

            o = lookup(x, y, boxes, ids, fps, tiles, trees, read_geom)
            miss += int(sum(p is None for p in o["proj"]))
            rows = [
                (
                    p,
                    None if yr is None or pd.isna(yr) else int(yr),
                    None if d is None or pd.isna(d) else float(d),
                    None if dk is None or pd.isna(dk) else str(dk),
                    int(nn),
                    int(i),
                )
                for i, p, yr, d, dk, nn in zip(ids, o["proj"], o["year"], o["pkt"], o["dekn"], o["n"], strict=True)
            ]
            con.executemany(
                f'UPDATE "{layer}" SET laser_project=?, laser_year=?, laser_density=?, laser_dekn=?, laser_n=? WHERE fid=?',
                rows,
            )
            con.commit()
            done += len(rows)
            logger.info(f"laser metadata {layer}: {done} lines, {miss} without a project")
    con.close()
