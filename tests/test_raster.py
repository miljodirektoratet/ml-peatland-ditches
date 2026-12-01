"""Alpha formula, overview levels, year grid and the raster styles."""

import numpy as np

from grofter.raster import alpha as A
from grofter.raster import cog


def _alpha_by_hand(g, b):
    """The formula of the report, written out again without the lookup tables."""
    if g == 255:
        return 0
    ag = int(np.floor(np.interp(g, [0, 5, 25, 100], [0, 0, 255, 255]) + 0.5))
    ab = int(np.floor(np.interp(b, [0, 5, 25, 100], [0, 0, 64, 64]) + 0.5))
    return min(254, ag + ab)


def test_alpha_equals_formula_for_every_value_pair():
    g, b = np.meshgrid(np.r_[0:101, 255].astype(np.uint8), np.r_[0:101, 255].astype(np.uint8), indexing="ij")
    got = A.alpha(g, b)
    want = np.vectorize(_alpha_by_hand)(g.astype(int), b.astype(int))
    assert got.dtype == np.uint8
    assert (got == want).all()


def test_alpha_key_values():
    a = lambda g, b: int(A.alpha(np.array([g], np.uint8), np.array([b], np.uint8))[0])  # noqa: E731
    assert a(0, 0) == 0 and a(5, 5) == 0  # transparent up to 5 %
    assert a(25, 0) == 254  # a ditch is opaque from 25 % (255 capped at 254)
    assert a(15, 0) == 128  # halfway: round(127.5) = 128
    assert a(0, 25) == 64 and a(0, 100) == 64  # a stream at most 64 of 255 (25 %)
    assert a(255, 50) == 0  # no prediction: transparent
    assert A.alpha(np.full(3, 100, np.uint8), np.full(3, 100, np.uint8)).max() == 254  # never the nodata value 255


def test_alpha_band_description():
    assert A.DESC == "alfa 0-254 (grøft dekkende fra 25 %, bekk høyst 25 % dekkende)"


def test_overview_levels():
    assert cog.levels(1191261, 1492462) == [2**k for k in range(1, 13)]  # 12 levels for Norway
    assert cog.levels(1250, 1250) == [2, 4]
    assert cog.levels(400, 400) == []


def test_year_grid_of_the_national_raster():
    gt = [-77619.5, 1.0, 0.0, 7940388.0, 0.0, -1.0]
    R, c0, r0, ci, rj, nc, nr = cog.year_grid(
        gt, 1191261, 1492462, gt[:1] + [50.0, 0.0, gt[3], 0.0, -50.0], (23826, 29850)
    )
    assert (R, c0, r0, ci, rj, nc, nr) == (50.0, 0.0, 0.0, 0, 0, 23826, 29850)


def test_band_descriptions_and_colour_interpretation():
    assert len(cog.DESC) == 5 and cog.DESC[1] == "grøft (sannsynlighet 0-100)"
    assert cog.COLOR == ["Gray", "Undefined", "Undefined", "Undefined", "Alpha"]


def test_raster_styles_are_the_delivered_ones(styling):
    assert cog.qml_main() == (styling / f"{cog.NAME}.qml").read_text(encoding="utf-8")
    assert cog.qml_year() == (styling / f"{cog.NAME}_laseraar.qml").read_text(encoding="utf-8")
