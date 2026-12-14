"""
Fetch real current administrative district boundaries (admin_level=5) for
Tirunelveli, Kanyakumari (Kanniyakumari), and Thiruvananthapuram from OpenStreetMap
via Overpass API, simplify with Shapely, and save to data/districts.geojson.
"""

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List

import requests
from shapely.geometry import LineString, mapping
from shapely.ops import polygonize, unary_union

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("fetch_districts")

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "SouthHospitalLocator/1.0 (DistrictBoundaryFetcher)"
BASE_DIR = Path(__file__).resolve().parent.parent
OUT_FILE = BASE_DIR / "data" / "districts.geojson"

DISTRICTS = [
    {"name": "Tirunelveli", "state": "Tamil Nadu", "osm_names": ["Tirunelveli", "Tirunelveli District"]},
    {"name": "Kanyakumari", "state": "Tamil Nadu", "osm_names": ["Kanniyakumari", "Kanyakumari", "Kanniyakumari District"]},
    {"name": "Thiruvananthapuram", "state": "Kerala", "osm_names": ["Thiruvananthapuram", "Thiruvananthapuram District"]},
]


def fetch_district_geometry(osm_names: List[str], state: str) -> Any:
    # Try Nominatim polygon_geojson first (fast and reliable)
    for name in osm_names:
        try:
            time.sleep(1.1)
            resp = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": f"{name}, {state}, India", "format": "json", "polygon_geojson": 1, "limit": 1},
                headers={"User-Agent": USER_AGENT},
                timeout=30,
            )
            if resp.status_code == 200 and resp.json():
                gj = resp.json()[0].get("geojson")
                if gj and gj.get("type") in ("Polygon", "MultiPolygon"):
                    from shapely.geometry import shape
                    geom = shape(gj)
                    return geom.simplify(0.002, preserve_topology=True)
        except Exception as exc:
            logger.warning("Nominatim boundary failed for %s: %s", name, exc)

    name_filter = "|".join(osm_names)
    query = f"""
    [out:json][timeout:60];
    relation["boundary"="administrative"]["admin_level"="5"]["name"~"^({name_filter})$",i](7.8,76.5,9.5,78.3);
    out geom;
    """
    for attempt in range(1, 4):
        try:
            resp = requests.post(
                OVERPASS_URL,
                data={"data": query},
                headers={"User-Agent": USER_AGENT},
                timeout=70,
            )
            resp.raise_for_status()
            elements = resp.json().get("elements", [])
            if not elements:
                continue
            rel = elements[0]
            lines = []
            for member in rel.get("members", []):
                if member.get("type") == "way" and member.get("geometry"):
                    coords = [(pt["lon"], pt["lat"]) for pt in member["geometry"]]
                    if len(coords) >= 2:
                        lines.append(LineString(coords))
            polys = list(polygonize(lines))
            if polys:
                merged = unary_union(polys)
                return merged.simplify(0.002, preserve_topology=True)
        except Exception as exc:
            logger.warning("Attempt %d failed for %s: %s", attempt, osm_names, exc)
            time.sleep(4)
    return None


def main() -> None:
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    features = []
    for d in DISTRICTS:
        logger.info("Fetching boundary for %s...", d["name"])
        geom = fetch_district_geometry(d["osm_names"], d["state"])
        if geom is None or geom.is_empty:
            logger.error("Could not fetch boundary for %s!", d["name"])
            continue
        centroid = geom.centroid
        features.append({
            "type": "Feature",
            "properties": {
                "name": d["name"],
                "state": d["state"],
                "centroid": [round(centroid.y, 5), round(centroid.x, 5)],
            },
            "geometry": mapping(geom),
        })
        logger.info("  -> %s boundary ready (centroid: %.4f, %.4f)", d["name"], centroid.y, centroid.x)

    geojson = {"type": "FeatureCollection", "features": features}
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(geojson, f)
    logger.info("Saved %s (%d districts)", OUT_FILE, len(features))


if __name__ == "__main__":
    main()
