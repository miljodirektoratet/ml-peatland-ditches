"""Both configs load, the national one has only placeholders, and every path of the test config exists."""

from pathlib import Path

import pytest

from grofter.config import Config, unresolved

ROOT = Path(__file__).resolve().parents[1]


def test_national_config_uses_placeholders():
    cfg = Config.load(ROOT / "config" / "config.yaml")
    assert unresolved(cfg.paths.out_dir)
    data_paths = {k: v for k, v in cfg.inputs().items() if v is not None and k != "lines_to_remove"}
    assert all(unresolved(v) for v in data_paths.values()), [k for k, v in data_paths.items() if not unresolved(v)]
    assert cfg.lines.mound_baseline_m == 18 and cfg.lines.tile_size == 4096
    assert cfg.predict["device"] == "auto"
    assert not any("/mnt/" in str(v) or "/home/" in str(v) for v in cfg.inputs().values())


def test_test_config_device_is_cpu():
    cfg = Config.load(ROOT / "config" / "testomraade.yaml")
    assert cfg.predict["device"] == "cpu"
    assert cfg.paths.out_dir == Path("outputs/testomraade")


@pytest.mark.skipif(not (ROOT / "data" / "testomraade").exists(), reason="data/testomraade/ is not present")
def test_every_input_of_the_test_config_exists():
    cfg = Config.load(ROOT / "config" / "testomraade.yaml")
    missing = [k for k, v in cfg.inputs().items() if v is not None and not (ROOT / v).exists()]
    for k in ("ortho", "dtm50"):
        if not (ROOT / cfg.predict[k]).exists():
            missing.append(f"predict.{k}")
    assert not missing, missing
