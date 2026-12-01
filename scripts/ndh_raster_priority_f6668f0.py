from concurrent.futures import ThreadPoolExecutor

import geopandas as gpd
import numpy as np
import pandas as pd
from loguru import logger
from shapely import STRtree, unary_union


def compute_priority(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Add a priority score."""

    # PKTTETTHET ranges from 2 to 8 in NDH footprint data
    clipped = np.clip(gdf["PKTTETTHET"], 2, 8)
    score_density = (clipped - 2) / (8 - 2)
    gdf["score_density"] = score_density

    # AARSTALL ranges from 2015-2025.
    clipped = np.clip(gdf["AARSTALL"], 2015, 2025)
    score_year = (clipped - 2015) / (2025 - 2015)
    gdf["score_year"] = score_year

    # NDH in project name
    score_ndh = 0.5 * gdf["PROSJNAVN"].str.contains("NDH", case=False, na=False)
    gdf["_score_ndh"] = score_ndh

    # TYPE
    score_type = 100 * (gdf["TYPE"] == "1") + 10 * (gdf["TYPE"] == "2")
    gdf["score_type"] = score_type

    # Prioritise summer (triangle: 0→1→0 from Apr 1 to Oct 1)
    doy = pd.to_datetime(gdf["SISTFLYDAT"]).dt.day_of_year
    apr1, oct1 = 91, 274
    mid = (apr1 + oct1) / 2
    summer = np.where(
        doy <= mid,
        (doy - apr1) / (mid - apr1),
        (oct1 - doy) / (oct1 - mid),
    )
    score_doy = np.clip(summer, 0, 1)
    gdf["_score_doy"] = score_doy

    # Assign priority score
    gdf["priority"] = gdf.filter(regex="^score_").sum(axis=1)

    return gdf


def build_non_overlapping(gdf: gpd.GeoDataFrame, max_workers: int | None = None) -> gpd.GeoDataFrame:
    """Build a GeoDataFrame where higher-priority polygons take precedence.

    Uses a bulk spatial query to find all intersecting pairs, then subtracts
    higher-priority polygons in parallel (shapely releases the GIL).
    """
    # Sort so that index 0 = highest priority
    gdf = gdf.sort_values("priority", ascending=False).reset_index(drop=True)
    geoms = gdf.geometry.values
    tree = STRtree(geoms)

    # Bulk query: find all intersecting pairs
    input_idxs, tree_idxs = tree.query(geoms, predicate="intersects")

    # Tree neighbors with a lower index have higher priority
    mask = tree_idxs < input_idxs
    higher_by_idx: dict[int, np.ndarray] = {}
    for idx in np.unique(input_idxs[mask]):
        higher_by_idx[idx] = tree_idxs[(input_idxs == idx) & mask]

    def _subtract(i: int):
        if i not in higher_by_idx:
            return geoms[i]
        return geoms[i].difference(unary_union(geoms[higher_by_idx[i]]))

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        result_geoms = list(executor.map(_subtract, range(len(geoms))))

    gdf = gdf.copy()
    gdf["geometry"] = result_geoms
    mask = ~gdf.geometry.is_empty
    logger.info(f"Kept {mask.sum()} of {len(gdf)} polygons after removing overlaps")
    return gdf[mask].reset_index(drop=True)
