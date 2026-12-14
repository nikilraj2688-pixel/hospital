"""
South Hospital Locator - Web Scraper
Collects hospital data for Tirunelveli (TN), Kanyakumari (TN), and Thiruvananthapuram (KL)
using OpenStreetMap Overpass API, hospital websites (respecting robots.txt), and Nominatim geocoding.
"""

import csv
import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import pandas as pd
import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("hospital_scraper")

USER_AGENT = "SouthHospitalLocator/1.0 (Educational/Public Health Directory; contact@southhospitallocator.example)"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_FILE = Path(__file__).resolve().parent / "geocode_cache.json"

# District configurations with approximate bounding boxes (south, west, north, east)
# and Overpass area names
DISTRICTS = {
    "Tirunelveli": {
        "state": "Tamil Nadu",
        "bbox": (8.05, 77.15, 9.05, 78.05),
        "osm_names": ["Tirunelveli"],
    },
    "Kanyakumari": {
        "state": "Tamil Nadu",
        "bbox": (8.07, 77.08, 8.56, 77.60),
        "osm_names": ["Kanniyakumari", "Kanyakumari"],
    },
    "Thiruvananthapuram": {
        "state": "Kerala",
        "bbox": (8.28, 76.68, 8.88, 77.30),
        "osm_names": ["Thiruvananthapuram"],
    },
}

SPECIALITY_KEYWORDS = {
    "Cardiology": ["cardiology", "cardiac", "heart"],
    "Orthopaedics": ["orthopaedic", "orthopedic", "ortho", "bone", "joint"],
    "Paediatrics": ["paediatric", "pediatric", "child", "children"],
    "Maternity": ["maternity", "gynaecology", "gynecology", "obstetrics", "obgyn", "women"],
    "Neurology": ["neurology", "neuro", "brain", "spine"],
    "General Medicine": ["general medicine", "internal medicine", "physician"],
    "General Surgery": ["general surgery", "surgery", "surgical"],
    "Ophthalmology": ["ophthalmology", "eye", "vision", "optometry"],
    "Dermatology": ["dermatology", "skin"],
    "ENT": ["ent", "ear nose throat", "otolaryngology"],
    "Dental": ["dental", "dentistry", "tooth", "teeth"],
    "Oncology": ["oncology", "cancer"],
    "Nephrology": ["nephrology", "kidney", "dialysis"],
    "Psychiatry": ["psychiatry", "mental health"],
    "Pulmonology": ["pulmonology", "chest", "respiratory", "lung"],
    "Gastroenterology": ["gastroenterology", "gastro", "liver"],
    "Urology": ["urology"],
    "Ayurveda": ["ayurveda", "ayurvedic"],
    "Homeopathy": ["homeopathy", "homoeopathy"],
    "Siddha": ["siddha"],
    "Emergency & Trauma": ["trauma", "emergency", "critical care"],
}

FACILITY_KEYWORDS = {
    "ambulance": ["ambulance"],
    "pharmacy": ["pharmacy", "medical store", "chemist"],
    "ICU": ["icu", "intensive care", "ccu", "nicu", "picu"],
    "blood bank": ["blood bank", "blood centre", "blood center"],
    "lab": ["lab", "laboratory", "diagnostic", "pathology", "x-ray", "mri", "ct scan", "scan"],
    "parking": ["parking"],
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def load_geocode_cache() -> Dict[str, Optional[Tuple[float, float]]]:
    if CACHE_FILE.exists():
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_geocode_cache(cache: Dict[str, Optional[Tuple[float, float]]]) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)


def geocode_address(address: str, cache: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Geocode an address using Nominatim (max 1 req/sec, cached)."""
    key = address.strip().lower()
    if not key:
        return None
    if key in cache:
        val = cache[key]
        return (val[0], val[1]) if val else None

    time.sleep(1.1)
    try:
        resp = requests.get(
            NOMINATIM_URL,
            params={"q": address, "format": "json", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            if data:
                coords = [float(data[0]["lat"]), float(data[0]["lon"])]
                cache[key] = coords
                return (coords[0], coords[1])
    except Exception as exc:
        logger.debug("Nominatim geocode failed for '%s': %s", address, exc)

    cache[key] = None
    return None


def query_overpass_district(district: str, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Query Overpass API for hospitals in a district."""
    south, west, north, east = cfg["bbox"]
    query = f"""
    [out:json][timeout:60];
    (
      node["amenity"="hospital"]({south},{west},{north},{east});
      way["amenity"="hospital"]({south},{west},{north},{east});
      relation["amenity"="hospital"]({south},{west},{north},{east});
      node["healthcare"="hospital"]({south},{west},{north},{east});
      way["healthcare"="hospital"]({south},{west},{north},{east});
      relation["healthcare"="hospital"]({south},{west},{north},{east});
    );
    out center tags;
    """
    logger.info("Querying Overpass API for %s...", district)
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
            logger.info("Overpass returned %d raw elements for %s", len(elements), district)
            return elements
        except Exception as exc:
            logger.warning("Overpass attempt %d/3 failed for %s: %s", attempt, district, exc)
            if attempt < 3:
                time.sleep(5)
    logger.error("Overpass query failed for %s after 3 attempts.", district)
    return []


def infer_type(tags: Dict[str, str], name: str) -> str:
    """Infer hospital type: Government, Private, or Clinic."""
    op_type = (tags.get("operator:type") or "").lower()
    operator = (tags.get("operator") or "").lower()
    name_l = name.lower()
    healthcare = (tags.get("healthcare") or "").lower()

    if any(k in op_type for k in ["government", "public"]) or any(
        k in name_l or k in operator
        for k in [
            "government",
            "govt",
            "taluk",
            "district hospital",
            "medical college",
            "primary health",
            "phc",
            "chc",
            "esi ",
            "esic",
            "general hospital",
        ]
    ):
        return "Government"
    if healthcare == "clinic" or "clinic" in name_l or "polyclinic" in name_l:
        return "Clinic"
    return "Private"


def parse_phones(tags: Dict[str, str]) -> List[str]:
    """Extract and clean phone numbers from OSM tags."""
    raw = []
    for key in ("contact:phone", "phone", "contact:mobile", "mobile"):
        if tags.get(key):
            raw.extend(re.split(r"[;,/]", tags[key]))
    cleaned = []
    seen = set()
    for p in raw:
        p_clean = re.sub(r"\s+", " ", p).strip()
        if len(re.sub(r"\D", "", p_clean)) >= 6 and p_clean not in seen:
            seen.add(p_clean)
            cleaned.append(p_clean)
    return cleaned


def parse_address(tags: Dict[str, str], district: str, state: str) -> str:
    """Build a clean address string from OSM addr:* tags."""
    parts = []
    for key in (
        "addr:housename",
        "addr:housenumber",
        "addr:street",
        "addr:suburb",
        "addr:place",
        "addr:city",
        "addr:town",
        "addr:village",
    ):
        val = (tags.get(key) or "").strip()
        if val and val not in parts:
            parts.append(val)
    if tags.get("addr:full"):
        return tags["addr:full"].strip()
    if district not in " ".join(parts):
        parts.append(district)
    if state not in " ".join(parts):
        parts.append(state)
    if tags.get("addr:postcode"):
        parts.append(tags["addr:postcode"].strip())
    return ", ".join(parts)


def parse_specialities(tags: Dict[str, str], name: str) -> List[str]:
    """Extract specialities from OSM tags and hospital name."""
    specs = set()
    raw_spec = tags.get("healthcare:speciality") or tags.get("speciality") or ""
    for item in re.split(r"[;,]", raw_spec):
        item = item.strip()
        if item:
            specs.add(item.replace("_", " ").title())

    combined = f"{name} {raw_spec} {tags.get('description', '')}".lower()
    for label, keywords in SPECIALITY_KEYWORDS.items():
        if any(kw in combined for kw in keywords):
            specs.add(label)

    return sorted(specs) if specs else ["General Hospital"]


def can_fetch_url(url: str, robots_cache: Dict[str, bool]) -> bool:
    """Check robots.txt before scraping a website."""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return False
    base = f"{parsed.scheme}://{parsed.netloc}"
    if base in robots_cache:
        return robots_cache[base]

    rp = RobotFileParser()
    rp.set_url(urljoin(base, "/robots.txt"))
    try:
        resp = requests.get(
            urljoin(base, "/robots.txt"),
            headers={"User-Agent": USER_AGENT},
            timeout=5,
        )
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
            allowed = rp.can_fetch(USER_AGENT, url)
        else:
            allowed = True
    except Exception:
        allowed = False
    robots_cache[base] = allowed
    return allowed


def enrich_from_website(
    record: Dict[str, Any], robots_cache: Dict[str, bool]
) -> None:
    """Fetch hospital website (respecting robots.txt & 2s delay) to enrich missing fields."""
    url = record.get("website")
    if not url:
        return
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
        record["website"] = url

    if not can_fetch_url(url, robots_cache):
        logger.debug("Blocked by robots.txt: %s", url)
        return

    time.sleep(2.0)
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
        if resp.status_code != 200 or "text/html" not in resp.headers.get("Content-Type", ""):
            return
        soup = BeautifulSoup(resp.text, "html.parser")
        text = soup.get_text(" ", strip=True)
        text_l = text.lower()

        # Enrich phone if missing
        if not record["phone"]:
            phones = re.findall(r"(?:\+91[\s-]?)?[6-9]\d{9}|\b0\d{2,4}[\s-]?\d{6,8}\b", text)
            if phones:
                record["phone"] = list(dict.fromkeys(p.strip() for p in phones[:3]))

        # Enrich email if missing
        if not record["email"]:
            emails = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
            if emails:
                record["email"] = emails[0]

        # Enrich specialities
        found_specs = set(record["specialities"])
        for label, keywords in SPECIALITY_KEYWORDS.items():
            if any(kw in text_l for kw in keywords):
                found_specs.add(label)
        if len(found_specs) > 1 and "General Hospital" in found_specs:
            found_specs.discard("General Hospital")
        record["specialities"] = sorted(found_specs)

        # Enrich facilities
        found_facs = set(record["facilities"])
        for fac, keywords in FACILITY_KEYWORDS.items():
            if any(kw in text_l for kw in keywords):
                found_facs.add(fac)
        record["facilities"] = sorted(found_facs)

        # Enrich emergency
        if not record["emergency"] and any(
            k in text_l for k in ["24x7 emergency", "24/7 emergency", "emergency care", "casualty"]
        ):
            record["emergency"] = True

        # Enrich doctors (simple heuristic for "Dr. Name")
        if not record["doctors"]:
            doc_matches = re.findall(r"\bDr\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}", text)
            seen_docs = set()
            for d in doc_matches[:5]:
                d_clean = re.sub(r"\s+", " ", d).strip()
                if d_clean not in seen_docs and len(d_clean) > 5:
                    seen_docs.add(d_clean)
                    record["doctors"].append({"name": d_clean, "speciality": "Specialist"})

    except Exception as exc:
        logger.debug("Website enrichment failed for %s: %s", url, exc)


def belongs_to_district(lat: float, lon: float, district: str) -> bool:
    """Check if coordinates fall within the district's bounding box."""
    south, west, north, east = DISTRICTS[district]["bbox"]
    return south <= lat <= north and west <= lon <= east


def deduplicate_hospitals(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove duplicates with same/similar name and nearby coordinates (< 0.25 km)."""
    unique: List[Dict[str, Any]] = []
    for rec in records:
        name_norm = re.sub(r"\W+", "", rec["name"].lower())
        is_dup = False
        for existing in unique:
            ex_norm = re.sub(r"\W+", "", existing["name"].lower())
            if name_norm == ex_norm or (
                len(name_norm) > 6 and (name_norm in ex_norm or ex_norm in name_norm)
            ):
                dist = haversine_km(
                    rec["latitude"], rec["longitude"],
                    existing["latitude"], existing["longitude"],
                )
                if dist < 0.25:
                    is_dup = True
                    # Merge missing fields into existing
                    if not existing["phone"] and rec["phone"]:
                        existing["phone"] = rec["phone"]
                    if not existing["website"] and rec["website"]:
                        existing["website"] = rec["website"]
                    if not existing["email"] and rec["email"]:
                        existing["email"] = rec["email"]
                    break
        if not is_dup:
            unique.append(rec)
    return unique


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    geocode_cache = load_geocode_cache()
    robots_cache: Dict[str, bool] = {}

    all_records: List[Dict[str, Any]] = []
    website_enrich_count = 0
    MAX_WEBSITE_ENRICH = 25  # Cap website fetches so script finishes in reasonable time

    for district, cfg in DISTRICTS.items():
        elements = query_overpass_district(district, cfg)
        state = cfg["state"]

        for el in elements:
            tags = el.get("tags") or {}
            name = (tags.get("name") or tags.get("name:en") or "").strip()
            if not name:
                continue

            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            address = parse_address(tags, district, state)

            if (lat is None or lon is None) and address:
                coords = geocode_address(address, geocode_cache)
                if coords:
                    lat, lon = coords

            if lat is None or lon is None:
                continue

            lat, lon = float(lat), float(lon)
            if not belongs_to_district(lat, lon, district):
                continue

            osm_type = el.get("type", "node")
            osm_id = el.get("id")
            source_url = f"https://www.openstreetmap.org/{osm_type}/{osm_id}"

            emergency_tag = (tags.get("emergency") or "").lower()
            emergency = emergency_tag in ("yes", "true", "24/7")

            website = (tags.get("website") or tags.get("contact:website") or "").strip() or None
            email = (tags.get("email") or tags.get("contact:email") or "").strip() or None
            opening_hours = (tags.get("opening_hours") or "").strip() or None

            record: Dict[str, Any] = {
                "id": f"osm-{osm_type}-{osm_id}",
                "name": name,
                "district": district,
                "state": state,
                "address": address,
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "phone": parse_phones(tags),
                "email": email,
                "website": website,
                "type": infer_type(tags, name),
                "emergency": emergency,
                "specialities": parse_specialities(tags, name),
                "doctors": [],
                "opening_hours": opening_hours,
                "facilities": [],
                "source_url": source_url,
            }

            if website and website_enrich_count < MAX_WEBSITE_ENRICH:
                enrich_from_website(record, robots_cache)
                website_enrich_count += 1

            all_records.append(record)

    save_geocode_cache(geocode_cache)
    cleaned = deduplicate_hospitals(all_records)

    # Log counts per district
    counts = {d: 0 for d in DISTRICTS}
    for r in cleaned:
        counts[r["district"]] = counts.get(r["district"], 0) + 1

    logger.info("=== Hospital Counts per District ===")
    for d, c in counts.items():
        logger.info("  %s: %d hospitals", d, c)
    logger.info("Total unique hospitals: %d", len(cleaned))

    # Save JSON
    json_path = DATA_DIR / "hospitals.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2, ensure_ascii=False)
    logger.info("Saved %s", json_path)

    # Save CSV
    csv_path = DATA_DIR / "hospitals.csv"
    df = pd.DataFrame(cleaned)
    if not df.empty:
        df["phone"] = df["phone"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["specialities"] = df["specialities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["facilities"] = df["facilities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["doctors"] = df["doctors"].apply(
            lambda x: "; ".join(f"{d['name']} ({d['speciality']})" for d in x) if isinstance(x, list) else ""
        )
    df.to_csv(csv_path, index=False, encoding="utf-8")
    logger.info("Saved %s", csv_path)


if __name__ == "__main__":
    main()
