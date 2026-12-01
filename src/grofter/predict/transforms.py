"""Input normalisation of the 2026 models: RGB / 255 and a Local Relief Model of the DTM."""

from __future__ import annotations

import torch
import torch.nn.functional as F
from torch import nn

# Settings the models were trained with (config_grofter_dtm50cm.yaml)
LRM_SIGMA_M = 20.0  # detrend scale (m)
LRM_PIXEL_M = 0.5  # DTM pixel (m)
LRM_SCALE = 0.25  # +-4 m of relief -> +-1


def normalize_rgb(rgb: torch.Tensor) -> torch.Tensor:
    """0-255 orthophoto values to 0-1."""
    return rgb / 255.0


class LocalReliefModel(nn.Module):
    """Local Relief Model: ``scale * (dtm - gaussian(dtm, sigma))``, a high-pass detrend of the DTM.

    Separable Gaussian with a kernel radius of ``truncate`` sigmas and replicate padding at the window border.

    With a ``mask`` (1 = valid, 0 = nodata) the smoothed surface is estimated from the valid pixels only
    (normalized convolution), so a gap in the DTM does not show up as a cliff in the relief around it, and nodata
    pixels get relief 0. That is how the models were trained (geoml's LocalReliefModel with ``nodata_mask: true``).
    """

    def __init__(
        self,
        sigma: float = LRM_SIGMA_M,
        pixel_size: float = LRM_PIXEL_M,
        scale: float = LRM_SCALE,
        truncate: float = 3.0,
    ):
        super().__init__()
        self.scale = scale
        sigma_px = sigma / pixel_size
        self.radius = max(1, int(truncate * sigma_px + 0.5))
        x = torch.arange(-self.radius, self.radius + 1, dtype=torch.float32)
        kernel = torch.exp(-(x**2) / (2.0 * sigma_px**2))
        kernel = kernel / kernel.sum()
        self.register_buffer("kernel_x", kernel.view(1, 1, 1, -1), persistent=False)
        self.register_buffer("kernel_y", kernel.view(1, 1, -1, 1), persistent=False)

    def blur(self, x: torch.Tensor) -> torch.Tensor:
        """Separable Gaussian blur of (N, 1, H, W)."""
        r = self.radius
        x = F.pad(x, (r, r, r, r), mode="replicate")
        x = F.conv2d(x, self.kernel_x)
        return F.conv2d(x, self.kernel_y)

    def forward(self, dtm: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        """(B, 1, H, W) DTM in metres, optional (B, 1, H, W) valid mask -> relief, same shape."""
        if dtm.ndim != 4 or dtm.shape[1] != 1:
            raise ValueError(f"Expected (B, 1, H, W), got {tuple(dtm.shape)}")
        if mask is None:
            return (dtm - self.blur(dtm)) * self.scale
        m = mask.to(dtm.dtype)
        smoothed = self.blur(dtm * m) / self.blur(m).clamp_min(1e-6)
        return (dtm - smoothed) * self.scale * m
