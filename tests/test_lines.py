"""The line step: graph cleanup, smoothing, rounding and the derived volumes."""

import numpy as np
import shapely
from shapely.geometry import LineString

from grofter.lines import graph, tiles
from grofter.lines.skeletonize import VOLUME_SHAPE_FACTOR, finish_lines


def _rec(coords, **kw):
    r = {
        "geometry": LineString(coords),
        "score_mean": 1.0,
        "tpi_mean": 0.1,
        "depth_mean": 0.5,
        "width_mean": 2.0,
        "mound_height_mean": 0.2,
        "mound_vol_density_mean": 0.4,
        "ditch_mean": 0.6,
        "stream_mean": 0.1,
        "model_disagreement_mean": 1.0,
        "arealdekkekode": "61",
    }
    r.update(kw)
    return r


def test_constants_of_the_2026_run():
    assert tiles.MOUND_BASELINE_M == 18.0 and tiles.TILE_SIZE == 4096 and tiles.OVERLAP == 32
    assert (
        tiles.CORRIDOR_THRESH == 15 and tiles.SCORE_THRESH == 0.01 and tiles.BANDS_MAPPING == {"ditch": 2, "stream": 3}
    )
    assert graph.PRUNE_MIN_BRANCH == 10.0 and graph.COLLAPSE_MAX_LOOP == 20.0 and graph.SNAP_TOLERANCE == 0.5
    assert VOLUME_SHAPE_FACTOR == 0.60


def test_two_pieces_merge_into_one_line_with_length_weighted_means():
    recs = [
        _rec([(0, 0), (30, 0)], depth_mean=1.0, arealdekkekode="61"),
        _rec([(30, 0), (40, 0)], depth_mean=0.0, arealdekkekode="31 / 62"),
    ]
    out = graph.cleanup_and_merge(recs)
    assert len(out) == 1
    assert out[0]["geometry"].length == 40
    assert out[0]["depth_mean"] == 30 * 1.0 / 40
    assert out[0]["arealdekkekode"] == "31 / 61 / 62"  # codes of both, sorted as numbers


def test_short_side_branch_is_pruned():
    recs = [_rec([(0, 0), (50, 0)]), _rec([(50, 0), (100, 0)]), _rec([(50, 0), (50, 5)])]  # 5 m spur at a junction
    out = graph.cleanup_and_merge(recs)
    assert len(out) == 1 and out[0]["geometry"].length == 100


def test_small_loop_collapses_to_a_junction():
    loop = [_rec([(10, 0), (12, 2), (14, 0)]), _rec([(10, 0), (12, -2), (14, 0)])]  # two parallel 5.7 m curves
    recs = [_rec([(-40, 0), (10, 0)]), *loop, _rec([(14, 0), (60, 0)])]
    out = graph.cleanup_and_merge(recs)
    assert len(out) == 1
    assert out[0]["geometry"].coords[0] == (-40.0, 0.0) and out[0]["geometry"].coords[-1] == (60.0, 0.0)


def test_smoothing_keeps_the_end_points():
    g = LineString([(0, 0), (5, 5), (10, 0), (15, 5)])
    s = graph.smooth_line(g, graph.SMOOTH_ITERS)
    assert s.coords[0] == g.coords[0] and s.coords[-1] == g.coords[-1]
    assert len(s.coords) > len(g.coords)


def test_network_labels_join_end_points_within_the_snap_tolerance():
    ends = np.array([[0, 0, 10, 0], [10.3, 0, 20, 0], [50, 50, 60, 50]], dtype=float)
    lab = graph.network_labels(ends)
    assert lab[0] == lab[1] != lab[2]


def test_finish_lines_rounds_to_two_decimals_float32_and_derives_volumes():
    recs = [
        _rec([(0, 0), (10, 0), (20, 0.004)], depth_mean=0.6666, width_mean=1.3333, ditch_mean=0.61234, stream_mean=0.1)
    ]
    g = finish_lines(recs, None)
    r = g.iloc[0]
    assert r["type"] == "ditch"
    for c in g.select_dtypes("number").columns:
        assert g[c].dtype == np.float32, c
        assert abs(float(r[c]) - round(float(r[c]), 2)) < 1e-5, c
    assert float(r["depth_mean"]) == np.float32(0.67) and float(r["ditch_mean"]) == np.float32(0.61)
    length = float(r["ditch_length"])
    assert float(r["volume_density_mean"]) == np.float32(round(VOLUME_SHAPE_FACTOR * 0.6666 * 1.3333, 2))
    assert abs(float(r["volume_m3"]) - VOLUME_SHAPE_FACTOR * 0.6666 * 1.3333 * length) < 0.006
    assert shapely.get_precision(g.geometry.values[0]) == 0.01


def test_finish_lines_type_is_the_higher_mean_probability():
    g = finish_lines([_rec([(0, 0), (20, 0)], ditch_mean=0.3, stream_mean=0.31)], None)
    assert g.iloc[0]["type"] == "stream"


def test_finish_lines_cuts_at_the_aoi_and_measures_after_the_cut():
    aoi = shapely.box(-1, -1, 12, 1)
    g = finish_lines([_rec([(0, 0), (20, 0)])], aoi)
    assert len(g) == 1 and float(g.iloc[0]["ditch_length"]) == 12.0
