"""The whole chain on the small test area in data/testomraade/.

Runs exactly what the README gives users for the test area, `grofter run -c config/testomraade.yaml`, on a copy of that
config whose output folders point into a temporary folder. `run` makes the prediction from the orthophoto placeholder
(CPU) and the lines, polygons, kommuner, delivery files and raster from the clip of the national prediction of 2026.
Checks that every step wrote its files, and that every delivered product exists, has rows, is in EPSG:25833, has valid
geometry and carries computed values in its key columns. About a minute.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pyogrio
import pytest
import rasterio as rio
import shapely
import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "testomraade"
CONFIG = ROOT / "config" / "testomraade.yaml"
BIN = Path(sys.executable).parent

LINES = "grofter_linjer_norge_2006-2025_25833.gpkg"
FLATER = "grofter_flater_norge_2006-2025_25833.gpkg"
KOMMUNER = "grofter_kommuner_norge_2006-2025_25833.gpkg"
TIF = "grofter_sannsynlighet_norge_2006-2025_25833"

# delivered file, layer: columns that must carry values (all rows, or at least some)
PRODUCTS = {
    (LINES, "grofter"): {
        "all": [
            "type",
            "arealdekkekode",
            "groft_sanns",
            "bekk_sanns",
            "usikkerhet",
            "dybde",
            "bredde",
            "lengden",
            "volum",
            "groft_vol_m",
            "voll_hoyde",
            "voll_volum",
            "laser_prj",
            "laser_aar",
            "laser_pkt",
        ],
        "some": ["kronedekning", "veg_hoyde_m"],
    },
    (LINES, "bekker"): {
        "all": ["type", "groft_sanns", "bekk_sanns", "usikkerhet", "dybde", "bredde", "lengden"],
        "some": [],
    },
    (FLATER, "flater"): {
        "all": [
            "arealdekkeniva1",
            "grunnforhold",
            "areal_ha",
            "groft_lengden",
            "sannsynlighet",
            "usikkerhet",
            "naer_groft_andel",
        ],
        "some": ["tetthet_m_ha", "tetthetsklasse", "dybde", "bredde", "volum", "kronedekning", "ruhet"],
    },
    (KOMMUNER, "kommuner"): {
        "all": [
            "kommunenummer",
            "kommunenavn",
            "fylkesnummer",
            "fylkesnavn",
            "areal_ha_myr",
            "groft_km_myr",
            "tetthet_m_ha_myr",
            "areal_ha_skog",
            "groft_km_skog",
            "tetthet_m_ha_skog",
        ],
        "some": [
            "sikker_groft_km_myr",
            "naer_groft_ha_myr",
            "ingen_grofter_ha_myr",
            "middels_tetthet_ha_myr",
            "dybde_myr",
            "volum_myr",
            "dybde_skog",
            "volum_skog",
            "organisk_areal_ha_skog",
            "organisk_groft_km_skog",
        ],
    },
}

pytestmark = pytest.mark.skipif(not DATA.exists(), reason="data/testomraade/ is not present")


def _run(args, tmp_path):
    done = subprocess.run(  # noqa: S603 -- our own command, no shell
        [str(a) for a in args], cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, check=False
    )
    (tmp_path / "log.txt").open("a").write(done.stdout + done.stderr)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("integrasjon")
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    cfg["paths"]["out_dir"] = str(tmp / "run")  # the prediction goes to <out_dir>/prediksjon
    config = tmp / "testomraade.yaml"
    config.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    _run([BIN / "grofter", "run", "-c", config], tmp)
    return tmp / "run"


def test_every_step_wrote_its_files(out):
    for f in (
        "prediksjon/grofter_pred_raw.tif",
        "prediksjon/grofter_pred_normalized_mi.tif",
        "linjer/grofter_pred_raw_skeletonized_mounds.gpkg",
        "linjer/grofter_lines_styled.gpkg",
        "flater/grofter_pred_mounds_aggregated.gpkg",
        "flater/grofter_pred_mounds_aggregated_fylker.csv",
        f"leveranse/grofter_norge_gpkg/{LINES}",
        f"leveranse/grofter_norge_gpkg/{FLATER}",
        f"leveranse/grofter_norge_gpkg/{KOMMUNER}",
        "leveranse/grofter_norge_gpkg/SHA256SUMS.txt",
        *(f"leveranse/grofter_norge_gpkg/styling/{s}.qml" for s in ("grofter", "bekker", "flater", "kommuner")),
        "raster_arbeid/laseraar_50m.tif",
        f"leveranse/grofter_norge_geotiff/{TIF}.tif",
        f"leveranse/grofter_norge_geotiff/{TIF}.qml",
        f"leveranse/grofter_norge_geotiff/{TIF}_laseraar.qml",
        "leveranse/grofter_norge_geotiff/SHA256SUMS.txt",
    ):
        assert (out / f).exists(), f
    assert not list(out.rglob("*.spool")), "a spool folder was left behind"


def test_prediction_rasters(out):
    """`grofter predict` ran (from the orthophoto placeholder, so only the format is checked)."""
    with (
        rio.open(out / "prediksjon" / "grofter_pred_raw.tif") as r,
        rio.open(out / "prediksjon" / "grofter_pred_normalized_mi.tif") as m,
    ):
        assert r.count == 3 and m.count == 1 and r.dtypes[0] == m.dtypes[0] == "uint8"
        assert r.crs.to_epsg() == 25833 and r.res == (1.0, 1.0)
        assert r.transform == m.transform and r.shape == m.shape
        a = r.read()
        assert ((a <= 100) | (a == 255)).all() and (a < 255).any()
        with rio.open(DATA / "prediksjon" / "20261123_rgb-dtm50_grofter_pred_raw.tif") as d:
            assert (r.transform, r.shape) == (d.transform, d.shape)  # the grid of the national prediction


@pytest.mark.parametrize(("name", "layer"), list(PRODUCTS))
def test_delivered_product(out, name, layer):
    path = out / "leveranse" / "grofter_norge_gpkg" / name
    gdf = pyogrio.read_dataframe(path, layer=layer)
    assert len(gdf) > 0
    assert gdf.crs is not None and gdf.crs.to_epsg() == 25833
    assert gdf.geometry.notna().all() and shapely.is_valid(gdf.geometry.values).all()
    for c in PRODUCTS[(name, layer)]["all"]:
        assert gdf[c].notna().all(), f"{layer}.{c} has empty values"
    for c in PRODUCTS[(name, layer)]["some"]:
        assert gdf[c].notna().any(), f"{layer}.{c} is all empty"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    qml = con.execute(
        "SELECT styleQML FROM layer_styles WHERE f_table_name = ? AND useAsDefault = 1", (layer,)
    ).fetchone()
    con.close()
    assert qml and qml[0].startswith("<!DOCTYPE qgis"), f"no default style for {layer}"


def test_delivered_lines_have_both_land_covers_and_the_density_classes(out):
    g = pyogrio.read_dataframe(out / "leveranse" / "grofter_norge_gpkg" / LINES, layer="grofter", read_geometry=False)
    codes = {int(c) for v in g["arealdekkekode"] for c in v.split(" / ")}
    assert codes & {31, 32, 33, 34, 35} and codes & {60, 61, 62, 63, 64, 65}
    assert g["laser_prj"].nunique() >= 2
    f = pyogrio.read_dataframe(out / "leveranse" / "grofter_norge_gpkg" / FLATER, layer="flater", read_geometry=False)
    assert set(f["arealdekkeniva1"]) == {"myr", "skog"}
    assert f["tetthetsklasse"].dropna().nunique() >= 2
    k = pyogrio.read_dataframe(
        out / "leveranse" / "grofter_norge_gpkg" / KOMMUNER, layer="kommuner", read_geometry=False
    )
    assert len(k) >= 2


def test_delivered_raster(out):
    from grofter.raster.alpha import alpha

    with rio.open(out / "leveranse" / "grofter_norge_geotiff" / f"{TIF}.tif") as d:
        assert d.count == 5 and set(d.dtypes) == {"uint8"} and d.crs.to_epsg() == 25833 and d.nodata == 255
        assert d.colorinterp[4].name == "alpha"
        assert d.descriptions[1] == "grøft (sannsynlighet 0-100)"
        assert len(d.overviews(1)) >= 1
        a = d.read()
    assert (a[:3] < 255).any(), "bands 1-3 hold no prediction"
    assert (a[3] > 0).any() and (a[3] < 255).all(), "band 4 holds no laser year"
    assert (a[4] > 0).any() and (a[4] <= 254).all(), "band 5 is empty"
    assert (a[4] == alpha(a[1], a[2])).all(), "band 5 differs from the alpha formula"
    for q in (f"{TIF}.qml", f"{TIF}_laseraar.qml"):
        assert (
            (out / "leveranse" / "grofter_norge_geotiff" / q).read_text(encoding="utf-8").startswith("<!DOCTYPE qgis")
        )


def test_checksums(out):
    """SHA256SUMS.txt in the format of sha256sum, three files per folder, all matching."""
    import hashlib

    for folder in ("grofter_norge_gpkg", "grofter_norge_geotiff"):
        d = out / "leveranse" / folder
        rows = [line.split("  ", 1) for line in (d / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 3
        for digest, name in rows:
            assert hashlib.sha256((d / name).read_bytes()).hexdigest() == digest, name
