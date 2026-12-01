"""Ditch and stream prediction with the three models of 2026 (inference only).

The ensemble of three U-Nets (models/, trained with geoml on FKB-Vann ditches and streams) predicts, for every 1 m
pixel, the probability of background, ditch and stream from the 1 m orthophoto and the 50 cm DTM, plus the models'
disagreement (normalized mutual information). The models and the computation are those of the national prediction
of 2026 (geoml-predict, commit ed78c33, --method ensemble --resolution 1); the windows and the 1 m output grid are
laid out from the DTM given (windows.py), so the output lines up with the DTM whatever its grid. See docs/method.md,
«Prediksjon».

    grofter.predict.run(cfg, out_dir, aoi=None, device=None) -> {"raw": path, "normalized_mi": path}
    grofter predict -c config/config.yaml [--aoi FILE | --aoi minx,miny,maxx,maxy] [--out-dir DIR] [--device cpu]

Config keys, under ``predict:`` (paths relative to the folder the command runs in):

    predict:
      models:                      # the three weights-only model files (models/README.md)
        - models/grofter_dtm50cm_v102.pt
        - models/grofter_dtm50cm_v103.pt
        - models/grofter_dtm50cm_v104.pt
      ortho: <DATA>/ortofoto/norway_ortho_1m_25833.tif   # 1 m RGB orthophoto, 3 x uint8, nodata 0 (Norge i bilder mosaic)
      dtm50: config/dtm_norway_50cm_gapfilled_may_nov.vrt   # 50 cm DTM, north-up 0.5 m pixels, float32, nodata -100 (replace <DATA> in the VRT too)
      aoi: <DATA>/aoi/norway_outline.gpkg   # area to predict: a polygon file, or [minx, miny, maxx, maxy] in EPSG:25833
      out_dir: <OUT>/prediksjon         # gets grofter_pred_raw.tif and grofter_pred_normalized_mi.tif
      device: auto                 # auto (GPU if there is one, else CPU) | cpu | cuda
      batch_size: 8                # windows per forward pass (8 on one 96 GB GPU in 2026; 1-2 on a CPU)
      num_workers: 4               # processes reading windows (0 = read in the main process)
      threads: null                # CPU threads for torch (null = torch's default, all cores)
      window: 4096                 # window side in 0.5 m pixels (4096 = 2048 m, as in 2026); multiple of 64
      overlap: 120                 # blend ramp in 0.5 m pixels (120 = 60 m, the reach of the relief smoothing);
                                   # windows step by window - 2 * overlap
      entropy: false               # also write grofter_pred_normalized_entropy.tif
      tf32: true                   # on a GPU, TF32 tensor cores as in 2026 (false: float32, the same values as a CPU)
"""

from __future__ import annotations

from pathlib import Path


def run(cfg: dict, out_dir: Path | str | None = None, aoi=None, device: str | None = None) -> dict[str, Path]:
    """Predict over ``aoi`` and write the 1 m rasters to ``out_dir`` (see grofter.predict.pipeline.run)."""
    from .pipeline import run as _run

    return _run(cfg, out_dir, aoi=aoi, device=device)


__all__ = ["run"]
