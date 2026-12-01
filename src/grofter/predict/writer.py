"""Blending the window predictions and writing the 1 m output rasters.

Per window, each band (class probabilities and uncertainties) is multiplied by the blend weight and added to a
float32 accumulation raster, which also sums the weights. At the end each pixel is sum / weight, written as
round(100 x value) in 0-100, and nodata 255 where no window has weight.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window as RioWindow

from .model import CLASSES
from .windows import RESOLUTION, Grid, Window

NODATA = 255
CRS = "EPSG:25833"
CHUNK = 512


class BlendRaster:
    """float32 accumulation raster over the 1 m output ``grid``.

    Bands: the class probabilities, the uncertainty measures, and the weight last.
    """

    def __init__(self, path: Path, grid: Grid, count: int):
        if grid.res != RESOLUTION:
            raise ValueError(f"the output grid must have {RESOLUTION} m pixels, got {grid.res}")
        self.path = Path(path)
        self.grid = grid
        self.width, self.height = grid.width, grid.height
        self.count = count
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.touched: set[tuple[int, int]] = set()  # chunks (row, col) that hold data
        self.ds = rasterio.open(
            self.path,
            "w+",
            driver="GTiff",
            width=self.width,
            height=self.height,
            count=count,
            dtype="float32",
            nodata=0,
            crs=CRS,
            transform=grid.transform,
            tiled=True,
            blockxsize=CHUNK,
            blockysize=CHUNK,
            compress="zstd",
            zstd_level=1,
            sparse_ok=True,
            BIGTIFF="IF_SAFER",
        )

    def add(self, window: Window, bands: np.ndarray, weights: np.ndarray) -> None:
        """Accumulate (count - 1, h, w) float32 band values of a window, blended with ``weights`` (h, w)."""
        stacked = np.concatenate([bands, weights[None]], axis=0).astype(np.float32, copy=False)
        stacked[:-1] *= weights[None]
        h, w = stacked.shape[1:]
        col_f = (window.west - self.grid.x0) / RESOLUTION  # offset of the window's 1 m block in this raster
        row_f = (self.grid.y0 - window.north) / RESOLUTION
        col, row = round(col_f), round(row_f)
        if abs(col_f - col) > 1e-6 or abs(row_f - row) > 1e-6:
            raise ValueError(f"window {window.bounds} is not on the output grid")
        c0, r0 = max(col, 0), max(row, 0)
        c1, r1 = min(col + w, self.width), min(row + h, self.height)
        if c1 <= c0 or r1 <= r0:
            return
        win = RioWindow(c0, r0, c1 - c0, r1 - r0)
        part = stacked[:, r0 - row : r1 - row, c0 - col : c1 - col]
        self.ds.write(self.ds.read(window=win) + part, window=win)
        for br in range(r0 // CHUNK, (r1 - 1) // CHUNK + 1):
            for bc in range(c0 // CHUNK, (c1 - 1) // CHUNK + 1):
                self.touched.add((br, bc))

    def finalize(self, outputs: list[tuple[Path, str, int, int]]) -> None:
        """Write the outputs: (path, kind, first band, band count) with kind "probs" or "uncertainty"."""
        handles = []
        for path, kind, _, n in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            dst = rasterio.open(
                path,
                "w",
                driver="GTiff",
                width=self.width,
                height=self.height,
                count=n,
                dtype="uint8",
                nodata=NODATA,
                crs=CRS,
                transform=self.grid.transform,
                tiled=True,
                blockxsize=CHUNK,
                blockysize=CHUNK,
                compress="zstd",
                zstd_level=9,
                predictor=2,
                interleave="pixel" if kind == "probs" else "band",
                sparse_ok=True,
                BIGTIFF="IF_SAFER",
            )
            if kind == "probs":
                for b, name in enumerate(CLASSES, start=1):
                    dst.set_band_description(b, f"{name} (sannsynlighet 0-100)")
            else:
                dst.set_band_description(1, f"{path.stem.removeprefix('grofter_pred_')} (0-100)")
            handles.append(dst)
        try:
            for br, bc in sorted(self.touched):
                win = RioWindow(
                    bc * CHUNK, br * CHUNK, min(CHUNK, self.width - bc * CHUNK), min(CHUNK, self.height - br * CHUNK)
                )
                data = self.ds.read(window=win)
                weight = data[-1]
                valid = weight > 0
                for dst, (_, kind, b0, n) in zip(handles, outputs, strict=True):
                    raw = data[b0 : b0 + n]
                    norm = np.divide(raw, weight, out=np.zeros_like(raw), where=valid)
                    tile = np.rint(np.clip(norm * 100, 0, 100)).astype(np.uint8)
                    tile[:, ~valid] = NODATA
                    dst.write(tile, window=win)
        finally:
            for dst in handles:
                dst.close()

    def close(self, remove: bool = True) -> None:
        self.ds.close()
        if remove:
            self.path.unlink(missing_ok=True)
