"""Topology cleanup of the skeleton pieces: one graph per network, small loops collapsed, short leaf branches pruned,
degree-2 chains merged into junction-to-junction lines (length-weighted means of the attributes), then smoothed.
"""

import numpy as np
import networkx as nx
from loguru import logger
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely.geometry import LineString, Point
from shapely.ops import polygonize
from shapely.strtree import STRtree

from .tiles import BANDS_MAPPING, MI_COLUMN

PRUNE_MIN_BRANCH = 10.0  # remove leaf branches shorter than this (meters)
COLLAPSE_MAX_LOOP = 20.0  # collapse loops shorter than this to a single junction (meters)
SNAP_TOLERANCE = 0.5  # tolerance for matching endpoints to build graph (meters)
SMOOTH_ITERS = 2  # Chaikin corner-cutting iterations on output lines (0 disables); endpoints pinned
SMOOTH_SIMPLIFY = 0.25  # m; light simplify after smoothing to trim added vertices (0 disables)


def build_graph(records, snap_tolerance):
    """Build a MultiGraph from LineString records. Uses STRtree + union-find for node snapping.

    Stores _u, _v (start/end node) on each edge for later geometry orientation.
    """
    G = nx.MultiGraph()

    # Collect all endpoints
    all_endpoints = []
    for rec in records:
        coords = list(rec["geometry"].coords)
        all_endpoints.append(Point(coords[0]))
        all_endpoints.append(Point(coords[-1]))

    # Build STRtree once over all endpoints
    tree = STRtree(all_endpoints)

    # Union-find to snap nearby endpoints to same node
    parent = list(range(len(all_endpoints)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Snap endpoints within tolerance
    for i, pt in enumerate(all_endpoints):
        for j in tree.query(pt.buffer(snap_tolerance)):
            if j > i and all_endpoints[j].distance(pt) <= snap_tolerance:
                union(i, j)

    # Map each endpoint index to a canonical node id
    canonical = {}
    node_counter = 0

    def get_node(ep_idx):
        nonlocal node_counter
        root = find(ep_idx)
        if root not in canonical:
            canonical[root] = node_counter
            node_counter += 1
        return canonical[root]

    # Build edges (MultiGraph keeps parallel edges)
    for idx, rec in enumerate(records):
        start_node = get_node(idx * 2)
        end_node = get_node(idx * 2 + 1)
        G.add_edge(
            start_node,
            end_node,
            key=idx,
            idx=idx,
            _u=start_node,
            _v=end_node,
            length=rec["geometry"].length,
            score_mean=rec["score_mean"],
        )

    return G


def _effective_degree(G, n):
    """Degree ignoring self-loops (which are artifacts of transitive snapping)."""
    return G.degree(n) - 2 * nx.number_of_selfloops(G.subgraph([n]))


def prune_leaf_branches(G, min_length):
    """Iteratively remove short leaf branches from degree-1 nodes back to junctions.

    Returns True if any edges were removed.
    """
    any_removed = False
    changed = True
    while changed:
        changed = False
        leaves = [n for n in G.nodes() if _effective_degree(G, n) == 1]
        for leaf in leaves:
            if leaf not in G or _effective_degree(G, leaf) != 1:
                continue
            # Walk from leaf toward nearest junction (effective degree >= 3)
            path_edges = []
            path_length = 0.0
            current = leaf
            while _effective_degree(G, current) <= 2:
                neighbors = [n for n in G.neighbors(current) if n != current]
                if not neighbors:
                    break
                if len(path_edges) == 0:
                    next_node = neighbors[0]
                else:
                    prev = path_edges[-1][0] if path_edges[-1][1] == current else path_edges[-1][1]
                    candidates = [n for n in neighbors if n != prev]
                    if not candidates:
                        break
                    next_node = candidates[0]

                # Sum length of all parallel edges between these nodes
                edge_keys = list(G[current][next_node].keys())
                edge_length = sum(G[current][next_node][k]["length"] for k in edge_keys)
                path_edges.append((current, next_node, edge_keys))
                path_length += edge_length

                if _effective_degree(G, next_node) != 2:
                    break
                current = next_node

            # Prune side branches (ending at junction) and short isolated segments
            if path_edges and path_length < min_length:
                last_node = path_edges[-1][1]
                ed = _effective_degree(G, last_node)
                if ed >= 3 or ed == 1:
                    for u, v, keys in path_edges:
                        for k in keys:
                            if G.has_edge(u, v, key=k):
                                G.remove_edge(u, v, key=k)
                    changed = True
                    any_removed = True

        G.remove_nodes_from(list(nx.isolates(G)))
    return any_removed


def _node_coords(G, records):
    """Representative (x, y) per node id, taken from incident edge geometries."""
    coords = {}
    for _, _, d in G.edges(data=True):
        cs = records[d["idx"]]["geometry"].coords
        coords[d["_u"]] = cs[0]
        coords[d["_v"]] = cs[-1]
    return coords


def _contract_nodes(G, records, loop_nodes, cx, cy, merged_into):
    """Contract loop_nodes into one node at (cx, cy).

    Drops every edge internal to loop_nodes, redirects the external edges onto a
    single kept node, and snaps all incident endpoints to (cx, cy), rewriting the
    geometries in `records`. Records each removed node -> survivor in merged_into.
    """
    keep = next(iter(loop_nodes))

    # 1. drop edges internal to the loop
    seen = set()
    internal = []
    for a in loop_nodes:
        for b, kd in G[a].items():
            if b in loop_nodes:
                for k in kd:
                    ek = (min(a, b), max(a, b), k)
                    if ek not in seen:
                        seen.add(ek)
                        internal.append((a, b, k))
    for a, b, k in internal:
        if G.has_edge(a, b, key=k):
            G.remove_edge(a, b, key=k)

    # 2. redirect external edges onto `keep`, snapping the loop-side endpoint to
    #    the centroid; keep _u/_v consistent for the later chain merge
    for n in loop_nodes:
        if n == keep or n not in G:
            continue
        for nbr, kd in list(G[n].items()):
            for k, d in list(kd.items()):
                rec = records[d["idx"]]
                cs = list(rec["geometry"].coords)
                if d["_u"] == n:
                    d["_u"] = keep
                    cs[0] = (cx, cy)
                if d["_v"] == n:
                    d["_v"] = keep
                    cs[-1] = (cx, cy)
                rec["geometry"] = LineString(cs)
                G.add_edge(d["_u"], d["_v"], key=d["idx"], **d)
        G.remove_node(n)
        merged_into[n] = keep

    # 3. snap keep's own incident endpoints to the centroid
    for nbr, kd in list(G[keep].items()):
        for k, d in kd.items():
            rec = records[d["idx"]]
            cs = list(rec["geometry"].coords)
            moved = False
            if d["_u"] == keep:
                cs[0] = (cx, cy)
                moved = True
            if d["_v"] == keep:
                cs[-1] = (cx, cy)
                moved = True
            if moved:
                rec["geometry"] = LineString(cs)


def collapse_small_loops(G, records, max_loop_length):
    """Collapse small loops (minimal faces) into single junctions.

    Finds the minimal faces of the network with shapely.polygonize, then contracts
    each face whose perimeter is below max_loop_length to one node at the face
    centroid (dropping the loop edges, snapping incident lines to that point).

    Polygonize runs on an endpoint-snapped copy of the records: each line's two
    ends are moved to their graph-node coordinate so shared nodes coincide exactly
    (closing the sub-tolerance gaps that defeat geometry-only polygonize) while the
    interior shape — hence the true perimeter — is preserved. This finds every
    minimal face, including ones buried inside a large 2-connected tangle and
    two-node parallel-edge loops (two curves between the same pair of nodes), both
    of which a cycle_basis / biconnected approach misses. Faces sharing nodes are
    handled via `resolve`. Returns True if anything collapsed.
    """
    coords = _node_coords(G, records)
    if not coords:
        return False

    node_ids = list(coords)
    node_pts = [Point(coords[n]) for n in node_ids]
    tree = STRtree(node_pts)

    def node_at(xy):
        p = Point(xy)
        for ci in tree.query(p.buffer(1e-4)):
            if node_pts[ci].distance(p) <= 1e-6:
                return node_ids[ci]
        return None

    # Endpoint-snapped, still-curved copy of every edge -> exact noding for faces
    snapped = []
    for _, _, d in G.edges(data=True):
        cs = list(records[d["idx"]]["geometry"].coords)
        cs[0] = coords[d["_u"]]
        cs[-1] = coords[d["_v"]]
        snapped.append(LineString(cs))

    merged_into = {}

    def resolve(n):
        while n in merged_into:
            n = merged_into[n]
        return n

    any_collapsed = False

    # Remove small self-loops first: a single record that returns to its own node
    # (a spurious skeleton curl). It carries no connectivity, so just drop it; it
    # is also a 1-node "face" that the polygonize pass below cannot contract.
    for u, v, k, d in list(G.edges(keys=True, data=True)):
        if u == v and d["length"] < max_loop_length:
            G.remove_edge(u, v, key=k)
            any_collapsed = True

    for face in polygonize(snapped):
        if face.length >= max_loop_length:
            continue
        # Graph nodes lying on the face boundary (interior curve points ignored)
        loop_nodes = set()
        for xy in face.exterior.coords:
            n = node_at(xy)
            if n is not None:
                r = resolve(n)
                if r in G:
                    loop_nodes.add(r)
        if len(loop_nodes) < 2:
            continue  # 1-node self-loop or already consumed; skip
        c = face.centroid
        _contract_nodes(G, records, loop_nodes, c.x, c.y, merged_into)
        any_collapsed = True
    return any_collapsed


def cleanup_and_merge(records):
    """Build graph once, clean topology, and extract junction-to-junction features.

    Pipeline: build_graph → collapse small loops → prune short leaf branches →
    walk degree-2 chains → merge geometries.
    """
    if not records:
        return records

    # Step 1: Build graph (once)
    logger.debug("Building graph...")
    G = build_graph(records, SNAP_TOLERANCE)
    edges_before = G.number_of_edges()
    logger.debug(
        f"Graph: {G.number_of_nodes()} nodes, {edges_before} edges, {nx.number_connected_components(G)} components"
    )

    # Step 2a: Collapse small loops (faces) to single junctions. Runs to a fixed
    # point internally; removes whole loops and snaps incident lines to the loop
    # centroid, so no residual detour arc survives.
    logger.debug("Collapsing small loops...")
    collapse_small_loops(G, records, COLLAPSE_MAX_LOOP)

    # Step 2b: Prune short leaf branches. Loops are already gone and pruning only
    # removes edges, so this never re-introduces a loop — no outer iteration needed.
    logger.debug("Pruning short leaf branches...")
    prune_leaf_branches(G, PRUNE_MIN_BRANCH)

    G.remove_nodes_from(list(nx.isolates(G)))
    logger.debug(f"After cleanup: {G.number_of_edges()} edges (removed {edges_before - G.number_of_edges()} total)")

    # Step 3: Extract junction-to-junction features by walking degree-2 chains

    # Build edge lookup by idx
    _edge_by_idx = {}
    for u, v, k, data in G.edges(keys=True, data=True):
        _edge_by_idx[data["idx"]] = (u, v, data)

    degree2 = {n for n in G.nodes() if G.degree(n) == 2}
    visited = set()

    def _find_next_edge(current, prev_edge_idx):
        for nb in G.neighbors(current):
            for k, ed in G[current][nb].items():
                if ed["idx"] != prev_edge_idx and ed["idx"] not in visited:
                    return ed["idx"]
        return None

    def walk_chain(start_idx):
        visited.add(start_idx)
        _, _, data = _edge_by_idx[start_idx]
        u, v = data["_u"], data["_v"]
        chain = [(start_idx, u)]

        # Extend toward u (prepend)
        current = u
        prev_edge_idx = start_idx
        while current in degree2:
            next_idx = _find_next_edge(current, prev_edge_idx)
            if next_idx is None:
                break
            visited.add(next_idx)
            _, _, nd = _edge_by_idx[next_idx]
            next_node = nd["_v"] if nd["_u"] == current else nd["_u"]
            chain.insert(0, (next_idx, next_node))
            prev_edge_idx = next_idx
            current = next_node

        # Extend toward v (append)
        current = v
        prev_edge_idx = start_idx
        while current in degree2:
            next_idx = _find_next_edge(current, prev_edge_idx)
            if next_idx is None:
                break
            visited.add(next_idx)
            _, _, nd = _edge_by_idx[next_idx]
            next_node = nd["_v"] if nd["_u"] == current else nd["_u"]
            chain.append((next_idx, current))
            prev_edge_idx = next_idx
            current = next_node

        return chain

    def merge_chain(chain):
        oriented_coords = []
        chain_records = []
        for i, (idx, entry_node) in enumerate(chain):
            rec = records[idx]
            chain_records.append(rec)
            coords = list(rec["geometry"].coords)
            _, _, data = _edge_by_idx[idx]
            if data["_u"] != entry_node:
                coords = list(reversed(coords))
            if i == 0:
                oriented_coords.extend(coords)
            else:
                oriented_coords.extend(coords[1:])

        lengths = [r["geometry"].length for r in chain_records]
        total_length = sum(lengths)
        rec = {"geometry": LineString(oriented_coords)}
        attr_keys = (
            "score_mean",
            "tpi_mean",
            "depth_mean",
            "width_mean",
            "mound_height_mean",
            "mound_vol_density_mean",
            *(f"{c}_mean" for c in BANDS_MAPPING),
        )
        if MI_COLUMN in chain_records[0]:
            attr_keys += (MI_COLUMN,)
        for key in attr_keys:
            vals = [r.get(key, 0) for r in chain_records]
            rec[key] = sum(v * ln for v, ln in zip(vals, lengths)) / total_length if total_length > 0 else 0

        codes = set()
        for r in chain_records:
            codes.update(c for c in r.get("arealdekkekode", "").split(" / ") if c)
        rec["arealdekkekode"] = " / ".join(sorted(codes, key=int))
        return rec

    merged = []

    # Walk chains starting from edges touching non-degree-2 nodes first
    for idx, (u, v, data) in _edge_by_idx.items():
        if idx in visited:
            continue
        if u not in degree2 or v not in degree2:
            chain = walk_chain(idx)
            if len(chain) > 1:
                merged.append(merge_chain(chain))
            else:
                merged.append(records[chain[0][0]])

    # Remaining unvisited edges are pure degree-2 loops
    for idx in list(_edge_by_idx):
        if idx in visited:
            continue
        chain = walk_chain(idx)
        if len(chain) > 1:
            merged.append(merge_chain(chain))
        else:
            merged.append(records[chain[0][0]])

    logger.debug(f"Merged {G.number_of_edges()} edges into {len(merged)} features")
    return merged


def _chaikin(pts, iters):
    """Chaikin corner-cutting with fixed endpoints (each iteration ~doubles vertices)."""
    for _ in range(iters):
        if len(pts) < 3:
            break
        p0, p1 = pts[:-1], pts[1:]
        cut = np.empty((2 * len(p0), 2), dtype=float)
        cut[0::2] = p0 + 0.25 * (p1 - p0)  # 1/4 points
        cut[1::2] = p0 + 0.75 * (p1 - p0)  # 3/4 points
        pts = np.vstack([pts[0], cut, pts[-1]])
    return pts


def smooth_line(geom, iters):
    """Smooth a LineString by Chaikin corner-cutting with endpoints kept fixed, so
    shared junctions stay coincident and network topology is preserved. Falls back to
    the original geometry if the smoothed line would self-intersect.
    """
    if iters <= 0 or geom is None or geom.is_empty or geom.geom_type != "LineString":
        return geom
    coords = np.asarray(geom.coords, dtype=float)
    if len(coords) < 3:
        return geom
    sm = LineString(_chaikin(coords, iters))
    return sm if sm.is_simple else geom


def network_labels(ends):
    """Label each line with its connected network, without building a graph of the whole country.

    Any two endpoints within SNAP_TOLERANCE share a cell in at least one of 4 grids offset by half a cell, so the
    labels never split lines that build_graph would snap together (they may join a few it wouldn't, which is harmless).
    """
    n = len(ends)
    pts = np.vstack([ends[:, :2], ends[:, 2:]])
    size = 2 * SNAP_TOLERANCE
    line = np.tile(np.arange(n, dtype=np.int32), 2)
    rows, cols, n_cells = [], [], 0
    for off in ((0, 0), (0.5, 0), (0, 0.5), (0.5, 0.5)):
        cell = np.floor(pts / size + off).astype(np.int64)
        cell -= cell.min(axis=0)
        _, inv, counts = np.unique(
            cell[:, 0] * (cell[:, 1].max() + 1) + cell[:, 1], return_inverse=True, return_counts=True
        )
        shared = counts[inv] > 1  # a cell holding a single endpoint connects nothing
        rows.append(line[shared])
        cols.append((n + n_cells + inv[shared]).astype(np.int32))
        n_cells += len(counts)
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    graph = coo_matrix((np.ones(len(rows), np.int8), (rows, cols)), shape=(n + n_cells, n + n_cells)).tocsr()
    return connected_components(graph, directed=False)[1][:n]
