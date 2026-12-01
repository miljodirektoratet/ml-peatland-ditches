"""Reading the orthophoto and the 50 cm DTM for a window.

Both rasters are read through a WarpedVRT on the DTM's 0.5 m grid (anchored at the DTM's north-west corner, see
windows.py), by nearest neighbour: the DTM is read as it is, and every 0.5 m pixel of the orthophoto takes the value
of the orthophoto pixel under its centre. Windows start on that grid, so a read never rounds a position.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import rasterio
import torch
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window as RioWindow

from .windows import PIXEL, Window, snap_out


class WindowReader:
    """Reads windows of one raster on the 0.5 m input grid anchored at ``origin`` (the DTM's north-west corner).

    Opens the file lazily (one handle per process).
    """

    def __init__(self, path: str | Path, origin: tuple[float, float], nodata: float | None = None):
        self.path = Path(path)
        self.origin = origin
        self.nodata = nodata  # fill value outside the raster when it has no nodata of its own
        self._pid: int | None = None
        self._src = self._vrt = None

    def _open(self) -> WarpedVRT:
        import os

        if self._pid != os.getpid():
            src = rasterio.open(self.path)
            grid = snap_out(tuple(src.bounds), self.origin, PIXEL)
            self._src = src
            self._vrt = WarpedVRT(src, crs=src.crs, transform=grid.transform, width=grid.width, height=grid.height)
            self._pid = os.getpid()
        return self._vrt

    def bounds(self) -> tuple[float, float, float, float]:
        with rasterio.open(self.path) as src:
            return tuple(src.bounds)

    def read(self, window: Window) -> tuple[np.ndarray, np.ndarray]:
        """(bands, n, n) float32 values with nodata set to 0, and the (1, n, n) mask of valid pixels."""
        vrt = self._open()
        n = window.size
        col_f = (window.west - vrt.transform.c) / PIXEL
        row_f = (vrt.transform.f - window.north) / PIXEL
        col, row = round(col_f), round(row_f)
        if abs(col_f - col) > 1e-6 or abs(row_f - row) > 1e-6:
            raise ValueError(f"window {window.bounds} is not on the input grid of {self.path}")
        nodata = vrt.nodata if vrt.nodata is not None else self.nodata
        fill = self.nodata if self.nodata is not None else vrt.nodata
        if fill is None:
            raise ValueError(f"{self.path} has no nodata value; set one in the config")
        out = np.full((vrt.count, n, n), fill, dtype=vrt.dtypes[0])
        c0, r0 = max(col, 0), max(row, 0)
        c1, r1 = min(col + n, vrt.width), min(row + n, vrt.height)
        if c1 > c0 and r1 > r0:
            out[:, r0 - row : r1 - row, c0 - col : c1 - col] = vrt.read(window=RioWindow(c0, r0, c1 - c0, r1 - r0))
        data = out.astype(np.float32, copy=False)
        if isinstance(nodata, float) and math.isnan(nodata):
            valid = np.isfinite(data)
        else:
            valid = data != nodata
        mask = valid.any(axis=0, keepdims=True)
        data = np.where(mask, data, np.float32(0))
        return data, mask


class WindowDataset(torch.utils.data.Dataset):
    """The model inputs of each window: ``rgb`` (3, n, n) 0-255, ``dtm`` (1, n, n) in metres with nodata 0, and
    ``dtm_mask`` (1, n, n), 1 where the DTM has data."""

    def __init__(self, windows: list[Window], ortho: WindowReader, dtm: WindowReader):
        self.windows = windows
        self.ortho = ortho
        self.dtm = dtm

    def __len__(self) -> int:
        return len(self.windows)

    def __getitem__(self, k: int) -> dict:
        w = self.windows[k]
        rgb, _ = self.ortho.read(w)
        dtm, dtm_mask = self.dtm.read(w)
        if rgb.shape[0] != 3 or dtm.shape[0] != 1:
            raise ValueError(f"Expected a 3-band orthophoto and a 1-band DTM, got {rgb.shape[0]} and {dtm.shape[0]}")
        return {
            "k": k,
            "rgb": torch.from_numpy(rgb),
            "dtm": torch.from_numpy(dtm),
            "dtm_mask": torch.from_numpy(dtm_mask.astype(np.float32)),
        }


def collate(items: list[dict]) -> dict:
    return {
        "k": [it["k"] for it in items],
        "rgb": torch.stack([it["rgb"] for it in items]),
        "dtm": torch.stack([it["dtm"] for it in items]),
        "dtm_mask": torch.stack([it["dtm_mask"] for it in items]),
    }
