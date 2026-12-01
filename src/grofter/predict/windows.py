"""Prediction windows on the DTM's own grid, the 1 m output grid, and the blend weights.

Everything is laid out from the DTM's north-west corner: the input grid is the DTM's 0.5 m grid, every window starts
on a DTM pixel corner, and a 1 m output pixel is exactly 2 x 2 DTM pixels. The output therefore lines up with the DTM
whatever its origin, and the orthophoto is read onto the same grid (inputs.py).

The windows are squares of ``window`` x ``window`` input pixels that step by ``window - 2 * overlap`` pixels, starting
``overlap`` pixels outside the output grid, so neighbours overlap by ``2 * overlap`` pixels and every output pixel lies
in the full-weight part of at least one window. Overlapping 1 m blocks are blended with cosine ramp weights.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from affine import Affine

PIXEL = 0.5  # input grid (m)
FACTOR = 2  # input pixels per output pixel
RESOLUTION = PIXEL * FACTOR  # output grid (m)


@dataclass(frozen=True)
class Grid:
    """A north-up raster grid: north-west corner (x0, y0), pixel size ``res``, ``width`` x ``height`` pixels."""

    x0: float
    y0: float
    res: float
    width: int
    height: int

    @property
    def transform(self) -> Affine:
        return Affine(self.res, 0.0, self.x0, 0.0, -self.res, self.y0)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0 - self.height * self.res, self.x0 + self.width * self.res, self.y0)


@dataclass(frozen=True)
class Window:
    """A window: north-west corner (west, north) and side ``size`` input pixels."""

    west: float
    north: float
    size: int

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        side = self.size * PIXEL
        return (self.west, self.north - side, self.west + side, self.north)


def check_window(window: int, overlap: int) -> int:
    """Validate the window settings and return the step in input pixels."""
    if window % 64:
        raise ValueError(f"window must be a multiple of 64 pixels (U-Net at 1 m with 5 levels), got {window}")
    if overlap < 0 or overlap % FACTOR or 2 * overlap >= window:
        raise ValueError(f"overlap must be even, >= 0 and < window / 2, got {overlap}")
    return window - 2 * overlap


def dtm_origin(transform: Affine) -> tuple[float, float]:
    """North-west corner of a DTM, the anchor of all grids. The DTM must be north-up with 0.5 m pixels."""
    if transform.b or transform.d:
        raise ValueError("the DTM must be north-up (no rotation)")
    if not (math.isclose(transform.a, PIXEL) and math.isclose(-transform.e, PIXEL)):
        raise ValueError(f"the DTM must have {PIXEL} m pixels, got {transform.a} x {-transform.e}")
    return transform.c, transform.f


def snap_out(bounds: tuple[float, float, float, float], origin: tuple[float, float], res: float) -> Grid:
    """The smallest grid of ``res`` pixels anchored at ``origin`` that covers ``bounds``."""
    ox, oy = origin
    minx, miny, maxx, maxy = bounds
    c0 = math.floor((minx - ox) / res + 1e-9)
    c1 = math.ceil((maxx - ox) / res - 1e-9)
    r0 = math.floor((oy - maxy) / res + 1e-9)
    r1 = math.ceil((oy - miny) / res - 1e-9)
    if c1 <= c0 or r1 <= r0:
        raise ValueError(f"empty area {bounds}")
    return Grid(ox + c0 * res, oy - r0 * res, res, c1 - c0, r1 - r0)


def select_windows(area, grid: Grid, window: int = 4096, overlap: int = 64) -> list[Window]:
    """The windows that cover the output ``grid`` and touch the polygon(s) ``area`` (EPSG:25833)."""
    stride = check_window(window, overlap)
    step, side, margin = stride * PIXEL, window * PIXEL, overlap * PIXEL
    minx, miny, maxx, maxy = grid.bounds
    ni = max(1, math.ceil((maxx - minx) / step))
    nj = max(1, math.ceil((maxy - miny) / step))
    jj, ii = np.meshgrid(np.arange(nj), np.arange(ni), indexing="ij")
    west = minx - margin + ii.ravel() * step
    north = maxy + margin - jj.ravel() * step
    boxes = shapely.box(west, north - side, west + side, north)
    keep = shapely.intersects(area, boxes)
    return [Window(float(x), float(y), window) for x, y in zip(west[keep], north[keep], strict=True)]


def ramp_weights(size: int, overlap: int) -> np.ndarray:
    """2D cosine ramp: 1 in the centre, from 0 to 1 over ``overlap`` pixels at each edge."""

    def ramp(n: int) -> np.ndarray:
        r = np.ones(n, dtype=np.float32)
        if overlap <= 0 or n <= 2 * overlap:
            return r
        t = np.linspace(0, np.pi, overlap, endpoint=False, dtype=np.float32)
        up = 0.5 * (1.0 - np.cos(t))
        r[:overlap] = up
        r[-overlap:] = up[::-1]
        return r

    return ramp(size)[:, None] * ramp(size)[None, :]


def blend_weights(window: int, overlap: int) -> np.ndarray:
    """Blend weights of a window's 1 m block, (window / 2, window / 2) float32."""
    return ramp_weights(window // FACTOR, overlap // FACTOR)
