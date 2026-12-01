"""grofter.predict.run: the prediction of an area, from the orthophoto and the 50 cm DTM to the 1 m rasters."""

from __future__ import annotations

import time
from pathlib import Path

import rasterio
import shapely
import torch
from loguru import logger

from .ensemble import ensemble_probs, normalized_entropy, normalized_mi
from .inputs import WindowDataset, WindowReader, collate
from .model import load_model
from .transforms import LocalReliefModel, normalize_rgb
from .windows import RESOLUTION, blend_weights, dtm_origin, select_windows, snap_out
from .writer import BlendRaster

DTM_NODATA = -100.0  # fill value of the DTM outside its extent (nodata of the 2026 DTM VRT)
DEFAULTS = {
    "device": "auto",
    "batch_size": 8,
    "num_workers": 4,
    "threads": None,
    "window": 4096,
    "overlap": 120,
    "entropy": False,
    "tf32": True,
}


def _section(cfg: dict) -> dict:
    """The ``predict:`` section of a full config, or the section itself."""
    p = cfg.get("predict", cfg) if isinstance(cfg, dict) else None
    if not isinstance(p, dict):
        raise TypeError("config has no predict section")
    missing = [k for k in ("models", "ortho", "dtm50") if not p.get(k)]
    if missing:
        raise ValueError(f"predict: missing {', '.join(missing)}")
    return {**DEFAULTS, **p}


def resolve_device(device: str) -> torch.device:
    if device == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("predict.device is cuda but no GPU is available")
    if device not in ("cpu", "cuda"):
        raise ValueError(f"predict.device must be auto, cpu or cuda, got {device!r}")
    return torch.device(device)


def read_aoi(aoi):
    """AOI as a GeoDataFrame in EPSG:25833: a vector file (all its features), or [minx, miny, maxx, maxy]."""
    import geopandas as gpd
    import shapely

    if isinstance(aoi, list | tuple) and len(aoi) == 4:
        return gpd.GeoDataFrame(geometry=[shapely.box(*map(float, aoi))], crs=25833)
    gdf = gpd.read_file(aoi)
    if gdf.crs is None:
        raise ValueError(f"{aoi} has no CRS")
    return gdf.to_crs(25833)[[gdf.geometry.name]]


def run(
    cfg: dict,
    out_dir: Path | str | None = None,
    aoi=None,
    device: str | None = None,
) -> dict[str, Path]:
    """Predict ditches and streams over ``aoi`` and write the 1 m rasters to ``out_dir``.

    ``cfg`` is the whole config or its ``predict:`` section (keys in grofter.predict). ``out_dir`` defaults to
    ``predict.out_dir``, else ``<paths.out_dir>/prediksjon``; ``aoi`` to ``predict.aoi``, else ``paths.aoi``;
    ``device`` to ``predict.device``. The rasters cover the AOI's bounding box (within the DTM) on a 1 m grid of
    2 x 2 DTM pixels:
      grofter_pred_raw.tif            3 bands bakgrunn, grøft, bekk: probability 0-100, nodata 255
      grofter_pred_normalized_mi.tif  normalized MI 0-100, nodata 255
      grofter_pred_normalized_entropy.tif (with predict.entropy: true)
    Returns {"raw": path, "normalized_mi": path[, "normalized_entropy": path]}.
    """
    p = _section(cfg)
    cfg_paths = (cfg.get("paths") or {}) if "predict" in cfg else {}
    if out_dir is None:
        out_dir = p.get("out_dir") or (Path(cfg_paths["out_dir"]) / "prediksjon" if cfg_paths.get("out_dir") else None)
    if out_dir is None:
        raise ValueError("no output folder: pass out_dir or set predict.out_dir")
    out_dir = Path(out_dir)
    if aoi is None:
        aoi = p.get("aoi") or cfg_paths.get("aoi")
    if aoi is None:
        raise ValueError("no area: pass aoi or set predict.aoi")
    dev = resolve_device(device or p["device"])
    if dev.type == "cuda":
        # TF32 tensor cores (as in the 2026 run; faster, slightly coarser than float32) and cuDNN autotuning.
        torch.backends.cuda.matmul.allow_tf32 = bool(p["tf32"])
        torch.backends.cudnn.allow_tf32 = bool(p["tf32"])
        torch.backends.cudnn.benchmark = True
    if p["threads"]:
        torch.set_num_threads(int(p["threads"]))
    t0 = time.perf_counter()

    with rasterio.open(p["dtm50"]) as src:
        origin = dtm_origin(src.transform)
    ortho = WindowReader(p["ortho"], origin)
    dtm = WindowReader(p["dtm50"], origin, nodata=DTM_NODATA)
    cover = shapely.union_all(read_aoi(aoi).geometry.values)
    for b in (dtm.bounds(), ortho.bounds()):
        cover = shapely.intersection(cover, shapely.box(*b))
    if cover.is_empty:
        raise ValueError("no prediction windows: the AOI does not overlap the orthophoto and the DTM")
    grid = snap_out(cover.bounds, origin, RESOLUTION)
    windows = select_windows(cover, grid, p["window"], p["overlap"])
    logger.info(
        f"predict: {len(windows)} windows of {p['window'] // 2} m, output {grid.width} x {grid.height} px, device {dev}"
    )

    models = [load_model(m, dev) for m in p["models"]]
    lrm = LocalReliefModel().to(dev)
    weights = blend_weights(p["window"], p["overlap"])

    measures = ["normalized_mi"] + (["normalized_entropy"] if p["entropy"] else [])
    n_cls = 3
    out_dir.mkdir(parents=True, exist_ok=True)
    blend = BlendRaster(out_dir / ".blend_tmp" / "grofter_pred.blend.tif", grid, n_cls + len(measures) + 1)

    loader = torch.utils.data.DataLoader(
        WindowDataset(windows, ortho, dtm),
        batch_size=int(p["batch_size"]),
        num_workers=int(p["num_workers"]),
        collate_fn=collate,
        shuffle=False,
    )
    done = 0
    with torch.no_grad():
        for batch in loader:
            rgb = normalize_rgb(batch["rgb"].to(dev))
            relief = lrm(batch["dtm"].to(dev), mask=batch["dtm_mask"].to(dev))
            mean, probs = ensemble_probs([m(rgb, relief) for m in models])
            bands = [mean, normalized_mi(mean, probs)]
            if p["entropy"]:
                bands.append(normalized_entropy(mean))
            stacked = torch.cat(bands, dim=1).float().cpu().numpy()
            for b, k in enumerate(batch["k"]):
                blend.add(windows[k], stacked[b], weights)
            done += len(batch["k"])
            logger.info(f"predict: {done}/{len(windows)} windows ({time.perf_counter() - t0:.0f} s)")

    paths = {"raw": out_dir / "grofter_pred_raw.tif"}
    outputs = [(paths["raw"], "probs", 0, n_cls)]
    for b, name in enumerate(measures):
        paths[name] = out_dir / f"grofter_pred_{name}.tif"
        outputs.append((paths[name], "uncertainty", n_cls + b, 1))
    blend.finalize(outputs)
    blend.close()
    try:
        blend.path.parent.rmdir()
    except OSError:
        pass
    logger.info(f"predict: wrote {', '.join(str(v) for v in paths.values())} ({time.perf_counter() - t0:.0f} s)")
    return paths
