"""Synthetic demonstration dataset.

SYNTHETIC DEMO DATA - NOT REAL POLICE RECORDS.

Every record is generated from fixed templates with a fixed random seed. Place
names are fictional; coordinates are arbitrary points around one metropolitan
centre chosen only so that map tiles show streets. No real people, cases or
places are described. Dates are generated relative to the moment the data is
loaded so that "this week" style questions have records to work with.

The dataset is deliberately shaped to exercise the hotspot engine:
five spatial clusters of different density, scattered isolated incidents,
records without coordinates, and a mix of categories, priorities and statuses.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import incidents as repo

if TYPE_CHECKING:
    from .db import Database


DEMO_LABEL = "SYNTHETIC DEMO DATA — NOT REAL POLICE RECORDS."
CENTRE = (12.9716, 77.5946)
SEED = 20261025

# name, offset north (m), offset east (m), spread radius (m), size, category weights
CLUSTERS = [
    ("Riverside Market (fictional)", 900, -1200, 170, 34,
     {"theft": 6, "robbery": 2, "public_disorder": 1, "cyber_fraud": 1}),
    ("Central Bus Terminal (fictional)", -1500, 600, 150, 20,
     {"theft": 4, "assault": 2, "public_disorder": 2}),
    ("Tech Park Gate 2 (fictional)", 3200, 2800, 140, 11,
     {"vehicle_theft": 3, "cyber_fraud": 2, "theft": 1}),
    ("Lakeview Road Junction (fictional)", -2600, -2900, 130, 9,
     {"traffic_incident": 5, "vandalism": 1}),
    ("Old Quarter Lanes (fictional)", 200, 3600, 110, 6,
     {"burglary": 4, "vandalism": 1}),
]
ISOLATED = 22
MISSING_COORDS = 14

AREAS = ["Sector 7 Residential Block", "Hillcrest Colony", "Station Approach Road", "Canal Side Walkway",
         "Greenfield Layout", "Sunrise Apartments", "Ring Road Service Lane", "Mill Compound",
         "Orchard Street", "Harbour Lane", "Temple Square Parking", "University Back Gate",
         "North Industrial Estate", "Palm Grove Avenue", "Civic Library Corner", "Eastgate Flyover",
         "Fishermen's Wharf Road", "Cedar Park", "Market Extension Road", "Silver Oak Enclave",
         "West Depot Yard", "Clocktower Circle"]

TEMPLATES = {
    "theft": [
        "The complainant reported that a mobile phone was taken from a shopping bag while buying vegetables "
        "near {place}. The complainant did not see who took it.",
        "A shopkeeper at {place} reported that cash was taken from the counter drawer while attending to "
        "customers. Two unidentified persons were seen leaving quickly.",
        "The complainant reported that a wallet containing an identity card and some cash went missing in a "
        "crowd near {place}.",
    ],
    "robbery": [
        "The complainant stated that an unidentified person on a two-wheeler snatched a handbag near {place} "
        "and rode away. No injuries were reported.",
    ],
    "assault": [
        "A verbal argument over a seat escalated into a physical fight at {place}. One person reported minor "
        "injuries to the arm.",
        "The complainant reported being pushed and hit by an unknown person after a dispute near {place}.",
    ],
    "vehicle_theft": [
        "The complainant reported that a parked motorcycle was missing from {place} when they returned in the "
        "evening. The vehicle had been locked.",
        "A bicycle chained outside {place} was reported missing; the cut lock was left at the spot.",
    ],
    "cyber_fraud": [
        "The complainant received a call claiming to be from a bank and shared a one-time password; money was "
        "debited soon after. The complainant was at {place} at the time.",
        "A buyer at {place} paid an online seller in advance for a phone that was never delivered.",
    ],
    "vandalism": [
        "Windows of a parked car at {place} were found broken in the morning. Nothing was reported missing.",
        "Public benches and a notice board at {place} were found damaged.",
    ],
    "public_disorder": [
        "Residents reported a loud group causing disturbance late at night near {place}.",
    ],
    "traffic_incident": [
        "Two vehicles collided at {place} during the evening rush. One driver reported a minor injury.",
        "A delivery van hit a road divider at {place}; traffic was disrupted for about an hour.",
    ],
    "burglary": [
        "The complainant returned home to find the door lock broken and a laptop and jewellery missing "
        "from a house in {place}.",
        "A locked shop shutter at {place} was found forced open in the morning; stock was reported missing.",
    ],
    "missing_person": [
        "A family reported that an elderly relative left home near {place} in the morning and has not "
        "returned. The relative was wearing a blue shirt.",
    ],
    "other": [
        "A resident reported an unattended bag near {place}; it was later claimed by its owner.",
    ],
}


def _offset(lat: float, lon: float, north_m: float, east_m: float) -> tuple[float, float]:
    dlat = north_m / 111320.0
    dlon = east_m / (111320.0 * math.cos(math.radians(lat)))
    return round(lat + dlat, 6), round(lon + dlon, 6)


def _weighted(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def generate(now: datetime | None = None) -> list[dict[str, Any]]:
    """Return a list of validated-shape incident dicts (no DB access)."""
    rng = random.Random(SEED)
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    records = []

    def make(category: str, place: str, lat: float | None = None, lon: float | None = None,
             recent_bias: bool = False) -> None:
        days_back = rng.choice([rng.uniform(0, 7), rng.uniform(0, 7)]) if recent_bias else rng.uniform(0, 120)
        occurred = now - timedelta(days=days_back, hours=rng.uniform(0, 12))
        occurred = occurred.replace(minute=rng.choice([0, 10, 15, 20, 30, 40, 45, 50]))
        reported = min(now, occurred + timedelta(hours=rng.uniform(0.3, 30)))
        if reported < occurred:
            reported = occurred
        narrative = rng.choice(TEMPLATES[category]).format(place=place)
        r = rng.random()
        priority = "high" if r < 0.16 else "medium" if r < 0.6 else "low"
        if category in ("robbery", "assault", "missing_person") and rng.random() < 0.5:
            priority = "high"
        s = rng.random()
        status = "new" if s < 0.25 else "under_review" if s < 0.55 else "verified" if s < 0.8 else "closed"
        records.append({
            "narrative": narrative,
            "category": category,
            "occurred_at": None if rng.random() < 0.08 else occurred.strftime("%Y-%m-%dT%H:%M"),
            "reported_at": reported.strftime("%Y-%m-%dT%H:%M"),
            "location_text": place,
            "latitude": lat,
            "longitude": lon,
            "priority": priority,
            "status": status,
        })

    for name, north, east, spread, size, weights in CLUSTERS:
        clat, clon = _offset(CENTRE[0], CENTRE[1], north, east)
        for i in range(size):
            dist = spread * math.sqrt(rng.random())
            angle = rng.uniform(0, 2 * math.pi)
            lat, lon = _offset(clat, clon, dist * math.cos(angle), dist * math.sin(angle))
            make(_weighted(rng, weights), name, lat, lon, recent_bias=(i % 4 == 0))

    categories = list(TEMPLATES)
    for i in range(ISOLATED):
        angle = 2 * math.pi * i / ISOLATED + rng.uniform(-0.08, 0.08)
        dist = rng.uniform(4800, 7800)
        lat, lon = _offset(CENTRE[0], CENTRE[1], dist * math.cos(angle), dist * math.sin(angle))
        make(categories[i % len(categories)], AREAS[i % len(AREAS)] + " (fictional)", lat, lon,
             recent_bias=(i % 5 == 0))

    for i in range(MISSING_COORDS):
        place = AREAS[(i * 3) % len(AREAS)] + " (fictional, coordinates not recorded)"
        make(categories[(i + 4) % len(categories)], place, recent_bias=(i % 4 == 0))

    records.sort(key=lambda r: r["occurred_at"] or r["reported_at"])
    for i, r in enumerate(records, start=1):
        r["ref"] = f"DEMO-{i:04d}"
    return records


def demo_count(db: Database) -> int:
    return db.query_one("SELECT COUNT(*) AS n FROM incidents WHERE source = 'demo'")["n"]


def load(db: Database, now: datetime | None = None) -> dict[str, Any]:
    """Insert the demo dataset unless already present. Never touches other records."""
    existing = demo_count(db)
    if existing:
        return {"status": "already_loaded", "inserted": 0, "demo_records": existing}
    rows = generate(now)
    with db.transaction() as conn:
        for r in rows:
            ref = r.pop("ref")
            repo.insert(conn, r, "demo", source_detail=DEMO_LABEL, ref=ref)
    return {"status": "loaded", "inserted": len(rows), "demo_records": len(rows)}


def remove(db: Database) -> int:
    with db.transaction() as conn:
        cur = conn.execute("DELETE FROM incidents WHERE source = 'demo'")
    return cur.rowcount


def reset(db: Database, now: datetime | None = None) -> dict[str, Any]:
    """Remove only synthetic demo records and load a fresh copy."""
    removed = remove(db)
    result = load(db, now)
    result["removed"] = removed
    result["status"] = "reset"
    return result
