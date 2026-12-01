#!/usr/bin/env python3
"""Table: every tile of the 50 cm terrain model 20261102 -> the footprint polygons its laser projects come from
(paths.laser.tile_sources in config/config.yaml).

Primary sources only (all in the production folder of the 50 cm model, --model-dir):
  - 20261102_dtm_norway_50cm.vrt: the files that make up the model (tiles/<tile>.tif of the first run, v2/units/<tile>/<tile>_dtm.tif;
    the order of the sources is kept: a later source is drawn over an earlier one where the 10 m overlap of neighbours has data).
  - tiles/2026MMDD_ndh_dtm.log: "Saved raster tile to .../<tile>.tif" gives the start of the program (batch) that wrote each
    first-run tile; the last line counts (38 tiles were written again in May). Batches started 27.3, 7.4 and 10.4.2026 read
    20260326_ndh_footprints_prioritized.gpkg, batches started from 23.4.2026 read 20260423_ndh_footprints_g_prioritized.gpkg
    (only that file reproduces the "Locating LAS files in <dir>" lines of the batch).
  - v2/runs/<run>/log.txt: "Wrote .../units/<tile>/<tile>_dtm.tif" gives the run that wrote each v2 unit; the last one counts.
    The runs of 9.10 and 12.10.2026 read the prioritisation made 9.10.2026 on the processing server (1169 polygons, overwritten
    2.11.2026; reconstruct_v2_priority.py reproduces it); the run of 2.11.2026 (--force) read v2/work/footprints_prioritized.parquet
    as it is on disk (1175 polygons).
  - utm_zone_33_mapsheet10000_full.gpkg (--mapsheets): the map sheet polygon of each tile (what the footprints were clipped with).
The times of the tile files are compared with the log times as a cross-check.

    python scripts/build_tile_sources.py OUT_PREFIX --model-dir DIR --mapsheets GPKG --footprints-april GPKG --footprints-v2-oct PARQUET
writes OUT_PREFIX.parquet (GeoParquet, EPSG:25833; geometry = map sheet polygon), OUT_PREFIX.tsv (the same, polygon as WKT) and
OUT_PREFIX_footprints.json (the four footprint files of the keys in the column footprints, with their md5). The table of the
delivery of 01.12.2026 was rebuilt byte-identical with this script on 26.11.2026; --footprints-v2-oct only names the file whose
md5 goes into the json (reconstruct_v2_priority.py makes it)."""

import argparse
import glob
import hashlib
import json
import os
import re
import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

ap = argparse.ArgumentParser(
    description="Table: every tile of the 50 cm terrain model 20261102 -> the footprints of the run that made it."
)
ap.add_argument(
    "out", metavar="OUT_PREFIX", help="writes OUT_PREFIX.parquet, OUT_PREFIX.tsv and OUT_PREFIX_footprints.json"
)
ap.add_argument(
    "--model-dir",
    required=True,
    help="folder of the 50 cm model (20261102_dtm_norway_50cm.vrt, tiles/, v2/, the March footprints)",
)
ap.add_argument(
    "--mapsheets", required=True, help="utm_zone_33_mapsheet10000_full.gpkg (map sheets 1:10 000, layer with NAME)"
)
ap.add_argument("--footprints-april", required=True, help="20260423_ndh_footprints_g_prioritized.gpkg")
ap.add_argument(
    "--footprints-v2-oct",
    required=True,
    help="20261009_v2_footprints_prioritized_reconstructed.parquet (for the md5 in the json)",
)
ap.add_argument("--logdir", default=None, help="logs of the first run (*_ndh_dtm.log) [MODEL_DIR/tiles]")
ap.add_argument("--v2runs", default=None, help="run folders of v2 (log.txt, info.json) [MODEL_DIR/v2/runs]")
args = ap.parse_args()
H = os.path.join(args.model_dir, "")
MS = args.mapsheets
out, logdir, v2runs = args.out, args.logdir or H + "tiles", args.v2runs or H + "v2/runs"
FOOTPRINTS = {
    "march": H + "20260326_ndh_footprints_prioritized.gpkg",
    "april": args.footprints_april,
    "v2_oct": args.footprints_v2_oct,
    "v2_nov": H + "v2/work/footprints_prioritized.parquet",
}
MARCH_UNTIL = pd.Timestamp(
    "2026-04-22"
)  # batches started before this day read the March footprints, later ones the April footprints
ANSI = re.compile(r"\x1b\[[0-9;]*m")

# 1. the model: sources of the VRT, in order
vrt = open(H + "20261102_dtm_norway_50cm.vrt", encoding="utf-8").read()
src = re.findall(
    r'<SourceFilename relativeToVRT="1">([^<]+)</SourceFilename>.*?<DstRect xOff="(\d+)" yOff="(\d+)" xSize="(\d+)" ySize="(\d+)"',
    vrt,
    flags=re.S,
)
gt = [float(v) for v in re.search(r"<GeoTransform>([^<]+)</GeoTransform>", vrt).group(1).split(",")]
t = pd.DataFrame(src, columns=["model_file", "xoff", "yoff", "xsize", "ysize"]).astype(
    {"xoff": int, "yoff": int, "xsize": int, "ysize": int}
)
t["vrt_order"] = np.arange(len(t))
t["run"] = np.where(t.model_file.str.startswith("v2/"), "v2", "first")
t["tile"] = t.model_file.str.extract(r"(33-10-\d+-\d+)(?:_dtm)?\.tif$")[0]
assert t.tile.notna().all() and t.tile.is_unique, "tile names in the VRT"
t["minx"] = gt[0] + t.xoff * gt[1]
t["maxy"] = gt[3] + t.yoff * gt[5]
t["maxx"] = t.minx + t.xsize * gt[1]
t["miny"] = t.maxy + t.ysize * gt[5]

# 2. map sheet polygons
ms = pyogrio.read_dataframe(MS).set_index("NAME")
g = shapely.force_2d(ms.geometry.reindex(t.tile).values)
assert not shapely.is_missing(g).any(), "tiles without a map sheet"
t["extent_ok"] = (np.abs(shapely.bounds(g) - t[["minx", "miny", "maxx", "maxy"]].values) <= 0.5).all(
    axis=1
)  # raster extent = map sheet bounds snapped to the 0.5 m grid

# 3. first run: the batch that wrote each tile
starts, saved, inv = [], [], -1
for path in sorted(glob.glob(os.path.join(logdir, "*_ndh_dtm.log"))):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if " - Saved raster tile to " in line:
                saved.append((line.rsplit("/", 1)[-1].strip()[:-4], inv, line[:19]))
            elif " - Reading mapsheet data from " in line:
                inv += 1
                starts.append((inv, os.path.basename(path), line[:19]))
starts = pd.DataFrame(starts, columns=["inv", "log", "batch_start"])
sv = pd.DataFrame(saved, columns=["tile", "inv", "written"])
n_saved = sv.groupby("tile").size()
last = sv.groupby("tile").tail(1).merge(starts, on="inv").set_index("tile")
first = t.run == "first"
for c in ("log", "batch_start", "written"):
    t.loc[first, c] = t.loc[first, "tile"].map(last[c])
t.loc[first, "times_written"] = t.loc[first, "tile"].map(n_saved)
assert t.loc[first, "written"].notna().all(), "first-run tiles without a Saved line in the logs"
t.loc[first, "batch"] = t.loc[first, "log"].str[:8] + " (start " + t.loc[first, "batch_start"].str[:16] + ")"
march = first & (pd.to_datetime(t.batch_start) < MARCH_UNTIL)
t.loc[march, "footprints"] = "march"
t.loc[first & ~march, "footprints"] = "april"

# 4. v2: the run that wrote each unit
wr = []
for d in sorted(glob.glob(os.path.join(v2runs, "2026*"))):
    run = os.path.basename(d)
    info = json.load(open(os.path.join(d, "info.json")))
    local = info.get("host") == "PROC-Monsen"  # runs on the processing server log local time, the CI runner UTC
    for line in open(os.path.join(d, "log.txt"), encoding="utf-8", errors="replace"):
        if "Wrote " in line and "_dtm.tif" in line:
            line = ANSI.sub("", line)
            ts = pd.Timestamp(line[:19])
            if not local:
                ts = ts.tz_localize("UTC").tz_convert("Europe/Oslo").tz_localize(None)
            wr.append(
                (
                    line.rsplit("/", 1)[-1].strip()[:-8],
                    run,
                    str(ts)[:19],
                    info["info"].get("commit", "")[:7],
                    info.get("host", ""),
                )
            )
wr = pd.DataFrame(wr, columns=["tile", "v2run", "written", "commit", "host"])
n_wr = wr.groupby("tile").size()
lastw = wr.groupby("tile").tail(1).set_index("tile")
v2 = t.run == "v2"
t.loc[v2, "written"] = t.loc[v2, "tile"].map(lastw.written)
t.loc[v2, "batch"] = "v2 run " + t.loc[v2, "tile"].map(lastw.v2run)
t.loc[v2, "times_written"] = t.loc[v2, "tile"].map(n_wr)
assert t.loc[v2, "written"].notna().all(), "v2 units without a Wrote line in the run logs"
nov = v2 & (pd.to_datetime(t.written) >= pd.Timestamp("2026-11-01"))
t.loc[nov, "footprints"] = "v2_nov"
t.loc[v2 & ~nov, "footprints"] = "v2_oct"
t["times_written"] = t.times_written.astype(int)

# 5. reason and cross-check with the file times on G:
REASON = {
    "march": "first run, batch started before 23.4.2026: read 20260326_ndh_footprints_prioritized.gpkg",
    "april": "first run, batch started 23.4.2026 or later: read 20260423_ndh_footprints_g_prioritized.gpkg",
    "v2_oct": "v2, unit written by a run of 9.10 or 12.10.2026: prioritisation made 9.10.2026 on PROC-Monsen (1169 polygons, re-run reproduces the plan logs)",
    "v2_nov": "v2, unit written by the run of 2.11.2026 (--force): v2/work/footprints_prioritized.parquet as on disk (1175 polygons)",
}
t["reason"] = t.footprints.map(REASON) + "; " + t.batch + ", tile written " + t.written.str[:16]
mt = (
    pd.to_datetime([os.stat(H + f).st_mtime for f in t.model_file], unit="s", utc=True)
    .tz_convert("Europe/Oslo")
    .tz_localize(None)
)
t["file_mtime"] = mt.strftime("%Y-%m-%d %H:%M:%S")
dt = (mt.values - pd.to_datetime(t.written).values) / np.timedelta64(1, "s")
t["mtime_minus_log_s"] = np.round(dt).astype(int)
t["mtime_ok"] = np.abs(dt) <= 120
gdf = gpd.GeoDataFrame(
    t.drop(columns=["xoff", "yoff", "xsize", "ysize", "log", "batch_start"]), geometry=g, crs="EPSG:25833"
)
gdf["area_km2"] = (shapely.area(g) / 1e6).round(4)
gdf.to_parquet(out + ".parquet")
pd.DataFrame(gdf.drop(columns="geometry")).assign(wkt=shapely.to_wkt(g, rounding_precision=3)).to_csv(
    out + ".tsv", sep="\t", index=False
)
print(len(gdf), "tiles;", "raster extent in the VRT within 0.5 m of the map sheet bounds for", int(gdf.extent_ok.sum()))
print(
    gdf.groupby(["run", "footprints"])
    .agg(
        tiles=("tile", "size"),
        km2=("area_km2", "sum"),
        first_written=("written", "min"),
        last_written=("written", "max"),
        written_twice=("times_written", lambda s: int((s > 1).sum())),
    )
    .to_string()
)
print("file time on G: within 2 min of the log time:", int(gdf.mtime_ok.sum()), "of", len(gdf))
bad = gdf[~gdf.mtime_ok]
if len(bad):
    print(
        bad[
            ["tile", "run", "footprints", "batch", "written", "file_mtime", "mtime_minus_log_s", "times_written"]
        ].to_string(index=False)
    )
fp = {
    k: {
        "file": p,
        "md5": hashlib.md5(open(p, "rb").read()).hexdigest(),
        "bytes": os.path.getsize(p),
        "tiles": int((gdf.footprints == k).sum()),
    }
    for k, p in FOOTPRINTS.items()
}
json.dump(fp, open(out + "_footprints.json", "w"), indent=1)
print(json.dumps(fp, indent=1))
