"""Hotspot engine: explainable spatial aggregation of recorded incident coordinates.

This module is pure Python and independent of the web layer and of the map
visualisation. Two methods are available:

* ``dbscan`` (default) - density clustering. A record is a *core* record when at
  least ``min_points`` records (itself included) lie within ``radius_m`` metres.
  Core records that are within ``radius_m`` of each other are joined into one
  cluster together with their border records. Records that belong to no
  cluster are reported as isolated (noise). Distances are great-circle
  (haversine) distances.
* ``grid`` - fixed grid aggregation. The map is divided into square cells of
  ``cell_m`` metres (latitude rows of fixed height; the column width is scaled
  by cos(latitude) of the row centre so cells stay approximately square). A
  cell is a hotspot when it holds at least ``min_points`` records. Clusters
  that straddle a cell edge are split across cells - a known grid limitation.

Intensity rules (documented, applied identically to both methods)
------------------------------------------------------------------
* high    : count >= high_at
* medium  : medium_at <= count < high_at
* low     : min_points <= count < medium_at
Defaults: min_points=4, medium_at=8, high_at=15. Validation enforces
min_points <= medium_at <= high_at.

Records without coordinates, or with out-of-range / non-finite / 0,0
coordinates, are excluded from the spatial calculation and counted
separately. Intensity reflects the number of *recorded* incidents only; it is
affected by reporting bias, coverage and sample size and is not a prediction.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from typing import Any, Iterable

from .validation import valid_coordinate_pair

EARTH_RADIUS_M = 6371008.8
METRES_PER_DEG_LAT = 111320.0

DEFAULT_PARAMS = {
    "method": "dbscan",
    "radius_m": 250,
    "cell_m": 500,
    "min_points": 4,
    "medium_at": 8,
    "high_at": 15,
}
LIMITS = {
    "radius_m": (25, 5000),
    "cell_m": (50, 10000),
    "min_points": (2, 500),
    "medium_at": (2, 5000),
    "high_at": (2, 10000),
}

INTENSITY_RULES_TEXT = (
    "Intensity is based only on the number of recorded incidents in a hotspot: "
    "high when count >= {high_at}; medium when {medium_at} <= count < {high_at}; "
    "low when {min_points} <= count < {medium_at}. Fewer than {min_points} nearby "
    "records are treated as isolated incidents, not hotspots."
)
CAVEATS = [
    "Hotspots describe where incidents were recorded in this database; they do not show that a "
    "place or its residents are inherently criminal.",
    "Results are affected by reporting bias, incomplete coverage, data-entry accuracy and small "
    "sample sizes.",
    "A hotspot is not a forecast or a guaranteed future crime location.",
]


class HotspotParamError(ValueError):
    pass


def validate_params(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = dict(raw or {})
    params = dict(DEFAULT_PARAMS)
    method = str(raw.get("method") or params["method"]).strip().lower()
    if method not in ("dbscan", "grid"):
        raise HotspotParamError("method must be 'dbscan' or 'grid'.")
    params["method"] = method
    for key, (low, high) in LIMITS.items():
        if raw.get(key) in (None, ""):
            continue
        try:
            value = float(raw[key])
        except (TypeError, ValueError):
            raise HotspotParamError(f"{key} must be a number.") from None
        if not math.isfinite(value) or value < low or value > high:
            raise HotspotParamError(f"{key} must be between {low} and {high}.")
        params[key] = int(round(value))
    if not params["min_points"] <= params["medium_at"] <= params["high_at"]:
        raise HotspotParamError("Thresholds must satisfy min_points <= medium_at <= high_at.")
    return params


def intensity_for(count: int, params: dict[str, Any]) -> str | None:
    if count >= params["high_at"]:
        return "high"
    if count >= params["medium_at"]:
        return "medium"
    if count >= params["min_points"]:
        return "low"
    return None


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def split_points(records: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """Separate usable coordinates from missing/invalid ones."""
    valid, missing, invalid = [], 0, 0
    for r in records:
        lat, lon = r.get("latitude"), r.get("longitude")
        if lat is None or lon is None or lat == "" or lon == "":
            missing += 1
        elif valid_coordinate_pair(lat, lon):
            valid.append({**r, "latitude": float(lat), "longitude": float(lon)})
        else:
            invalid += 1
    return valid, missing, invalid


def _grid_key(lat: float, lon: float, cell_m: float) -> tuple[int, int, float, float]:
    dlat = cell_m / METRES_PER_DEG_LAT
    row = math.floor(lat / dlat)
    centre_lat = max(-85.0, min(85.0, (row + 0.5) * dlat))
    dlon = cell_m / (METRES_PER_DEG_LAT * math.cos(math.radians(centre_lat)))
    col = math.floor(lon / dlon)
    return row, col, dlat, dlon


def _dbscan(points: list[dict[str, Any]], radius_m: float, min_points: int) -> tuple[list[list[int]], list[int]]:
    """Return list of clusters (lists of point indices) and list of noise indices."""
    n = len(points)
    if n == 0:
        return [], []
    # Bucket index sized to the radius so neighbours are found in the 3x3 buckets.
    buckets = defaultdict(list)
    keys = []
    for i, p in enumerate(points):
        row, col, _, _ = _grid_key(p["latitude"], p["longitude"], radius_m)
        keys.append((row, col))
        buckets[(row, col)].append(i)

    def neighbours(i: int) -> list[int]:
        row, col = keys[i]
        pi = points[i]
        out = []
        for dr in (-1, 0, 1):
            # Column widths differ slightly between rows; widen the search by one column.
            for dc in (-2, -1, 0, 1, 2):
                for j in buckets.get((row + dr, col + dc), ()):
                    pj = points[j]
                    if haversine_m(pi["latitude"], pi["longitude"], pj["latitude"], pj["longitude"]) <= radius_m:
                        out.append(j)
        return out

    labels = [None] * n   # None = unvisited, -1 = noise, k = cluster id
    neigh_cache = {}
    clusters = []
    for i in range(n):
        if labels[i] is not None:
            continue
        nb = neigh_cache.setdefault(i, neighbours(i))
        if len(nb) < min_points:
            labels[i] = -1
            continue
        cid = len(clusters)
        clusters.append([])
        labels[i] = cid
        queue = [j for j in nb if j != i]
        while queue:
            j = queue.pop()
            if labels[j] == -1:
                labels[j] = cid          # border point previously marked noise
            if labels[j] is not None:
                continue
            labels[j] = cid
            nbj = neigh_cache.setdefault(j, neighbours(j))
            if len(nbj) >= min_points:   # core point: expand
                queue.extend(k for k in nbj if labels[k] is None or labels[k] == -1)
    for i, lab in enumerate(labels):
        if lab is not None and lab >= 0:
            clusters[lab].append(i)
    noise = [i for i, lab in enumerate(labels) if lab == -1]
    return clusters, noise


def _summarise(members: list[dict[str, Any]], params: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    count = len(members)
    lat = sum(p["latitude"] for p in members) / count
    lon = sum(p["longitude"] for p in members) / count
    times = sorted(p["event_time"] for p in members if p.get("event_time"))
    ids = sorted(p["id"] for p in members if p.get("id") is not None)
    radius = max(haversine_m(lat, lon, p["latitude"], p["longitude"]) for p in members)
    key_src = params["method"] + ":" + ",".join(map(str, ids))
    locations = Counter(p.get("location_text") for p in members if p.get("location_text"))
    return {
        "key": hashlib.sha1(key_src.encode()).hexdigest()[:12],
        "count": count,
        "intensity": intensity_for(count, params),
        "centroid": {"lat": round(lat, 6), "lon": round(lon, 6)},
        "extent_m": round(radius, 1),
        "categories": dict(Counter(p.get("category") for p in members).most_common()),
        "priorities": dict(Counter(p.get("priority") for p in members).most_common()),
        "time_window": {"first": times[0] if times else None, "last": times[-1] if times else None},
        "top_location": locations.most_common(1)[0][0] if locations else None,
        "incident_ids": ids,
        **extra,
    }


def compute_hotspots(records: Iterable[dict[str, Any]], params: dict[str, Any] | None = None,
                     time_window: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute hotspots from records with keys id, latitude, longitude, category,
    priority, event_time (and optional location_text)."""
    params = validate_params(params)
    valid, missing, invalid = split_points(records)
    hotspots, isolated_ids = [], []

    if params["method"] == "dbscan":
        clusters, noise = _dbscan(valid, params["radius_m"], params["min_points"])
        for members_idx in clusters:
            members = [valid[i] for i in members_idx]
            hotspots.append(_summarise(members, params, {"geometry": "circle"}))
        isolated_ids = [valid[i]["id"] for i in noise]
    else:
        cells = defaultdict(list)
        meta = {}
        for p in valid:
            row, col, dlat, dlon = _grid_key(p["latitude"], p["longitude"], params["cell_m"])
            cells[(row, col)].append(p)
            meta[(row, col)] = (dlat, dlon)
        for (row, col), members in cells.items():
            if len(members) < params["min_points"]:
                isolated_ids.extend(p["id"] for p in members)
                continue
            dlat, dlon = meta[(row, col)]
            bounds = {"south": round(row * dlat, 6), "west": round(col * dlon, 6),
                      "north": round((row + 1) * dlat, 6), "east": round((col + 1) * dlon, 6)}
            hotspots.append(_summarise(members, params, {"geometry": "cell", "cell": f"{row}:{col}",
                                                         "bounds": bounds}))

    hotspots.sort(key=lambda h: (-h["count"], h["centroid"]["lat"], h["centroid"]["lon"]))
    for rank, h in enumerate(hotspots, start=1):
        h["id"] = f"H{rank}"
        h["rank"] = rank
    distribution = Counter(h["intensity"] for h in hotspots)
    return {
        "method": params["method"],
        "params": params,
        "hotspots": hotspots,
        "summary": {
            "hotspot_count": len(hotspots),
            "intensity": {k: distribution.get(k, 0) for k in ("high", "medium", "low")},
            "records_considered": len(records),
            "records_with_valid_coords": len(valid),
            "records_in_hotspots": sum(h["count"] for h in hotspots),
            "isolated_records": len(isolated_ids),
            "missing_coords": missing,
            "invalid_coords": invalid,
        },
        "isolated_ids": sorted(i for i in isolated_ids if i is not None),
        "time_window": time_window or {},
        "rules": INTENSITY_RULES_TEXT.format(**params),
        "caveats": CAVEATS,
    }
