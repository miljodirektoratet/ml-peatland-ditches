#!/usr/bin/env python3
"""Re-run the prioritisation of the v2 footprints of the 50 cm model (ndh_raster.priority at commit f6668f0, copied verbatim
into ndh_raster_priority_f6668f0.py) on v2/work/footprints.parquet and compare with v2/work/footprints_prioritized.parquet
(written 2.11.2026). The October prioritisation (9.10.2026, "Kept 1169 of 1771") was overwritten; the input footprints are
unchanged (the same 1771 deliveries, attributes and polygons as in the collection of 23.4.2026). 61 priority values for 1771
deliveries: the order of equal priorities, and with it who keeps an overlap, comes from numpy's unstable sort. Run it on the
processing server where the file of 9.10.2026 was made (numpy 2.5.3, AVX-512); with
NPY_DISABLE_CPU_FEATURES="X86_V4 AVX512_ICL AVX512_SPR" it gives the file of 2.11.2026 (made in the CI runner) polygon for polygon.
    python scripts/reconstruct_v2_priority.py OUT.parquet --v2-work DIR [--priority-py scripts/ndh_raster_priority_f6668f0.py]
The result used for the delivery of 01.12.2026 is 20261009_v2_footprints_prioritized_reconstructed.parquet
(paths.laser.footprints_v2_oct; 1169 polygons; md5 968bc9cb90ed68405653d622219303b9)."""

import argparse
import importlib.util
import os
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

ap = argparse.ArgumentParser(description="Re-run the prioritisation of the v2 footprints of 9.10.2026.")
ap.add_argument("out", metavar="OUT.parquet")
ap.add_argument(
    "--v2-work",
    required=True,
    help="the v2/work folder of the 50 cm model (footprints.parquet, footprints_prioritized.parquet)",
)
ap.add_argument(
    "--priority-py",
    default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "ndh_raster_priority_f6668f0.py"),
    help="ndh_raster/priority.py at commit f6668f0 [%(default)s]",
)
args = ap.parse_args()
spec = importlib.util.spec_from_file_location("priority", args.priority_py)
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)
print(
    "numpy",
    np.__version__,
    "pandas",
    pd.__version__,
    "geopandas",
    gpd.__version__,
    "shapely",
    shapely.__version__,
    "geos",
    shapely.geos_version_string,
)
try:
    from numpy._core._multiarray_umath import __cpu_features__ as cf

    print("cpu features on:", " ".join(k for k, v in cf.items() if v and k.startswith(("AVX", "SSE4"))))
except Exception as e:
    print("cpu features n/a", e)
found = gpd.read_parquet(os.path.join(args.v2_work, "footprints.parquet"))
disk = gpd.read_parquet(os.path.join(args.v2_work, "footprints_prioritized.parquet"))
new = pr.build_non_overlapping(pr.compute_priority(found), max_workers=2)
print("rows: recomputed", len(new), "| on disk (2.11)", len(disk))
if len(new) != 1169:
    print(
        "WARNING: the log of 9.10.2026 says 'Kept 1169 of 1771'. Equal priorities are ordered by numpy's sort, which depends on the numpy build and on the CPU (AVX-512 on "
        "the processing server, where the file of 9.10.2026 was made; the CI runner of 2.11.2026 gave 1175). This result is NOT the prioritisation of 9.10.2026."
    )
new.to_parquet(args.out)
# same order of the rows?  the rows are in sorted order, so this shows how equal priorities were ordered
a = new.project_path.tolist()
b = disk.project_path.tolist()
print(
    "same project_path sequence:",
    a == b,
    "| same set:",
    set(a) == set(b),
    "| only recomputed:",
    sorted(set(a) - set(b))[:10],
    "| only disk:",
    sorted(set(b) - set(a))[:10],
)
m = new.set_index("project_path").join(
    disk.set_index("project_path")[["geometry"]].rename(columns={"geometry": "g2"}), how="inner"
)
sd = (
    shapely.area(shapely.symmetric_difference(shapely.make_valid(m.geometry.values), shapely.make_valid(m.g2.values)))
    / 1e6
)
print(
    "common rows",
    len(m),
    "| rows with a different geometry (>1 m2):",
    int((sd > 1e-6).sum()),
    "| total symmetric difference km2:",
    round(float(sd.sum()), 1),
)
print(
    "priority values: distinct",
    found.priority.nunique() if "priority" in found else new.priority.nunique(),
    "of",
    len(new),
    "; rows sharing their priority with another row:",
    int(new.priority.duplicated(keep=False).sum()),
)
