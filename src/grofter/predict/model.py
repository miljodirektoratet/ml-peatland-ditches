"""The network of the 2026 models: a thin 0.5 m stem for the DTM in front of a 1 m U-Net.

Same architecture as geoml's GeomlNetworkWrapper(SubpixelStemNetwork(smp.Unet)) that trained the models
(config_grofter_dtm50cm.yaml), with the same parameter names, so the exported weights load strictly.
"""

from __future__ import annotations

from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn

CLASSES = ("bakgrunn", "grøft", "bekk")
FACTOR = 2  # input grid 0.5 m, U-Net grid 1 m


class SubpixelStemNetwork(nn.Module):
    """Run ``network`` on a grid ``factor`` times coarser than the input.

    The relief (0.5 m) goes through ``stem_convs`` 3x3 convolutions, the last with stride ``factor``, giving
    ``stem_width`` channels on the coarse grid. The RGB (a 1 m orthophoto upsampled to 0.5 m) is average pooled to
    the coarse grid. Both are concatenated, RGB first, and fed to ``network``.

    geoml upsampled the logits back to 0.5 m by nearest neighbour and its writer decimated them to 1 m again, which
    gives back these coarse logits exactly, so here they are returned on the 1 m grid.
    """

    def __init__(self, network: nn.Module, stem_width: int = 16, stem_convs: int = 2, factor: int = FACTOR):
        super().__init__()
        self.network = network
        self.factor = factor
        layers: list[nn.Module] = []
        cin = 1
        for i in range(stem_convs):
            stride = factor if i == stem_convs - 1 else 1
            layers += [
                nn.Conv2d(cin, stem_width, 3, stride=stride, padding=1),
                nn.BatchNorm2d(stem_width),
                nn.SiLU(inplace=True),
            ]
            cin = stem_width
        self.stem = nn.Sequential(*layers)

    def forward(self, rgb: torch.Tensor, relief: torch.Tensor) -> torch.Tensor:
        """``rgb`` (B, 3, H, W) in 0-1 and ``relief`` (B, 1, H, W) on the 0.5 m grid -> logits (B, 3, H/2, W/2)."""
        h, w = relief.shape[-2:]
        if h % self.factor or w % self.factor:
            raise ValueError(f"Input {h}x{w} not divisible by factor {self.factor}")
        coarse = F.avg_pool2d(rgb, self.factor)
        fine = self.stem(relief)
        return self.network(torch.cat([coarse, fine], dim=1))


def build_network() -> SubpixelStemNetwork:
    """The untrained network: U-Net with an EfficientNet-B0 encoder (timm variant of segmentation_models_pytorch)."""
    import segmentation_models_pytorch as smp

    unet = smp.Unet(
        encoder_name="timm-efficientnet-b0",
        encoder_depth=5,
        encoder_weights=None,  # trained weights come from the model file
        decoder_use_batchnorm=False,
        decoder_channels=(128, 96, 64, 32, 16),
        in_channels=3 + 16,  # 3 pooled RGB + 16 stem channels
        classes=len(CLASSES),
    )
    return SubpixelStemNetwork(unet, stem_width=16, stem_convs=2, factor=FACTOR)


def load_model(path: str | Path, device: str | torch.device = "cpu") -> SubpixelStemNetwork:
    """Load one of the weights-only model files of models/ (scripts/export_models.py) in eval mode."""
    net = build_network()
    state = torch.load(Path(path), map_location="cpu", weights_only=True)
    net.load_state_dict(state, strict=True)
    return net.eval().to(device)
