"""The GDAL command-line tools (ogr2ogr, gdal_translate, gdaladdo, gdalbuildvrt, gdalinfo) that some steps run.

The 2026 delivery was made with the system GDAL 3.8.4 tools; any GDAL >= 3.8 on the PATH works. They get the
environment without PROJ_LIB/PROJ_DATA, so they use their own PROJ database and not the one bundled with rasterio
(see grofter/__init__.py).
"""

import os
import shutil
import subprocess

import click

# Idle CPU and IO priority for the long GDAL jobs of the raster step (shared processing server)
NICE = ["nice", "-n", "19", "ionice", "-c", "3"]


def env(**extra) -> dict:
    """Environment for a system GDAL tool."""
    e = {k: v for k, v in os.environ.items() if k not in ("PROJ_LIB", "PROJ_DATA")}
    e.update({k: str(v) for k, v in extra.items()})
    return e


def require(*tools: str) -> None:
    """Stop with a clear message if a GDAL tool is missing."""
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        raise click.ClickException(
            f"GDAL command-line tools missing on PATH: {', '.join(missing)}. Install GDAL >= 3.8 (Ubuntu: apt install gdal-bin)."
        )


def nice_prefix() -> list[str]:
    """NICE, without ionice where the system has none."""
    return NICE if shutil.which("ionice") else NICE[:3]


def run(cmd: list, **extra_env) -> None:
    """Run one GDAL tool, failing on a non-zero exit."""
    subprocess.run([str(c) for c in cmd], check=True, env=env(**extra_env))  # noqa: S603 -- our own commands
