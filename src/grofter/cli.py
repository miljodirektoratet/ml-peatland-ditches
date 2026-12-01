"""The `grofter` command: one subcommand per step, `run` to chain them, `config check` to test the inputs.

    grofter predict    -c CONFIG   prediction rasters (grofter.predict)
    grofter lines      -c CONFIG   ditch and stream lines (grofter.lines)
    grofter aggregate  -c CONFIG   polygons, kommuner and fylker (grofter.aggregate)
    grofter delivery   -c CONFIG   the delivered GeoPackages (grofter.delivery)
    grofter raster     -c CONFIG   the delivered raster (grofter.raster)
    grofter run        -c CONFIG   all of them, in this order
A step whose output exists is skipped (delete the file to make it again), so a stopped run can be started again.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import click
from loguru import logger

from . import __version__
from .config import Config, unresolved

STEPS = ("predict", "lines", "aggregate", "delivery", "raster")


def _setup_logging(verbose: bool) -> None:
    logger.remove()
    logger.add(
        sys.stderr,
        level="DEBUG" if verbose else "INFO",
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <7}</level> | {message}",
    )


def _load(config_path: Path) -> Config:
    cfg = Config.load(config_path)
    bad = [k for k, v in {"out_dir": cfg.paths.out_dir, **cfg.inputs()}.items() if unresolved(v)]
    if bad:
        raise click.ClickException(f"{config_path}: replace the placeholders <DATA>/<OUT> first ({', '.join(bad)})")
    return cfg


_config_option = click.option(
    "-c",
    "--config",
    "config_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default="config/config.yaml",
    show_default=True,
    help="Config file.",
)
_workers_option = click.option(
    "-w", "--workers", type=int, default=None, help="Worker processes; overrides the config."
)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__)
@click.option("-v", "--verbose", is_flag=True, help="Debug-level logging.")
def cli(verbose):
    """Grøfter i myr: ditches in Norwegian mires and forests, from prediction to delivery files."""
    _setup_logging(verbose)


def _predict(cfg: Config, device=None):
    from . import predict

    out_dir = Path(cfg.predict.get("out_dir") or cfg.out.pred_dir)
    done = [out_dir / "grofter_pred_raw.tif", out_dir / "grofter_pred_normalized_mi.tif"]
    if all(f.exists() for f in done):
        logger.info(f"predict: {done[0]} and {done[1].name} exist, kept")
        return
    return predict.run(cfg.raw, out_dir, device=device)


def _lines(cfg: Config, workers=None):
    from .lines import run_lines

    return run_lines(cfg, workers)


def _aggregate(cfg: Config, workers=None):
    from .aggregate import aggregate

    out = cfg.out
    if out.aggregated.exists():
        logger.info(f"aggregate: {out.aggregated} exists, kept")
        return out.aggregated
    out.aggregated.parent.mkdir(parents=True, exist_ok=True)
    p = cfg.paths
    aggregate(
        out.styled, p.aoi, p.dtm_1m, p.grunnkart, out.aggregated, workers or cfg.aggregate.workers, p.kommuner, p.fylker
    )
    return out.aggregated


def _delivery(cfg: Config, workers=None):
    from .delivery import run_delivery

    return run_delivery(cfg, workers)


def _raster(cfg: Config):
    from .raster import run_raster

    return run_raster(cfg)


def _step(name: str, fn, cfg: Config, **kw):
    t = time.time()
    logger.info(f"── {name}")
    fn(cfg, **kw)
    logger.info(f"── {name} done in {time.time() - t:.0f} s")


# the prediction command (inference only; torch is imported when it runs)
from .predict.cli import predict_cmd  # noqa: E402

cli.add_command(predict_cmd, name="predict")


@cli.command()
@_config_option
@_workers_option
def lines(config_path, workers):
    """Ditch and stream lines from the prediction rasters, the DTMs, Grunnkart, the CHM and the laser metadata."""
    _step("lines", _lines, _load(config_path), workers=workers)


@cli.command()
@_config_option
@_workers_option
def aggregate(config_path, workers):
    """Ditch lines summed per forest/mire polygon of Grunnkart, per kommune and per fylke."""
    _step("aggregate", _aggregate, _load(config_path), workers=workers)


@cli.command()
@_config_option
@_workers_option
def delivery(config_path, workers):
    """The delivered GeoPackages: lines, polygons and kommuner, with QGIS styles."""
    _step("delivery", _delivery, _load(config_path), workers=workers)


@cli.command()
@_config_option
def raster(config_path):
    """The delivered raster: 5-band Cloud Optimized GeoTIFF with laser year and alpha, and its two QGIS styles."""
    _step("raster", _raster, _load(config_path))


@cli.command()
@_config_option
@click.option("--from", "from_step", type=click.Choice(STEPS), default=STEPS[0], show_default=True)
@click.option("--to", "to_step", type=click.Choice(STEPS), default=STEPS[-1], show_default=True)
def run(config_path, from_step, to_step):
    """Every step, or a slice of them: predict -> lines -> aggregate -> delivery -> raster."""
    cfg = _load(config_path)
    lo, hi = STEPS.index(from_step), STEPS.index(to_step)
    if lo > hi:
        raise click.BadParameter(f"--from {from_step} comes after --to {to_step}")
    fns = {"predict": _predict, "lines": _lines, "aggregate": _aggregate, "delivery": _delivery, "raster": _raster}
    t = time.time()
    for name in STEPS[lo : hi + 1]:
        _step(name, fns[name], cfg)
    logger.info(f"all steps done in {time.time() - t:.0f} s: {cfg.out.root}")


@cli.group()
def config():
    """Inspect the configuration."""


@config.command("check")
@_config_option
def config_check(config_path):
    """Check that every input of the config exists (takes seconds)."""
    cfg = Config.load(config_path)
    problems = []
    entries = {**cfg.inputs()}
    for k in ("ortho", "dtm50", "aoi"):
        if isinstance(cfg.predict.get(k), str):
            entries[f"predict.{k}"] = Path(cfg.predict[k])
    entries.update({f"predict.models[{i}]": Path(m) for i, m in enumerate(cfg.predict.get("models", []))})
    for name, path in entries.items():
        if path is None:
            click.echo(f"  - {name:<28} not configured (optional)")
        elif unresolved(path):
            click.echo(f"  ✗ {name:<28} placeholder: {path}")
            problems.append(name)
        elif Path(path).exists():
            click.echo(f"  ✓ {name:<28} {path}")
        else:
            click.echo(f"  ✗ {name:<28} MISSING {path}")
            problems.append(name)
    if unresolved(cfg.paths.out_dir):
        click.echo(f"  ✗ {'out_dir':<28} placeholder: {cfg.paths.out_dir}")
        problems.append("out_dir")
    if problems:
        raise SystemExit(f"{len(problems)} problem(s): {', '.join(problems)}")
    click.echo("\nAll inputs found.")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
