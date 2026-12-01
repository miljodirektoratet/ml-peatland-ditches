"""The line step: prediction rasters + terrain -> ditch and stream lines.

1. skeletonize (tiles.py, graph.py, skeletonize.py): lines with probability, uncertainty, depth, width, volume and
   spoil mounds, in <out>/linjer/grofter_pred_raw_skeletonized_mounds.gpkg
2. vegetation along the ditch lines (grofter.vegetation) and laser project per line (grofter.laser), written into
   that file before it gets its final name
3. styled.py: split into the layers ditch and stream, minus the lines in lines_to_remove.csv, with QGIS styles:
   <out>/linjer/grofter_lines_styled.gpkg
"""

from loguru import logger

from .. import laser, vegetation
from .skeletonize import LineInputs, skeletonize_lines
from .styled import make_styled


def run_lines(cfg, workers=None):
    """Both line files of the config; a finished file is kept (delete it to run its part again)."""
    p, out = cfg.paths, cfg.out
    workers = workers or cfg.lines.workers
    inputs = LineInputs(
        pred_file=str(p.pred_raw),
        mi_file=str(p.pred_mi) if p.pred_mi else None,
        dtm_file=str(p.dtm_1m),
        dtm50_file=str(p.dtm_50cm),
        grunnkart_file=str(p.grunnkart),
        tile_size=cfg.lines.tile_size,
        mound_baseline_m=cfg.lines.mound_baseline_m,
    )

    def finish(path, spool):
        vegetation.add_vegetation(path, spool, workers, p.chm, p.chm_flags_file)
        laser.add_laser_metadata(path, p.laser)

    if out.skeleton.exists():
        logger.info(f"lines: {out.skeleton} exists, kept")
    else:
        skeletonize_lines(inputs, out.skeleton, aoi_path=p.lines_aoi, workers=workers, finish=finish)
    if out.styled.exists():
        logger.info(f"lines: {out.styled} exists, kept")
    elif out.skeleton.exists():
        make_styled(out.skeleton, out.styled, p.lines_to_remove)
    return out.styled
