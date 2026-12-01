"""Ensemble of the three models: mean of their softmax probabilities, and two uncertainty measures (0-1).

- normalized_mi («usikkerhet»): mutual information between the prediction and the choice of model, divided by the
  entropy of the mean prediction, i.e. the share of the total uncertainty that comes from the models disagreeing.
- normalized_entropy: entropy of the mean prediction divided by log2(number of classes).
"""

from __future__ import annotations

import torch

EPS = 1e-8


def ensemble_probs(logits: list[torch.Tensor]) -> tuple[torch.Tensor, torch.Tensor]:
    """Logits (B, C, H, W) of each model -> mean probabilities (B, C, H, W) and the models' ones (M, B, C, H, W)."""
    probs = torch.softmax(torch.stack(logits), dim=2)
    return probs.mean(dim=0), probs


def _entropy(p: torch.Tensor, dim: int) -> torch.Tensor:
    return -(p * torch.log2(p + EPS)).sum(dim=dim, keepdim=True)


def normalized_mi(mean_probs: torch.Tensor, probs: torch.Tensor) -> torch.Tensor:
    """(B, 1, H, W) mutual information / total entropy."""
    total = _entropy(mean_probs, dim=1)
    expected = _entropy(probs, dim=2).mean(dim=0)
    return (total - expected) / (total + EPS)


def normalized_entropy(mean_probs: torch.Tensor) -> torch.Tensor:
    """(B, 1, H, W) entropy of the mean prediction / log2(C)."""
    log2_k = torch.tensor(mean_probs.shape[1], dtype=mean_probs.dtype, device=mean_probs.device).log2()
    return _entropy(mean_probs, dim=1) / log2_k
