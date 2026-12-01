"""Typed configuration (config/*.yaml) and the output layout.

Only two kinds of value live in the YAML: where the inputs are (``paths``) and how a step is run (workers, tile size,
the spoil-mound floor of the 2026 run, ...). Method constants (thresholds, windows, classes, field lists, styles) are
code, next to the step that uses them. The output files are named here, from ``paths.out_dir``.
Relative paths are relative to the folder the command is run from (the repository root).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

PLACEHOLDERS = ("<DATA>", "<OUT>")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LaserPaths(_Model):
    """The laser metadata behind the 50 cm terrain model (laser project, year and point density per line)."""

    tile_sources: Path
    footprints_march: Path
    footprints_april: Path
    footprints_v2_oct: Path
    footprints_v2_nov: Path
    footprints_all: Path
    nhm_prosjektdekning: Path

    def footprints(self) -> dict[str, Path]:
        """The four footprint files, by the key used in the column `footprints` of tile_sources."""
        return {
            "march": self.footprints_march,
            "april": self.footprints_april,
            "v2_oct": self.footprints_v2_oct,
            "v2_nov": self.footprints_v2_nov,
        }


class Paths(_Model):
    out_dir: Path
    pred_raw: Path
    pred_mi: Path
    dtm_1m: Path
    dtm_50cm: Path
    chm: Path
    chm_flags: Path | None = None
    grunnkart: Path
    kommuner: Path
    fylker: Path
    aoi: Path
    lines_aoi: Path | None = None
    lines_to_remove: Path
    laser: LaserPaths

    @property
    def chm_flags_file(self) -> Path:
        """The CHM's flags raster: given, or <chm>_flags.tif next to the CHM (as in 2026)."""
        return self.chm_flags or Path(str(self.chm).replace(".tif", "_flags.tif"))


class LinesSettings(_Model):
    workers: int = 1
    tile_size: int = 4096
    mound_baseline_m: float = 18.0


class AggregateSettings(_Model):
    workers: int = 1


class DeliverySettings(_Model):
    workers: int = 8


class RasterSettings(_Model):
    threads: int = 4
    processes: int = 8
    cachemax: int = 2048
    zstd_level: int = 9
    min_free_gb: float = 100.0
    checks: int = 40


class Outputs:
    """Every file the chain writes, under paths.out_dir."""

    def __init__(self, out_dir: Path):
        self.root = Path(out_dir)
        self.pred_dir = self.root / "prediksjon"
        self.lines_dir = self.root / "linjer"
        self.skeleton = self.lines_dir / "grofter_pred_raw_skeletonized_mounds.gpkg"
        self.styled = self.lines_dir / "grofter_lines_styled.gpkg"
        self.aggregated = self.root / "flater" / "grofter_pred_mounds_aggregated.gpkg"
        self.fylker_csv = self.aggregated.with_name(self.aggregated.stem + "_fylker.csv")
        self.delivery_gpkg = self.root / "leveranse" / "grofter_norge_gpkg"
        self.delivery_tif = self.root / "leveranse" / "grofter_norge_geotiff"
        self.raster_work = self.root / "raster_arbeid"
        self.year_raster = self.raster_work / "laseraar_50m.tif"


class Config(_Model):
    crs: str = "EPSG:25833"
    paths: Paths
    lines: LinesSettings = Field(default_factory=LinesSettings)
    aggregate: AggregateSettings = Field(default_factory=AggregateSettings)
    delivery: DeliverySettings = Field(default_factory=DeliverySettings)
    raster: RasterSettings = Field(default_factory=RasterSettings)
    # Settings of the prediction (grofter.predict); validated there.
    predict: dict[str, Any] = Field(default_factory=dict)

    raw: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @classmethod
    def load(cls, path: Path | str) -> Config:
        with Path(path).open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        cfg = cls.model_validate(data)
        cfg.raw = data
        return cfg

    @property
    def out(self) -> Outputs:
        return Outputs(self.paths.out_dir)

    def inputs(self) -> dict[str, Path | None]:
        """Every input file by its config key (for `grofter config check`)."""
        p = self.paths
        d = {
            k: getattr(p, k)
            for k in (
                "pred_raw",
                "pred_mi",
                "dtm_1m",
                "dtm_50cm",
                "chm",
                "grunnkart",
                "kommuner",
                "fylker",
                "aoi",
                "lines_aoi",
                "lines_to_remove",
            )
        }
        d["chm_flags"] = p.chm_flags_file
        d.update({f"laser.{k}": v for k, v in p.laser.model_dump().items()})
        return d


def unresolved(path: Path | str | None) -> bool:
    """True if a path still holds a <DATA>/<OUT> placeholder."""
    return path is not None and any(ph in str(path) for ph in PLACEHOLDERS)
