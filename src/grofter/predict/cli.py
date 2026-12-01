"""`grofter predict`: the click command (registered in grofter.cli)."""

from __future__ import annotations

from pathlib import Path

import click


def _aoi(value: str | None):
    """A vector file, or 'minx,miny,maxx,maxy' in EPSG:25833."""
    if value is None:
        return None
    parts = value.split(",")
    if len(parts) == 4:
        try:
            return [float(v) for v in parts]
        except ValueError:
            pass
    path = Path(value)
    if not path.exists():
        raise click.BadParameter(f"{value} is neither a file nor minx,miny,maxx,maxy")
    return path


@click.command("predict")
@click.option(
    "-c",
    "--config",
    "config_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default="config/config.yaml",
    show_default=True,
    help="Config file (keys under predict:).",
)
@click.option(
    "--aoi", default=None, help="Area: polygon file or minx,miny,maxx,maxy (EPSG:25833); default predict.aoi."
)
@click.option(
    "--out-dir", type=click.Path(file_okay=False, path_type=Path), default=None, help="Default predict.out_dir"
)
@click.option("--device", type=click.Choice(["auto", "cpu", "cuda"]), default=None, help="Default predict.device.")
def predict_cmd(config_path: Path, aoi: str | None, out_dir: Path | None, device: str | None) -> None:
    """Ditch/stream probabilities and uncertainty (1 m rasters) from the orthophoto and the 50 cm DTM."""
    import yaml

    from . import run

    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    paths = run(cfg, out_dir, aoi=_aoi(aoi), device=device)
    for kind, path in paths.items():
        click.echo(f"{kind}: {path}")
