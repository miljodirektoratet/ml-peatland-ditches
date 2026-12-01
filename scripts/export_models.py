"""Export the three models of the 2026 prediction from their Lightning checkpoints to weights-only files.

    python scripts/export_models.py CKPT [CKPT ...] [--out models]

Each checkpoint (geoml training run logs/version_<v>/checkpoints/<epoch>-<step>.ckpt) becomes
<out>/grofter_dtm50cm_v<v>.pt: the state_dict of grofter.predict.model.SubpixelStemNetwork (stem + U-Net), float32,
nothing else (no optimizer state, no training settings). The fixed Gaussian kernel of the DTM detrend is left out;
the script checks that grofter.predict.transforms.LocalReliefModel makes the same kernel, and that the weights load
strictly into grofter.predict.model.build_network(). The 2026 checkpoints are listed in models/README.md.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grofter.predict.model import build_network
from grofter.predict.transforms import LocalReliefModel

PREFIX = "network.network."  # GeomlModule.network (GeomlNetworkWrapper) .network (SubpixelStemNetwork)
LRM_KEY = "network.pre_processing.1.transforms.0._kernel_x"


def export(ckpt: Path, out_dir: Path) -> Path:
    m = re.search(r"version_(\d+)", str(ckpt))
    if not m:
        raise ValueError(f"cannot find version_<n> in {ckpt}")
    # A Lightning checkpoint also holds loop, callback and optimizer state; this is a trusted local file.
    ck = torch.load(ckpt, map_location="cpu", weights_only=False)
    sd = ck["state_dict"]
    state = {k.removeprefix(PREFIX): v.clone().contiguous() for k, v in sd.items() if k.startswith(PREFIX)}
    net = build_network()
    net.load_state_dict(state, strict=True)
    if not torch.equal(sd[LRM_KEY].view(-1), LocalReliefModel().kernel_x.view(-1)):
        raise ValueError(f"{ckpt}: the DTM detrend kernel differs from LocalReliefModel's")
    out = out_dir / f"grofter_dtm50cm_v{m.group(1)}.pt"
    torch.save(state, out)
    score = None
    for key, cb in ck.get("callbacks", {}).items():
        if key.startswith("ModelCheckpoint") and cb.get("current_score") is not None:
            score = float(cb["current_score"])  # val/F1 of this checkpoint
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    n = sum(v.numel() for v in state.values() if v.is_floating_point())
    print(
        f"{out.name}: {ckpt} epoch {ck['epoch']} step {ck['global_step']} val/F1 {score:.4f}, "
        f"{n:,} parameters, {out.stat().st_size / 1e6:.1f} MB, sha256 {digest}"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ckpt", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=Path("models"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for ckpt in args.ckpt:
        export(ckpt, args.out)


if __name__ == "__main__":
    main()
