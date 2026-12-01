"""The national line run: tiles in parallel -> pieces stored per tile (resumable), networks merged in batches -> one
GeoPackage layer of ditch and stream lines.

    spool/tiles/<row>_<col>.pkl.gz   the pieces of each finished tile (a rerun skips finished tiles)
    spool/parts/<batch>.parquet      the cleaned, merged and finished lines of each batch of whole networks
    spool/out/<output>               written from the parts, renamed to <output> when vegetation and laser fields are in
"""

import concurrent.futures as cf
import gzip
import json
import os
import pickle
import shutil
import time
from dataclasses import asdict, dataclass
from itertools import compress
from pathlib import Path

import click
import geopandas as gpd
import numpy as np
import rasterio as rio
import shapely
from loguru import logger
from rasterio.windows import Window
from shapely import set_precision
from shapely.geometry import box
from tqdm import tqdm

from . import graph, tiles
from .graph import SMOOTH_ITERS, SMOOTH_SIMPLIFY, cleanup_and_merge, network_labels, smooth_line
from .tiles import BANDS_MAPPING, OVERLAP, process_tile

VOLUME_SHAPE_FACTOR = (
    0.60  # cross-section area / (depth*width), fit to Sállir's GNSS field profiles (the depth and width above)
)
MERGE_BLOCK_TILES = 8  # tiles per side of a merge batch; bounds per-worker memory in the merge phase
CRS = "EPSG:25833"


@dataclass(frozen=True)
class LineInputs:
    """What a tile worker needs (handed to the workers, so they do not depend on fork inheriting globals)."""

    pred_file: str
    mi_file: str | None
    dtm_file: str
    dtm50_file: str
    grunnkart_file: str
    tile_size: int = tiles.TILE_SIZE
    mound_baseline_m: float = tiles.MOUND_BASELINE_M


_SRC = {}  # per-worker open rasters and settings
_AOI = None


def _init_merge_worker(aoi):
    global _AOI
    _AOI = aoi


def _init_tile_worker(inputs, tiles_dir):
    _SRC["inputs"] = inputs
    _SRC["tiles_dir"] = tiles_dir
    _SRC["pred"] = rio.open(inputs.pred_file)
    _SRC["dtm"] = rio.open(inputs.dtm_file)
    _SRC["dtm50"] = rio.open(inputs.dtm50_file)
    _SRC["mi"] = rio.open(inputs.mi_file) if inputs.mi_file else None


def _shard_name(rc):
    return f"{rc[0]}_{rc[1]}.pkl.gz"


def _read_shard(path):
    with gzip.open(path, "rb") as f:
        return pickle.load(f)  # noqa: S301 -- our own spool files


def _do_tile(rc):
    """Process one tile and store it. The rename makes a killed run leave no half-written tile to resume from."""
    s = _SRC["inputs"]
    records = process_tile(
        _SRC["pred"],
        _SRC["dtm"],
        _SRC["dtm50"],
        _SRC["mi"],
        rc[0],
        rc[1],
        s.tile_size,
        OVERLAP,
        s.grunnkart_file,
        s.mound_baseline_m,
    )
    path = _SRC["tiles_dir"] / _shard_name(rc)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with gzip.open(tmp, "wb", compresslevel=1) as f:
        pickle.dump(records, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, path)


def _tile_bounds(pred_src, row, col, tile_size):
    w = min(tile_size, pred_src.width - col)
    h = min(tile_size, pred_src.height - row)
    return rio.windows.bounds(Window(col, row, w, h), pred_src.transform)


def _bbox_overlaps(a, b):
    """True if two (minx, miny, maxx, maxy) boxes overlap."""
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def select_tiles(pred_src, aoi, tile_size):
    """Full tile grid, optionally kept to those intersecting the AOI geometry."""
    grid = [(r, c) for r in range(0, pred_src.height, tile_size) for c in range(0, pred_src.width, tile_size)]
    n_full = len(grid)
    if aoi is not None:
        ab = aoi.bounds
        grid = [(r, c) for (r, c) in grid if _bbox_overlaps(_tile_bounds(pred_src, r, c, tile_size), ab)]
        grid = [(r, c) for (r, c) in grid if box(*_tile_bounds(pred_src, r, c, tile_size)).intersects(aoi)]
    return grid, n_full


def _settings(inputs, aoi_path):
    """Everything that changes the result of a tile or a merge: the inputs and the method constants."""
    s = {
        k: v
        for m in (tiles, graph)
        for k, v in vars(m).items()
        if k.isupper() and isinstance(v, (int, float, str, type(None)))
    }
    s.update({"VOLUME_SHAPE_FACTOR": VOLUME_SHAPE_FACTOR, "MERGE_BLOCK_TILES": MERGE_BLOCK_TILES})
    s.update({k: str(v) if v is not None else None for k, v in asdict(inputs).items()})
    s["aoi_path"] = str(aoi_path) if aoi_path else None
    return s


def _check_manifest(spool, settings):
    """Refuse to resume finished tiles that were made with different settings."""
    manifest = spool / "manifest.json"
    if manifest.exists():
        old = json.loads(manifest.read_text())
        changed = sorted(k for k in old.keys() | settings.keys() if old.get(k) != settings.get(k))
        if changed:
            raise click.ClickException(
                f"{spool} was made with other settings ({', '.join(changed)}); "
                "use the same settings, or delete it to start over"
            )
    else:
        manifest.write_text(json.dumps(settings, indent=1))


def _shard_endpoints(path):
    """(n, 4) array of first and last vertex per record."""
    geoms = [r["geometry"] for r in _read_shard(path)]
    if not geoms:
        return np.empty((0, 4))
    n = shapely.get_num_coordinates(geoms)
    xy = shapely.get_coordinates(geoms)
    last = np.cumsum(n) - 1
    return np.hstack([xy[last - n + 1], xy[last]])


def _merge_batch(args):
    """Clean, merge and finish every line of one batch of whole networks, and store it as a parquet part."""
    batch, shards, batch_file, part = args
    rec_batch = np.load(batch_file, mmap_mode="r")
    records = []
    for path, offset in shards:
        recs = _read_shard(path)
        records.extend(compress(recs, rec_batch[offset : offset + len(recs)] == batch))
    gdf = finish_lines(cleanup_and_merge(records), _AOI)
    if len(gdf):
        tmp = part.with_suffix(".tmp")
        gdf.to_parquet(tmp)
        os.replace(tmp, part)


def finish_lines(records, aoi):
    """Attributes and geometry cleanup on merged lines, ready to write."""
    if not records:
        return gpd.GeoDataFrame(geometry=[], crs=CRS)

    for rec in records:
        rec["type"] = max(BANDS_MAPPING, key=lambda c: rec.get(f"{c}_mean", 0.0))

    gdf = gpd.GeoDataFrame(records, crs=CRS)

    # Simplify (de-staircase) -> Chaikin smooth (endpoints pinned) -> light simplify -> snap precision
    gdf["geometry"] = gdf["geometry"].simplify(1.0)
    gdf["geometry"] = gdf.geometry.apply(lambda g: smooth_line(g, SMOOTH_ITERS))
    if SMOOTH_SIMPLIFY > 0:
        gdf["geometry"] = gdf["geometry"].simplify(SMOOTH_SIMPLIFY)
    gdf["geometry"] = set_precision(gdf["geometry"], grid_size=0.01)
    gdf = gdf[~gdf["geometry"].is_empty]

    # Strictly clip to the AOI polygon (splits ditches crossing the boundary)
    if aoi is not None:
        gdf = gdf.clip(aoi).explode(index_parts=False)
        gdf = gdf[gdf.geometry.geom_type.eq("LineString") & ~gdf.geometry.is_empty].reset_index(drop=True)

    gdf["ditch_length"] = gdf.geometry.length  # m; post-clip, so a split line gets its own length

    # Volume (m3): triangular-cross-section approximation, from final (post-clip) line length
    # so a line split by the AOI boundary gets a proportional share. volume_density_mean (m3/m)
    # is length-independent, so it's the one to use when comparing "how big" segments are.
    gdf["volume_density_mean"] = VOLUME_SHAPE_FACTOR * gdf["depth_mean"] * gdf["width_mean"]
    gdf["volume_m3"] = gdf["volume_density_mean"] * gdf["ditch_length"]

    # Mound volume (m3): see mound_stats() -- density already m3/m, so just x length
    gdf["mound_volume_m3"] = gdf["mound_vol_density_mean"] * gdf["ditch_length"]

    # Downcast float columns
    float_cols = gdf.select_dtypes("float64").columns
    for col in float_cols:
        gdf[col] = gdf[col].round(2).astype("float32")
    return gdf


def run_tiles(grid, tiles_dir, workers, inputs):
    done = {e.name for e in os.scandir(tiles_dir)}
    todo = [rc for rc in grid if _shard_name(rc) not in done]
    logger.info(f"{len(grid) - len(todo)} tiles already finished, {len(todo)} to process")
    if todo:
        with cf.ProcessPoolExecutor(
            max_workers=workers, initializer=_init_tile_worker, initargs=(inputs, tiles_dir)
        ) as ex:
            for _ in tqdm(ex.map(_do_tile, todo), total=len(todo), desc="Processing tiles", mininterval=30):
                pass


def run_merge(grid, tiles_dir, spool, workers, aoi, tile_size):
    """Topology cleanup per batch of whole networks: same result as one national graph, a fraction of the memory."""
    paths = [tiles_dir / _shard_name(rc) for rc in grid]
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        ends = list(
            tqdm(
                ex.map(_shard_endpoints, paths, chunksize=8), total=len(paths), desc="Reading endpoints", mininterval=30
            )
        )
    counts = np.array([len(e) for e in ends])
    ends = np.vstack(ends)
    if not len(ends):
        return []
    logger.info(f"{len(ends)} line pieces; finding networks...")
    labels = network_labels(ends)
    del ends

    # A network goes to the block of its first line, so a batch only reads its own and neighbouring tiles
    block_px = tile_size * MERGE_BLOCK_TILES
    blocks = np.array([r // block_px * 1_000_000 + c // block_px for r, c in grid])
    shard_of_line = np.repeat(np.arange(len(grid)), counts)
    _, first_line = np.unique(labels, return_index=True)
    rec_batch = np.unique(blocks, return_inverse=True)[1][shard_of_line[first_line]][labels].astype(np.int32)
    batch_file = spool / "rec_batch.npy"
    np.save(batch_file, rec_batch)

    offsets = np.concatenate([[0], np.cumsum(counts)])
    pairs = np.unique(rec_batch.astype(np.int64) * len(grid) + shard_of_line)
    parts_dir = spool / "parts"
    parts_dir.mkdir(exist_ok=True)
    jobs = {}
    for batch, shard in zip(*np.divmod(pairs, len(grid)), strict=True):
        jobs.setdefault(int(batch), []).append((paths[shard], int(offsets[shard])))
    jobs = [(b, s, batch_file, parts_dir / f"{b}.parquet") for b, s in jobs.items()]
    todo = [j for j in jobs if not j[3].exists()]
    logger.info(f"{labels.max() + 1} networks in {len(jobs)} batches, {len(todo)} to merge")
    del labels, rec_batch, shard_of_line, pairs
    with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_merge_worker, initargs=(aoi,)) as ex:
        for _ in tqdm(ex.map(_merge_batch, todo), total=len(todo), desc="Merging", mininterval=30):
            pass
    return [j[3] for j in jobs if j[3].exists()]


def skeletonize_lines(
    inputs: LineInputs, output: Path, aoi_path=None, workers=1, spool_dir=None, finish=None
) -> Path | None:
    """Prediction -> lines in `output` (one layer). `finish(path, spool)` runs on the written file before it gets its
    final name (vegetation and laser fields). Rerunning the same call resumes from the spool."""
    t0 = time.time()
    output = Path(output)
    # Writing into an existing GPKG whose layer name differs from its stem appends a layer that the next steps won't read
    if output.exists():
        raise click.ClickException(f"{output} already exists; delete it to run the line step again")
    with rio.open(inputs.dtm50_file) as s:
        if s.nodata is None:
            logger.warning(
                f"{inputs.dtm50_file} declares no nodata: its gaps read as 0 m and won't be filled from the "
                "1 m DTM, so depth/width/mounds are 0 inside gaps and mounds spike along gap edges"
            )
    aoi = gpd.read_file(aoi_path).to_crs(CRS).union_all() if aoi_path else None

    with rio.open(inputs.pred_file) as pred_src:
        grid, n_full = select_tiles(pred_src, aoi, inputs.tile_size)
        logger.info(
            f"Raster: {pred_src.width}x{pred_src.height}px  |  {n_full} tiles  |  "
            f"processing {len(grid)}" + (f" within AOI {Path(aoi_path).name}" if aoi_path else "")
        )
        if inputs.mi_file:
            with rio.open(inputs.mi_file) as mi_src:
                if (mi_src.shape, mi_src.transform) != (pred_src.shape, pred_src.transform):
                    raise click.ClickException(f"{inputs.mi_file} is not on the prediction grid")

    spool = Path(spool_dir or f"{output}.spool")
    tiles_dir = spool / "tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    _check_manifest(spool, _settings(inputs, aoi_path))

    run_tiles(grid, tiles_dir, workers, inputs)
    logger.info(f"Tiles done: {time.time() - t0:.0f}s")
    parts = run_merge(grid, tiles_dir, spool, workers, aoi, inputs.tile_size)
    if not parts:
        logger.warning("No ditch features produced; nothing written.")
        return None

    # Written beside the spool and renamed, so an interrupted write never looks like a finished output
    out_tmp = spool / "out" / output.name
    out_tmp.parent.mkdir(exist_ok=True)
    out_tmp.unlink(missing_ok=True)
    total, columns = 0, None
    for part in tqdm(sorted(parts), desc="Writing", mininterval=30):
        gdf = gpd.read_parquet(part)
        columns = columns or list(gdf.columns)  # order varies between parts, and appending matches by position
        gdf[columns].to_file(out_tmp, driver="GPKG", mode="a")
        total += len(gdf)
    if finish is not None:
        finish(out_tmp, spool)
    output.parent.mkdir(parents=True, exist_ok=True)
    os.replace(out_tmp, output)
    shutil.rmtree(spool)
    logger.info(f"Total: {time.time() - t0:.1f}s  |  {total} features  |  {output}")
    return output
