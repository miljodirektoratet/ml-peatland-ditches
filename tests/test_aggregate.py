"""Density classes and the kommune/fylke sums."""

import numpy as np
import pandas as pd

from grofter import aggregate as A


def test_density_class_limits():
    dens = pd.Series([0.0, 0.01, 99.99, 100.0, 399.99, 400.0, 1000.0, 50.0, np.nan])
    mire = pd.Series([True] * 7 + [False, False])
    got = A.density_class(dens, mire).tolist()
    assert got[:7] == [
        "ingen påviste grøfter",
        "lav grøftetetthet",
        "lav grøftetetthet",
        "middels grøftetetthet",
        "middels grøftetetthet",
        "høy grøftetetthet",
        "høy grøftetetthet",
    ]
    assert pd.isna(got[7]) and pd.isna(got[8])  # forest, and mires under 0.1 ha, get no class


def test_constants_of_the_2026_run():
    assert A.DENSITY_LIMITS == (100.0, 400.0)
    assert A.NEAR_DITCH_M == 25.0 and A.LOW_CONF == 0.5 and A.MIN_DENSITY_AREA_HA == 0.1
    assert A.INCLUDE_CODES == (31, 32, 33, 34, 35, 60, 61, 62, 63, 64, 65)
    assert A.MIRE_CODES == (60, 61, 62, 63, 64, 65)


def _polys():
    return pd.DataFrame(
        {
            "arealdekkekode": ["60", "61", "31", "32", "62"],
            "grunnforhold": ["organiskeJordlag", "jorddekt", "organiskeJordlag", "jorddekt", "jorddekt"],
            "kommunenummer": ["3421", "3421", "3421", "3420", "3420"],
            "area_ha": [10.0, 2.0, 5.0, 4.0, 1.0],
            "ditch_length_m": [1000.0, 0.0, 500.0, 200.0, 0.0],
            "L_sure": [600.0, 0.0, 500.0, 0.0, 0.0],
            "near_ditch_share": [0.5, 0.0, 0.2, 0.1, 0.0],
            "ditch_v_m3": [100.0, 0.0, 40.0, 10.0, 0.0],
            "mound_v_m3": [50.0, 0.0, 20.0, 5.0, 0.0],
            "depth_mean": [0.6, np.nan, 0.8, 0.5, np.nan],
            "density_class": ["middels grøftetetthet", "ingen påviste grøfter", None, None, "ingen påviste grøfter"],
        }
    )


def test_admin_summary_sums_and_means():
    p = _polys()
    s = A.admin_summary(p, p["kommunenummer"])
    t = s.loc["3421"]
    assert t["area_ha_myr"] == 12.0 and t["ditch_km_myr"] == 1.0
    assert t["density_m_ha_myr"] == 1000.0 / 12.0
    assert t["ditch_sure_km_myr"] == 0.6
    assert t["near_ditch_ha_myr"] == 5.0 and t["near_ditch_share_myr"] == 5.0 / 12.0
    assert t["depth_mean_myr"] == 0.6  # length-weighted, empty values left out
    assert t["middels_tetthet_ha_myr"] == 10.0 and t["ingen_grofter_ha_myr"] == 2.0 and t["hoy_tetthet_ha_myr"] == 0.0
    assert t["organisk_area_ha_skog"] == 5.0 and t["organisk_ditch_km_skog"] == 0.5
    u = s.loc["3420"]
    assert u["area_ha_skog"] == 4.0 and u["organisk_area_ha_skog"] == 0.0
    assert u["ingen_grofter_ha_myr"] == 1.0
    assert np.isnan(u["depth_mean_myr"])  # no ditch in the mire of 3420: empty, not 0


def test_admin_summary_whole_country_row():
    p = _polys()
    s = A.admin_summary(p, pd.Series("Norge", index=p.index))
    assert s.loc["Norge", "area_ha_myr"] == 13.0 and s.loc["Norge", "area_ha_skog"] == 9.0
