"""Delivered field lists and their order, rounding check, and the QGIS styles of the delivery."""

import sqlite3

import geopandas as gpd
import numpy as np
import pytest
import shapely

from grofter import delivery as D
from grofter.lines.styled import STYLES, qml

GROFTER = [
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
    "kronedekning",
    "veg_hoyde_m",
    "laser_prj",
    "laser_aar",
    "laser_pkt",
]
BEKKER = GROFTER[:8] + ["laser_prj", "laser_aar", "laser_pkt"]
FLATER = [
    "arealdekkeniva1",
    "grunnforhold",
    "areal_ha",
    "groft_lengden",
    "tetthet_m_ha",
    "dybde",
    "bredde",
    "volum",
    "sannsynlighet",
    "usikkerhet",
    "kronedekning",
    "veg_hoyde_m",
    "naer_groft_andel",
    "tetthetsklasse",
    "ruhet",
]
_EACH = [
    "areal_ha",
    "groft_km",
    "tetthet_m_ha",
    "sikker_groft_km",
    "naer_groft_ha",
    "naer_groft_andel",
    "dybde",
    "bredde",
    "volum",
    "sannsynlighet",
    "usikkerhet",
    "kronedekning",
    "veg_hoyde_m",
]
KOMMUNER = (
    ["kommunenummer", "kommunenavn", "fylkesnummer", "fylkesnavn"]
    + [f"{c}_myr" for c in _EACH]
    + ["ingen_grofter_ha_myr", "lav_tetthet_ha_myr", "middels_tetthet_ha_myr", "hoy_tetthet_ha_myr"]
    + [f"{c}_skog" for c in _EACH]
    + ["organisk_areal_ha_skog", "organisk_groft_km_skog"]
)


def test_line_fields_and_order():
    assert [b for a, b in D.LAYERS["grofter"][1]] == GROFTER
    assert [b for a, b in D.LAYERS["bekker"][1]] == BEKKER
    assert D.LAYERS["grofter"][0] == "ditch" and D.LAYERS["bekker"][0] == "stream"


def test_polygon_and_kommune_fields_and_order():
    assert D.GK_KEEP + [n for o, n in D.OURS] == FLATER
    assert D.KOM_NAMES == KOMMUNER
    assert len(D.KOM_COLS) == len(D.KOM_NAMES) == 36


def test_delivered_file_names():
    assert D.LINES_FILE == "grofter_linjer_norge_2006-2025_25833.gpkg"
    assert D.FLATER == "grofter_flater_norge_2006-2025_25833.gpkg"
    assert D.KOMMUNER == "grofter_kommuner_norge_2006-2025_25833.gpkg"


@pytest.mark.parametrize("layer", ["grofter", "bekker"])
def test_line_styles_are_the_delivered_ones(styling, layer):
    assert D.LINE_STYLES[layer][0]() == (styling / f"{layer}.qml").read_text(encoding="utf-8")


def test_polygon_styles_are_the_delivered_ones(styling):
    assert D.STYLES[D.FLATER][1]() == (styling / "flater.qml").read_text(encoding="utf-8")
    assert D.STYLES[D.KOMMUNER][1]() == (styling / "kommuner.qml").read_text(encoding="utf-8")


def test_usikkerhet_classes():
    assert [(lo, hi) for lo, hi, c, lab in D.REDS_USIKKERHET] == [(0, 1), (1, 1.5), (1.5, 2.5), (2.5, 6), (6, 100)]
    assert [(lo, hi) for lo, hi, c, lab in D.REDS_TETTHET] == [(0, 25), (25, 100), (100, 200), (200, 400), (400, 1e9)]


def test_styled_line_styles():
    q = qml(*STYLES["ditch"])
    assert 'value="31,120,180,255"' in q and 'alpha="1.0"' in q
    assert 'alpha="0.55"' in qml(*STYLES["stream"])


def _gpkg(tmp_path, values):
    f = tmp_path / "x.gpkg"
    for lay in D.LAYERS:
        g = gpd.GeoDataFrame(
            {"dybde": np.asarray(values, dtype="float32")},
            geometry=[shapely.LineString([(0, i), (1, i)]) for i in range(len(values))],
            crs="EPSG:25833",
        )
        g.to_file(f, layer=lay, driver="GPKG")
    return f


def test_check_decimals_accepts_two_decimals_as_float32(tmp_path):
    D.check_decimals(_gpkg(tmp_path, [0.56, 1.23, 45.49, 263.79]))  # float32 values of 2-decimal numbers


def test_check_decimals_rejects_three_decimals(tmp_path):
    with pytest.raises(AssertionError, match="more than 2 decimals"):
        D.check_decimals(_gpkg(tmp_path, [0.561]))


def test_styles_table(tmp_path):
    f = _gpkg(tmp_path, [1.0])
    D.write_line_styles(f)
    D.write_line_styles(f)  # replaced, not added again
    con = sqlite3.connect(f)
    rows = con.execute("SELECT f_table_name, count(*) FROM layer_styles WHERE useAsDefault = 1 GROUP BY 1").fetchall()
    con.close()
    assert sorted(rows) == [("bekker", 1), ("grofter", 1)]
