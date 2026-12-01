"""Tests of grofter.predict: windows, blending, transforms, ensemble measures, `grofter predict` on the test area."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("segmentation_models_pytorch")

# imported after the importorskip calls, so the tests skip instead of failing without torch
from grofter.predict.ensemble import ensemble_probs, normalized_entropy, normalized_mi  # noqa: E402
from grofter.predict.transforms import LocalReliefModel, normalize_rgb  # noqa: E402
from grofter.predict.windows import (  # noqa: E402
    Grid,
    Window,
    blend_weights,
    check_window,
    dtm_origin,
    ramp_weights,
    select_windows,
    snap_out,
)
from grofter.predict.writer import BlendRaster  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEST_DATA = ROOT / "data" / "testomraade"


# --- windows and blending ---------------------------------------------------------------------------------------


def test_ramp_weights():
    w = ramp_weights(256, 64)
    assert w.dtype == np.float32 and w.shape == (256, 256)
    assert w[0, 0] == 0 and w[128, 128] == 1
    assert np.allclose(w, w[::-1, ::-1]) and np.allclose(w, w.T)
    t = np.linspace(0, np.pi, 64, endpoint=False)
    assert np.allclose(w[128, :64], 0.5 * (1 - np.cos(t)), atol=1e-7)
    assert np.all(w[64:-64, 64:-64] == 1)
    assert np.all(ramp_weights(100, 64) == 1)  # window too small for the ramp


def test_blend_weights_on_1m_grid():
    w = blend_weights(4096, 64)
    assert w.shape == (2048, 2048)
    assert np.array_equal(w, ramp_weights(2048, 32))


def test_check_window():
    assert check_window(4096, 64) == 3968
    for window, overlap in ((4000, 64), (4096, 63), (4096, 2048)):
        with pytest.raises(ValueError):
            check_window(window, overlap)


def test_dtm_origin():
    from affine import Affine

    assert dtm_origin(Affine(0.5, 0, 100.25, 0, -0.5, 900.75)) == (100.25, 900.75)
    for bad in (Affine(1, 0, 0, 0, -1, 0), Affine(0.5, 0.1, 0, 0, -0.5, 0)):
        with pytest.raises(ValueError):
            dtm_origin(bad)


def test_snap_out_follows_the_origin():
    g = snap_out((10.2, 20.3, 15.9, 30.0), origin=(0.25, 40.75), res=1.0)
    assert g == Grid(10.25 - 1, 30.75, 1.0, 7, 11)
    assert g.bounds[0] <= 10.2 and g.bounds[2] >= 15.9 and g.bounds[1] <= 20.3 and g.bounds[3] >= 30.0
    assert snap_out((0.25, 30.75, 3.25, 40.75), origin=(0.25, 40.75), res=1.0) == Grid(0.25, 40.75, 1.0, 3, 10)


def test_windows_cover_the_grid():
    """Every output pixel lies in the full-weight part of a window, and windows start on the grid."""
    import shapely

    grid = Grid(1000.25, 5000.75, 1.0, 300, 200)
    ws = select_windows(shapely.box(*grid.bounds), grid, window=256, overlap=16)
    assert len(ws) == 3 * 2  # 112 m steps over 300 x 200 m
    full = np.zeros((grid.height, grid.width), dtype=bool)
    for w in ws:
        col, row = w.west - grid.x0, grid.y0 - w.north
        assert col == round(col) and row == round(row)
        c0, r0 = int(col) + 8, int(row) + 8  # ramp of 8 output pixels at each edge
        full[max(r0, 0) : max(r0 + 112, 0), max(c0, 0) : max(c0 + 112, 0)] = True
    assert full.all()
    assert select_windows(shapely.box(0, 0, 1, 1), grid, 256, 16) == []  # area outside the grid


def test_blend_raster(tmp_path):
    """Two overlapping windows: each output pixel is the weighted mean, as round(100 x value)."""
    import rasterio

    window, overlap = 128, 16
    weights = blend_weights(window, overlap)
    rng = np.random.default_rng(1)
    step = (window - 2 * overlap) // 2  # 48 m
    grid = Grid(500000.25, 7000000.75, 1.0, 64 + step, 64)
    wins = [Window(grid.x0, grid.y0, window), Window(grid.x0 + step, grid.y0, window)]
    blend = BlendRaster(tmp_path / "blend.tif", grid, 3 + 1 + 1)
    bands = []
    for w in wins:
        p = rng.dirichlet([1, 1, 1], size=(64, 64)).transpose(2, 0, 1).astype(np.float32)
        u = rng.random((1, 64, 64), dtype=np.float32)
        b = np.concatenate([p, u])
        bands.append(b)
        blend.add(w, b.copy(), weights)
    out_raw, out_mi = tmp_path / "raw.tif", tmp_path / "mi.tif"
    blend.finalize([(out_raw, "probs", 0, 3), (out_mi, "uncertainty", 3, 1)])
    blend.close()
    assert not (tmp_path / "blend.tif").exists()

    acc = np.zeros((5, 64, 64 + step), dtype=np.float64)
    for k, b in enumerate(bands):
        acc[:-1, :, k * step : k * step + 64] += b * weights
        acc[-1, :, k * step : k * step + 64] += weights
    valid = acc[-1] > 0
    want = np.rint(np.clip(np.divide(acc[:4], acc[-1], out=np.zeros_like(acc[:4]), where=valid) * 100, 0, 100))
    want[:, ~valid] = 255
    with rasterio.open(out_raw) as r, rasterio.open(out_mi) as m:
        assert r.count == 3 and r.dtypes[0] == "uint8" and r.nodata == 255
        assert r.transform == grid.transform
        assert np.abs(r.read().astype(int) - want[:3]).max() <= 1
        assert np.abs(m.read().astype(int) - want[3:]).max() <= 1
    assert (~valid).any()  # the outer pixel of the first window has weight 0
    with pytest.raises(ValueError, match="not on the output grid"):
        blend = BlendRaster(tmp_path / "b2.tif", grid, 5)
        blend.add(Window(grid.x0 + 0.5, grid.y0, window), bands[0].copy(), weights)


# --- transforms and ensemble ------------------------------------------------------------------------------------


def test_normalize_rgb():
    x = torch.tensor([0.0, 51.0, 255.0])
    assert torch.equal(normalize_rgb(x), x / 255)


def test_local_relief_model():
    lrm = LocalReliefModel()
    assert lrm.radius == 120 and lrm.kernel_x.shape == (1, 1, 1, 241)
    assert abs(lrm.kernel_x.sum().item() - 1) < 1e-6
    flat = torch.full((1, 1, 300, 300), 512.0)
    assert lrm(flat).abs().max().item() < 1e-3
    yy, xx = torch.meshgrid(torch.arange(300.0), torch.arange(300.0), indexing="ij")
    plane = (0.1 * xx + 0.05 * yy)[None, None]
    assert lrm(plane)[..., 130:170, 130:170].abs().max().item() < 1e-3  # trend removed away from the border
    pit = flat.clone()
    pit[..., 148:152, 148:152] -= 2.0  # a 2 m deep, 2 m wide ditch section
    rel = lrm(pit)
    assert rel[0, 0, 150, 150].item() == pytest.approx(-0.5, abs=0.01)  # scale 0.25


def test_local_relief_model_mask():
    """A nodata gap (read as 0 m) leaves the relief around it flat when the mask is given."""
    lrm = LocalReliefModel()
    dtm = torch.full((1, 1, 300, 300), 512.0)
    mask = torch.ones_like(dtm)
    assert torch.allclose(lrm(dtm, mask=mask), lrm(dtm), atol=1e-4)  # all valid: same as without a mask
    dtm[..., :, :100] = 0.0  # a gap of 50 m along the west edge
    mask[..., :, :100] = 0.0
    without = lrm(dtm)[0, 0, 150, 100:160]
    masked = lrm(dtm, mask=mask)
    assert without.abs().max().item() > 10  # the gap shows up as a cliff in the relief
    assert masked[0, 0, :, 100:].abs().max().item() < 1e-3  # flat next to the gap
    assert (masked[0, 0, :, :100] == 0).all()  # nodata pixels get relief 0


def test_ensemble_measures():
    logits = torch.randn(1, 3, 4, 4)
    mean, probs = ensemble_probs([logits, logits, logits])
    assert torch.allclose(mean.sum(dim=1), torch.ones(1, 4, 4))
    assert normalized_mi(mean, probs).abs().max().item() < 1e-5  # identical models: no disagreement
    uniform = torch.zeros(1, 3, 2, 2)
    m, p = ensemble_probs([uniform])
    assert torch.allclose(normalized_entropy(m), torch.ones(1, 1, 2, 2))
    a, b = torch.zeros(1, 3, 1, 1), torch.zeros(1, 3, 1, 1)
    a[0, 0], b[0, 1] = 20.0, 20.0  # two confident models that disagree
    m, p = ensemble_probs([a, b])
    assert normalized_mi(m, p).item() == pytest.approx(1.0, abs=1e-4)


# --- the models and `grofter predict` on the test area -----------------------------------------------------------


def _test_config(tmp_path: Path) -> Path:
    import yaml

    box = json.loads((TEST_DATA / "omraade.json").read_text(encoding="utf-8"))["raster_box"]
    cfg = {
        "predict": {
            "models": [str(ROOT / "models" / f"grofter_dtm50cm_v{v}.pt") for v in (102, 103, 104)],
            "ortho": str(TEST_DATA / "prediksjon_inndata" / "norway_ortho_1m_25833.tif"),
            "dtm50": str(TEST_DATA / "prediksjon_inndata" / "dtm_norway_50cm_gapfilled_may_nov.tif"),
            "aoi": box,
            "out_dir": str(tmp_path / "prediksjon"),
            "device": "cpu",
            "batch_size": 1,
            "num_workers": 0,
            "threads": 4,
            "window": 2048,
            "overlap": 120,
        }
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


def test_models_load():
    from grofter.predict.model import load_model

    for v in (102, 103, 104):
        net = load_model(ROOT / "models" / f"grofter_dtm50cm_v{v}.pt")
        out = net(torch.zeros(1, 3, 128, 128), torch.zeros(1, 1, 128, 128))
        assert out.shape == (1, 3, 64, 64)


def test_predict_testomraade(tmp_path):
    """`grofter predict` on the test area (orthophoto placeholder, CPU) gives rasters on the delivered grid."""
    import rasterio
    from click.testing import CliRunner

    from grofter.predict.cli import predict_cmd

    if not (TEST_DATA / "prediksjon_inndata" / "dtm_norway_50cm_gapfilled_may_nov.tif").exists():
        pytest.skip("test area inputs missing")
    t0 = time.perf_counter()
    res = CliRunner().invoke(predict_cmd, ["-c", str(_test_config(tmp_path))], catch_exceptions=False)
    seconds = time.perf_counter() - t0
    assert res.exit_code == 0, res.output
    assert seconds < 120
    out = tmp_path / "prediksjon"
    delivered = TEST_DATA / "prediksjon" / "20261123_rgb-dtm50_grofter_pred_{}.tif"
    for kind, count in (("raw", 3), ("normalized_mi", 1)):
        with rasterio.open(out / f"grofter_pred_{kind}.tif") as a, rasterio.open(str(delivered).format(kind)) as d:
            assert (a.count, a.dtypes[0], a.nodata) == (count, "uint8", 255)
            assert a.crs.to_epsg() == 25833
            assert (a.width, a.height, a.transform) == (d.width, d.height, d.transform)
            x = a.read()
            assert (x != 255).all() and x.max() <= 100
    with rasterio.open(out / "grofter_pred_raw.tif") as a:
        s = a.read().astype(int).sum(axis=0)
        assert 94 <= s.min() and s.max() <= 103  # rounded and truncated probabilities: about 100


@pytest.mark.skipif(not torch.cuda.is_available(), reason="no GPU")
def test_predict_testomraade_gpu(tmp_path):
    """The same run on the GPU: in float32 the CPU values (up to 1 for rounding), with TF32 (the default) the same grid."""
    import rasterio

    from grofter.predict import run

    if not (TEST_DATA / "prediksjon_inndata" / "dtm_norway_50cm_gapfilled_may_nov.tif").exists():
        pytest.skip("test area inputs missing")
    import yaml

    cfg = yaml.safe_load(_test_config(tmp_path).read_text(encoding="utf-8"))
    cpu = run(cfg, tmp_path / "cpu", device="cpu")
    tf32 = run(cfg, tmp_path / "tf32", device="cuda")
    cfg["predict"]["tf32"] = False
    fp32 = run(cfg, tmp_path / "fp32", device="cuda")
    for kind in ("raw", "normalized_mi"):
        with rasterio.open(fp32[kind]) as g, rasterio.open(cpu[kind]) as c, rasterio.open(tf32[kind]) as t:
            assert (g.transform, g.shape, g.count) == (c.transform, c.shape, c.count)
            assert (t.transform, t.shape, t.count) == (c.transform, c.shape, c.count)
            assert np.abs(g.read().astype(int) - c.read().astype(int)).max() <= 1, kind
            x = t.read()
            assert (x != 255).all() and x.max() <= 100
