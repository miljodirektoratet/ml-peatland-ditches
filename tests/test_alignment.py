"""`grofter predict` must not shift the output relative to the DTM, whatever grid the DTM is on.

The three models are replaced by a stand-in whose ditch probability is the DTM itself, averaged over each 1 m output
pixel (the local relief step is switched off), so the written raster must equal the mean of the DTM pixels under each
output pixel. A shift of a quarter metre or more shows up as a clear difference, because neighbouring DTM pixels
differ a lot in the test pattern.
"""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from affine import Affine

torch = pytest.importorskip("torch")
pytest.importorskip("segmentation_models_pytorch")

# imported after the importorskip calls, so the tests skip instead of failing without torch
from grofter.predict import pipeline  # noqa: E402

X0, Y0 = 300000.0, 6800000.0
N = 600  # DTM pixels per side


class DtmAsDitch(torch.nn.Module):
    """Logits whose softmax is (1 - p, p, ~0) with p = the 2 x 2 mean of the relief input."""

    def forward(self, rgb, relief):
        p = torch.nn.functional.avg_pool2d(relief, 2).clamp(1e-4, 1 - 1e-4)
        return torch.log(torch.cat([1 - p, p, torch.full_like(p, 1e-6)], dim=1))


class NoRelief(torch.nn.Module):
    """Stands in for the local relief step: passes the DTM through."""

    def forward(self, dtm, mask=None):
        return dtm


def pattern(n: int) -> np.ndarray:
    """Values in 0.1-0.9 that change between every pair of neighbouring pixels, smooth enough for 2 x 2 means."""
    rows, cols = np.mgrid[0:n, 0:n]
    return (0.1 + 0.8 * ((rows * 7 + cols * 13) % 50) / 50).astype(np.float32)


def write(path, data, transform, nodata, dtype):
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[-1],
        height=data.shape[-2],
        count=data.shape[0],
        dtype=dtype,
        crs="EPSG:25833",
        transform=transform,
        nodata=nodata,
    ) as dst:
        dst.write(data.astype(dtype))


@pytest.mark.parametrize(
    ("name", "dx", "dy", "res"),
    [
        ("origin on whole metres", 0.0, 0.0, 0.5),
        ("origin on quarter metres", 0.25, -0.25, 0.5),
        ("origin on 0.1 and 0.3 m", 0.1, 0.3, 0.5),
    ],
)
def test_prediction_follows_the_dtm(tmp_path, monkeypatch, name, dx, dy, res):
    dtm_t = Affine(res, 0, X0 + dx, 0, -res, Y0 + dy)
    dtm = pattern(N)
    write(tmp_path / "dtm.tif", dtm[None], dtm_t, -100, "float32")
    ortho = np.full((3, N // 2 + 4, N // 2 + 4), 100, dtype=np.uint8)
    write(tmp_path / "ortho.tif", ortho, Affine(1, 0, X0 - 2, 0, -1, Y0 + 2), 0, "uint8")

    monkeypatch.setattr(pipeline, "load_model", lambda path, dev: DtmAsDitch().to(dev))
    monkeypatch.setattr(pipeline, "LocalReliefModel", NoRelief)
    side = N * res
    aoi = [X0 + dx + 20, Y0 + dy - side + 20, X0 + dx + side - 20, Y0 + dy - 20]
    cfg = {
        "models": ["a", "b", "c"],
        "ortho": str(tmp_path / "ortho.tif"),
        "dtm50": str(tmp_path / "dtm.tif"),
        "aoi": aoi,
        "device": "cpu",
        "batch_size": 1,
        "num_workers": 0,
        "window": 256,
        "overlap": 16,
    }
    out = pipeline.run(cfg, out_dir=tmp_path / "out")

    with rasterio.open(out["raw"]) as r:
        ditch = r.read(2).astype(np.float64)
        t = r.transform
    rows, cols = np.nonzero(ditch != 255)
    # DTM pixels under each output pixel: its centre +- a quarter metre lands in the four 0.5 m pixels it covers
    # when the grids line up, and in the four nearest otherwise (a shift then shows as a mismatch)
    cx, cy = t * (cols + 0.5, rows + 0.5)
    want = np.zeros(len(rows))
    inside = np.ones(len(rows), dtype=bool)
    for ox in (-0.25, 0.25):
        for oy in (-0.25, 0.25):
            c, r_ = ~dtm_t * (cx + ox, cy + oy)
            c, r_ = np.floor(c).astype(int), np.floor(r_).astype(int)
            inside &= (c >= 0) & (c < N) & (r_ >= 0) & (r_ < N)
            want += dtm[r_.clip(0, N - 1), c.clip(0, N - 1)] / 4
    assert inside.sum() > 1000
    got = ditch[rows, cols][inside]
    want = np.rint(want[inside] * 100)  # the writer stores round(100 p)
    # output pixel corners on DTM pixel corners: a 1 m pixel covers whole 0.5 m pixels, so there is no partial overlap
    corner_c, corner_r = ~dtm_t * (t.c, t.f)
    assert abs(corner_c - round(corner_c)) < 1e-6 and abs(corner_r - round(corner_r)) < 1e-6, (name, corner_c, corner_r)
    # a shift of one DTM pixel changes the value by 10 or more in this pattern; 1 allows for float rounding
    assert np.abs(got - want).max() <= 1, (name, np.abs(got - want).max())
