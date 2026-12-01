"""Per-tile work of the line step: prediction + terrain -> vectorized skeleton pieces with their attributes.

A tile of the prediction raster (TILE_SIZE px, read with OVERLAP px around it) is processed on its own:
  1. corridor: raw ditch + stream probability > CORRIDOR_THRESH, inside Grunnkart forest/mire (landcover_mask)
  2. multiscale TPI from the 1 m DTM; score = (ditch + stream probability) x TPI, smoothed, thresholded, skeletonized
  3. depth and width (depth_width) and spoil mounds (mound_stats) from the 50 cm DTM, max-resampled to the 1 m grid
  4. every skeleton branch becomes a line with the mean of each attribute along it (vectorize), clipped to the tile
The values of the constants are those of the national run of 24.11.2026.
"""

import numpy as np
import geopandas as gpd
import rasterio as rio
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.warp import reproject
from rasterio.windows import Window
from scipy.ndimage import (
    convolve,
    distance_transform_edt,
    gaussian_filter,
    grey_closing,
    grey_opening,
    maximum_filter,
    median_filter,
    uniform_filter,
    zoom,
)
from shapely.geometry import LineString, box
from skan import Skeleton
from skimage.morphology import skeletonize

GRUNNKART_LAYER = "grunnkartflate"
GRUNNKART_CODE_FIELD = "arealdekkekode"
GRUNNKART_INCLUDE = {31, 32, 33, 34, 35, 60, 61, 62, 63, 64, 65}  # skog + myr -> keep ditches here
GRUNNKART_EXCLUDE = {11, 12, 21, 22}  # bebygd/samferdsel + jordbruk -> drop (buffered)
GRUNNKART_EXCLUDE_BUFFER = 10.0  # meters; buffer around excluded land cover
BANDS_MAPPING = {"ditch": 2, "stream": 3}  # class name -> prediction raster band (1-based)
# Share of the ensemble's uncertainty caused by models disagreeing: HIGH = disagreement. Kept on the 0-100 scale
# because float columns are rounded to 2 decimals on output and typical line values are about 1.
MI_COLUMN = "model_disagreement_mean"
CORRIDOR_THRESH = 15  # combined raw value, pixels > this form the corridor
TPI_SIGMAS = range(1, 5)  # scales for TPI tpi detection (pixels)
SCORE_THRESH = 0.01  # minimum score to form the skeleton mask
SCORE_SMOOTH = 0.5  # gaussian sigma (pixels) applied to score before thresholding
ENDPOINT_TRIM = 3  # px; trim free skeleton ends to drop hook-like thinning artifacts (0 disables)
# depth/width are computed on the 50cm DTM; window sizes are in METERS (resolution-independent)
DEPTH_BG_WINDOW_M = 6.0  # m; morphological-closing SE for the trench surface (must exceed ditch width)
DEPTH_SNAP_M = 4.0  # m; window to grab the deepest nearby depth (centerline is approximate)
WIDTH_DEPTH_THRESH = 0.3  # m; highest trench depth that counts as the edge of the ditch footprint (width)
WIDTH_DEPTH_FRACTION = 0.5  # ... lower where the ditch itself is shallow: this share of its depth, so a ditch is never width 0 just because it is shallow
WIDTH_MIN_THRESH = 0.05  # m; floor for the edge threshold
WIDTH_SNAP_M = (
    1.5  # m; window to snap the centerline onto the trench medial axis (a larger window takes the widest place nearby)
)
# spoil mounds: white top-hat (mirror of the trench black top-hat) -- not field-calibrated
MOUND_BG_WINDOW_M = 6.0  # m; morphological-opening SE for the mound-removed surface (must exceed mound width)
MOUND_DETREND_M = 10.0  # m; Gaussian trend removed first, else a cross-slope trench's downhill bank reads as spoil.
# Side effect: sharp convex slope breaks and steps read as spoil. Keep well under OVERLAP
MOUND_BASELINE_M = 18.0  # m; local-median floor subtracted against hummock false positives (0 disables); it also
# subtracts real spoil once a ditch's twin ridges fill half the window. 18 m in the 2026 run
# (config lines.mound_baseline_m)
MOUND_BASELINE_BLOCK_M = 2.0  # m; block cell for the coarse trend and floor (a full-res median is ~20-50x slower)
MOUND_HEIGHT_SNAP_M = 4.0  # m; height = tallest bump within ~+-2 m of the centerline; crests farther out are under-read
MOUND_VOL_WINDOW_M = 10.0  # m; window to sum mound volume on both sides of the ditch near the centerline
TILE_SIZE = 4096
OVERLAP = 32


def read_dtm_window(pred_src, dtm_src, pred_window):
    """Read DTM data aligned to a prediction raster window."""
    t = pred_src.window_transform(pred_window)
    h, w = int(pred_window.height), int(pred_window.width)
    left, top = t.c, t.f
    right = left + w * t.a
    bottom = top + h * t.e
    dtm_win = rio.windows.from_bounds(
        min(left, right),
        min(top, bottom),
        max(left, right),
        max(top, bottom),
        transform=dtm_src.transform,
    )
    frac = dtm_win.col_off - np.floor(dtm_win.col_off)
    dtm_win = dtm_win.round_offsets().round_lengths()
    # The 20261016 rasters sit half a pixel off the 1 m DTM in x. Rounding the window would move TPI, and the lines
    # with it, 0.5 m east, so average the two DTM pixels either side of each prediction pixel centre instead.
    if abs(frac - 0.5) < 1e-3:
        wide = dtm_src.read(
            1, window=Window(dtm_win.col_off, dtm_win.row_off, dtm_win.width + 1, dtm_win.height)
        ).astype(np.float32)
        return 0.5 * (wide[:h, :w] + wide[:h, 1 : w + 1])
    dtm = dtm_src.read(1, window=dtm_win)
    if dtm.shape != (h, w):
        dtm = dtm[:h, :w]
    return dtm


def read_dtm50_filled(dtm50_src, dtm1, bounds):
    """Read the 50cm DTM over `bounds`, filling nodata holes from the 1m DTM.

    Returns (array, transform, resolution). The 1m DTM (already void-filled) is
    upsampled to the 50cm grid and used wherever the 50cm DTM has no data.
    """
    left, bottom, right, top = bounds
    win = (
        rio.windows.from_bounds(left, bottom, right, top, transform=dtm50_src.transform).round_offsets().round_lengths()
    )
    eh, ew = int(win.height), int(win.width)
    a = dtm50_src.read(1, window=win).astype(np.float32)
    if a.shape != (eh, ew):
        # window extends beyond the 50cm VRT extent (e.g. north of its coverage); a plain
        # read clips it short, so re-read boundless to get a full-shape array with NaN
        # outside coverage (~20x slower, so only for the rare margin tiles).
        a = dtm50_src.read(1, window=win, boundless=True, fill_value=np.nan).astype(np.float32)
    holes = ~np.isfinite(
        a
    )  # gaps are NaN only if the VRT declares nodata=nan (else 0.0); out-of-extent is NaN either way
    if dtm50_src.nodata is not None:
        holes |= a == dtm50_src.nodata
    if holes.any():
        fill = zoom(dtm1, (a.shape[0] / dtm1.shape[0], a.shape[1] / dtm1.shape[1]), order=1)
        a[holes] = fill[holes]
    return a, dtm50_src.window_transform(win), dtm50_src.res[0]


def depth_width(dtm, src_transform, res, dst_transform, dst_shape, crs):
    """Ditch depth & width rasters (m) from a DTM, max-resampled onto a target grid.

    A morphological closing fills each trench to its LOWER rim, so `trench = closing - DTM`
    (the black top-hat) is the trench depth at every pixel: ~0 on open ground/slopes,
    positive inside trenches -- slope-neutral and not biased by the taller bank.
        depth = deepest `trench` near the centerline (lower-bank / spill depth).
        width = 2x the trench half-width: distance transform of `trench > edge`, with edge = the
                lower of WIDTH_DEPTH_THRESH and WIDTH_DEPTH_FRACTION x the local depth,
                medial-axis-snapped.

    Computed at the DTM's own resolution (window sizes scaled from meters via `res`), then
    resampled to `dst_transform`/`dst_shape` with MAX so the deepest/widest sub-pixel
    survives the downsampling.
    """
    trench = grey_closing(dtm, size=max(1, round(DEPTH_BG_WINDOW_M / res))) - dtm
    depth = maximum_filter(trench, size=max(1, round(DEPTH_SNAP_M / res)))
    edge = np.maximum(np.minimum(WIDTH_DEPTH_THRESH, WIDTH_DEPTH_FRACTION * depth), WIDTH_MIN_THRESH)
    half_width = distance_transform_edt(trench > edge, sampling=res)
    width = 2.0 * maximum_filter(half_width, size=max(1, round(WIDTH_SNAP_M / res)))

    out = []
    for src in (depth, width):
        dst = np.zeros(dst_shape, dtype=np.float32)
        reproject(
            np.ascontiguousarray(src, dtype=np.float32),
            dst,
            src_transform=src_transform,
            src_crs=crs,
            dst_transform=dst_transform,
            dst_crs=crs,
            resampling=Resampling.max,
        )
        out.append(dst)
    return out[0], out[1]


def _block_reduce(a, k, reducer):
    """Reduce each k x k block of `a` (edge-padded to a multiple of k) with `reducer`."""
    H, W = a.shape
    a = np.pad(a, ((0, (-H) % k), (0, (-W) % k)), mode="edge")
    h, w = a.shape[0] // k, a.shape[1] // k
    return reducer(a.reshape(h, k, w, k).transpose(0, 2, 1, 3).reshape(h, w, k * k), axis=-1)


def _block_upsample(coarse, k, shape):
    """Bilinear upsample of a block grid back to `shape`, each value on its block centre."""
    return zoom(coarse, k, order=1, grid_mode=True, mode="nearest")[: shape[0], : shape[1]]


def regional_trend(dtm, res):
    """MOUND_DETREND_M Gaussian trend of `dtm`, computed on a block-mean grid (it is smooth at that scale)."""
    k = max(1, round(MOUND_BASELINE_BLOCK_M / res))
    coarse = gaussian_filter(_block_reduce(dtm, k, np.mean), sigma=MOUND_DETREND_M / (res * k), mode="nearest")
    return _block_upsample(coarse, k, dtm.shape)


def ambient_floor(bump, res, baseline_m=MOUND_BASELINE_M):
    """~baseline_m local median of `bump`, computed on a block-median grid."""
    k = max(1, round(MOUND_BASELINE_BLOCK_M / res))
    n = round(baseline_m / (res * k)) | 1  # odd: an even window is off-centre and scipy takes the upper middle value
    return _block_upsample(median_filter(_block_reduce(bump, k, np.median), size=n), k, bump.shape)


def mound_stats(dtm, src_transform, res, dst_transform, dst_shape, crs, baseline_m=MOUND_BASELINE_M):
    """Spoil-mound height & volume-density rasters (m, m3/m) from a DTM, max-resampled onto a target grid.

    Mirror of `depth_width()`: a morphological opening shaves off features narrower than
    MOUND_BG_WINDOW_M while leaving narrow dips (the ditch trench) alone, so
    `bump = DTM - opening` (the white top-hat) is ~0 over the trench and positive on the
    mound piles flanking it. The DTM is detrended first (MOUND_DETREND_M) and an optional
    ambient-roughness floor of `baseline_m` is subtracted from the bump (MOUND_BASELINE_M).
        height = tallest `bump` near the centerline (mounds sit off-axis, hence the search).
        vol_density = local mean `bump` height x window size -> an approximate volume per
                      metre of ditch, treating the window as sweeping across both piles.

    Experimental: unlike depth/width, this has no field-survey calibration yet (the GPS
    profiles only have one elevation point per mound, not a full cross-section).
    """
    dtm = dtm - regional_trend(dtm, res)
    bump = dtm - grey_opening(dtm, size=max(1, round(MOUND_BG_WINDOW_M / res)))
    if baseline_m > 0:
        bump = np.clip(bump - ambient_floor(bump, res, baseline_m), 0, None)

    height = maximum_filter(bump, size=max(1, round(MOUND_HEIGHT_SNAP_M / res)))
    vol_win_px = max(1, round(MOUND_VOL_WINDOW_M / res))
    vol_density = uniform_filter(bump, size=vol_win_px) * MOUND_VOL_WINDOW_M

    out = []
    for src in (height, vol_density):
        dst = np.zeros(dst_shape, dtype=np.float32)
        reproject(
            np.ascontiguousarray(src, dtype=np.float32),
            dst,
            src_transform=src_transform,
            src_crs=crs,
            dst_transform=dst_transform,
            dst_crs=crs,
            resampling=Resampling.max,
        )
        out.append(dst)
    return out[0], out[1]


def landcover_mask(bounds, out_shape, transform, grunnkart_file):
    """Boolean tile mask + per-pixel arealdekkekode: inside Grunnkart include land-cover
    codes AND outside the buffered exclude codes.

    Reads the grunnkart layer once (code field only) for the tile bbox widened by the
    exclude buffer so edge polygons still apply, then filters by `arealdekkekode` and
    rasterizes to the tile grid. Grunnkart is EPSG:25833 (same as the prediction raster),
    so no reprojection is needed.

    Returns (mask, codes): `codes` holds the include-polygon `arealdekkekode` at every
    pixel (0 where there is none), for tagging skeleton lines with the land-cover code(s)
    they cross.
    """
    left, bottom, right, top = bounds
    b = GRUNNKART_EXCLUDE_BUFFER
    gdf = gpd.read_file(
        grunnkart_file,
        layer=GRUNNKART_LAYER,
        columns=[GRUNNKART_CODE_FIELD],
        bbox=(left - b, bottom - b, right + b, top + b),
    )
    if gdf.empty:
        return np.zeros(out_shape, dtype=bool), np.zeros(out_shape, dtype=np.int32)
    code = gdf[GRUNNKART_CODE_FIELD].astype(str)

    include = gdf[code.isin({str(c) for c in GRUNNKART_INCLUDE})]
    if include.empty:
        return np.zeros(out_shape, dtype=bool), np.zeros(out_shape, dtype=np.int32)
    include = include[include.geometry.notna() & ~include.geometry.is_empty]
    mask = rasterize(
        ((g, 1) for g in include.geometry.values),
        out_shape=out_shape,
        transform=transform,
        fill=0,
        dtype="uint8",
    ).astype(bool)
    codes = rasterize(
        zip(include.geometry.values, include[GRUNNKART_CODE_FIELD].astype(int).values),
        out_shape=out_shape,
        transform=transform,
        fill=0,
        dtype="int32",
    )

    exclude = gdf[code.isin({str(c) for c in GRUNNKART_EXCLUDE})]
    if not exclude.empty:
        exc = rasterize(
            ((g, 1) for g in exclude.geometry.buffer(b).values if g is not None and not g.is_empty),
            out_shape=out_shape,
            transform=transform,
            fill=0,
            dtype="uint8",
            all_touched=True,
        ).astype(bool)
        mask &= ~exc
    return mask, codes


def vectorize(
    skeleton,
    score,
    tpi,
    depth,
    width,
    mound_height,
    mound_vol_density,
    codes,
    pred_bands,
    disagreement,
    transform,
    trim_px=0,
):
    """Vectorize skeleton branches with score, TPI, depth, width, mound, land-cover code(s),
    and per-band prediction attributes.

    `trim_px` drops that many pixels from each free (degree-1) skeleton end to remove the
    hook-like artifacts thinning leaves at blunt ditch ends; junction ends are untouched.
    """
    try:
        skel_obj = Skeleton(skeleton.astype(bool))
    except Exception:
        return []

    deg = None
    if trim_px > 0:
        sk = skeleton.astype(np.uint8)
        deg = convolve(sk, np.ones((3, 3), np.uint8), mode="constant") - sk  # 8-neighbour count

    records = []
    for i in range(skel_obj.n_paths):
        path_coords = skel_obj.path_coordinates(i)
        rows = path_coords[:, 0].astype(int)
        cols = path_coords[:, 1].astype(int)

        if len(rows) < 2:
            continue

        # Trim hook artifacts from free ends (degree-1 tips); keep junction ends intact.
        if trim_px and len(rows) > 2 * trim_px + 1:
            if deg[rows[0], cols[0]] <= 1:
                rows, cols = rows[trim_px:], cols[trim_px:]
            if deg[rows[-1], cols[-1]] <= 1:
                rows, cols = rows[:-trim_px], cols[:-trim_px]

        xs, ys = rio.transform.xy(transform, rows, cols)
        coords = list(zip(xs, ys))

        line_codes = np.unique(codes[rows, cols])
        line_codes = line_codes[line_codes != 0]

        rec = {
            "geometry": LineString(coords),
            "score_mean": float(score[rows, cols].mean()),
            "tpi_mean": float(tpi[rows, cols].mean()),
            "depth_mean": float(depth[rows, cols].mean()),
            "width_mean": float(width[rows, cols].mean()),
            "mound_height_mean": float(mound_height[rows, cols].mean()),
            "mound_vol_density_mean": float(mound_vol_density[rows, cols].mean()),
            "arealdekkekode": " / ".join(str(c) for c in line_codes),
        }
        for cls, band_data in pred_bands.items():
            rec[f"{cls}_mean"] = float(band_data[rows, cols].mean())
        if disagreement is not None:
            rec[MI_COLUMN] = float(disagreement[rows, cols].mean())
        records.append(rec)
    return records


def process_tile(
    pred_src,
    dtm_src,
    dtm50_src,
    mi_src,
    tile_row,
    tile_col,
    tile_size,
    overlap,
    grunnkart_file,
    mound_baseline_m=MOUND_BASELINE_M,
):
    h, w = pred_src.height, pred_src.width

    # Extended window (tile + overlap)
    ext_col = max(0, tile_col - overlap)
    ext_row = max(0, tile_row - overlap)
    ext_w = min(w - ext_col, tile_size + 2 * overlap)
    ext_h = min(h - ext_row, tile_size + 2 * overlap)
    ext_win = Window(ext_col, ext_row, ext_w, ext_h)

    # Read per-band predictions and sum them
    pred_bands = {}
    raw_sum = np.zeros((ext_h, ext_w), dtype=np.float32)
    pred_combined = np.zeros((ext_h, ext_w), dtype=np.float32)
    for cls, band in BANDS_MAPPING.items():
        raw = pred_src.read(band, window=ext_win)
        raw_clean = np.where(raw == 255, 0, raw).astype(np.float32)
        raw_sum += raw_clean
        band_pred = raw_clean / 100.0
        pred_bands[cls] = band_pred
        pred_combined += band_pred

    # Most of the raster is sea or outside Norway: stop before touching the DTMs or Grunnkart
    corridor = raw_sum > CORRIDOR_THRESH
    if not corridor.any():
        return []

    ext_transform = pred_src.window_transform(ext_win)
    ext_bounds = rio.windows.bounds(ext_win, pred_src.transform)

    # Corridor: sum of raw bands > threshold, restricted to Grunnkart forest/mire and
    # away from (buffered) built-up/agriculture land cover.
    lc_mask, lc_codes = landcover_mask(ext_bounds, corridor.shape, ext_transform, grunnkart_file)
    corridor &= lc_mask

    if corridor.sum() == 0:
        return []

    dtm = read_dtm_window(pred_src, dtm_src, ext_win).astype(np.float32)

    # Multiscale TPI: mean across scales (negative = tpi, positive = ridge)
    tpi = np.zeros_like(dtm, dtype=np.float32)
    for sigma in TPI_SIGMAS:
        dtm_smooth = gaussian_filter(dtm, sigma=sigma)
        tpi += dtm - dtm_smooth
    tpi /= len(TPI_SIGMAS)
    # negate so ditches are positive, ridges negative
    tpi = -tpi

    # Ditch depth & width (m): computed on the 50cm DTM (nodata holes filled from the
    # 1m DTM) at native resolution, then max-resampled to this 1m grid so the fine
    # trench detail survives. See depth_width() for the method.
    dtm50, tr50, res50 = read_dtm50_filled(dtm50_src, dtm, ext_bounds)
    depth, width = depth_width(dtm50, tr50, res50, ext_transform, (ext_h, ext_w), dtm50_src.crs)
    mound_height, mound_vol_density = mound_stats(
        dtm50, tr50, res50, ext_transform, (ext_h, ext_w), dtm50_src.crs, mound_baseline_m
    )

    # Score = combined prediction * TPI (peaks where both agree)
    score = pred_combined * tpi
    score[~corridor] = 0

    # Smooth score to suppress noise and reduce spurious loops
    score = gaussian_filter(score, sigma=SCORE_SMOOTH)

    # Threshold score and skeletonize
    cand = skeletonize(score > SCORE_THRESH)

    if cand.sum() == 0:
        return []

    disagreement = None
    if mi_src is not None:
        mi = mi_src.read(1, window=ext_win)
        disagreement = np.where(mi == 255, 0, mi).astype(np.float32)

    records = vectorize(
        cand,
        score,
        tpi,
        depth,
        width,
        mound_height,
        mound_vol_density,
        lc_codes,
        pred_bands,
        disagreement,
        ext_transform,
        ENDPOINT_TRIM,
    )
    if not records:
        return []

    # Clip to tile interior
    inner_w = min(tile_size, w - tile_col)
    inner_h = min(tile_size, h - tile_row)
    inner_t = pred_src.window_transform(Window(tile_col, tile_row, inner_w, inner_h))
    px, py = inner_t.a, abs(inner_t.e)
    tile_bounds = box(inner_t.c, inner_t.f - inner_h * py, inner_t.c + inner_w * px, inner_t.f)

    clipped = []
    for rec in records:
        geom = rec["geometry"].intersection(tile_bounds)
        if geom.is_empty:
            continue
        if geom.geom_type == "LineString" and len(list(geom.coords)) >= 2:
            clipped.append({**rec, "geometry": geom})
        elif geom.geom_type == "MultiLineString":
            for part in geom.geoms:
                if len(list(part.coords)) >= 2:
                    clipped.append({**rec, "geometry": part})
    return clipped
