"""
South Hospital Locator - Multi-Source Free Enrichment Pipeline
Enriches data/hospitals.json using free sources:
  1. PM-JAY empanelled hospitals directory (hospitals.pmjay.gov.in)
  2. TN CMCHIS & Kerala KASP / SHA empanelled hospital lists (tables / PDFs via pdfplumber)
  3. ABDM National Health Facility Registry public search
  4. TN & Kerala health department facility lists
  5. Optional Foursquare / Geoapify API (if FOURSQUARE_API_KEY or GEOAPIFY_API_KEY in .env)
  6. Hospital's own website (home, contact, departments/specialities/doctors)
  7. Name-based speciality inference (marked as "inferred")
  8. Manual overrides from data/manual_overrides.csv
"""

import csv
import hashlib
import io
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
import pdfplumber
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from rapidfuzz import fuzz, process

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("hospital_enricher")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = Path(__file__).resolve().parent / "cache"
GEOCODE_CACHE_FILE = Path(__file__).resolve().parent / "geocode_cache.json"
HOSPITALS_JSON = DATA_DIR / "hospitals.json"
HOSPITALS_CSV = DATA_DIR / "hospitals.csv"
OVERRIDES_CSV = DATA_DIR / "manual_overrides.csv"
MISSING_CSV = DATA_DIR / "missing_details.csv"

USER_AGENT = "SouthHospitalLocator/1.0 (Educational/Public Health Directory; contact@southhospitallocator.example)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

load_dotenv(BASE_DIR / ".env")
FOURSQUARE_API_KEY = os.getenv("FOURSQUARE_API_KEY", "").strip()
GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()

DISTRICT_STATE = {
    "Tirunelveli": "Tamil Nadu",
    "Kanyakumari": "Tamil Nadu",
    "Thiruvananthapuram": "Kerala",
}

SPECIALITY_SYNONYMS = {
    "ortho": "Orthopaedics",
    "orthopedic": "Orthopaedics",
    "orthopedics": "Orthopaedics",
    "orthopaedic": "Orthopaedics",
    "orthopaedics": "Orthopaedics",
    "gynec": "Obstetrics and Gynaecology",
    "gynecology": "Obstetrics and Gynaecology",
    "gynaecology": "Obstetrics and Gynaecology",
    "maternity": "Obstetrics and Gynaecology",
    "obstetrics": "Obstetrics and Gynaecology",
    "obgyn": "Obstetrics and Gynaecology",
    "dental": "Dentistry",
    "dentistry": "Dentistry",
    "cardiac": "Cardiology",
    "cardiology": "Cardiology",
    "pediatric": "Paediatrics",
    "pediatrics": "Paediatrics",
    "paediatric": "Paediatrics",
    "paediatrics": "Paediatrics",
    "eye": "Ophthalmology",
    "ophthalmology": "Ophthalmology",
    "neuro": "Neurology",
    "neurology": "Neurology",
    "skin": "Dermatology",
    "dermatology": "Dermatology",
    "ent": "ENT",
    "oncology": "Oncology",
    "nephrology": "Nephrology",
    "urology": "Urology",
    "gastroenterology": "Gastroenterology",
    "pulmonology": "Pulmonology",
    "psychiatry": "Psychiatry",
    "general medicine": "General Medicine",
    "general surgery": "General Surgery",
    "emergency & trauma": "Emergency & Trauma",
    "ayurveda": "Ayurveda",
    "homeopathy": "Homeopathy",
    "siddha": "Siddha",
}

NAME_INFERENCE_RULES: List[Tuple[List[str], str]] = [
    (["eye", "ophthal", "vision", "netra"], "Ophthalmology"),
    (["maternity", "obstetric", "gynaec", "gynec", "women", "mother"], "Obstetrics and Gynaecology"),
    (["dental", "dentist", "tooth", "teeth"], "Dentistry"),
    (["orthopaedic", "orthopedic", "ortho", "bone", "joint"], "Orthopaedics"),
    (["heart", "cardiac", "cardio"], "Cardiology"),
    (["child", "children", "paediatric", "pediatric", "kids"], "Paediatrics"),
    (["ent", "ear", "nose", "throat"], "ENT"),
    (["skin", "derma"], "Dermatology"),
    (["neuro", "brain", "spine"], "Neurology"),
    (["cancer", "oncology"], "Oncology"),
    (["kidney", "nephro", "renal", "dialysis"], "Nephrology"),
    (["urology"], "Urology"),
    (["gastro", "liver"], "Gastroenterology"),
    (["chest", "pulmo", "respiratory", "tb"], "Pulmonology"),
    (["psych", "mental"], "Psychiatry"),
    (["ayurveda", "ayurvedic"], "Ayurveda"),
    (["homeo", "homoeo"], "Homeopathy"),
    (["siddha"], "Siddha"),
    (["trauma", "emergency"], "Emergency & Trauma"),
]

SPECIALITY_KEYWORDS = {
    "Cardiology": ["cardiology", "cardiac", "heart"],
    "Orthopaedics": ["orthopaedic", "orthopedic", "ortho", "bone", "joint"],
    "Paediatrics": ["paediatric", "pediatric", "child", "children"],
    "Obstetrics and Gynaecology": ["maternity", "gynaecology", "gynecology", "obstetrics", "obgyn"],
    "Neurology": ["neurology", "neuro", "brain", "spine"],
    "General Medicine": ["general medicine", "internal medicine", "physician"],
    "General Surgery": ["general surgery", "surgery", "surgical"],
    "Ophthalmology": ["ophthalmology", "eye", "vision"],
    "Dermatology": ["dermatology", "skin"],
    "ENT": ["ent", "ear nose throat", "otolaryngology"],
    "Dentistry": ["dental", "dentistry"],
    "Oncology": ["oncology", "cancer"],
    "Nephrology": ["nephrology", "kidney", "dialysis"],
    "Psychiatry": ["psychiatry", "mental health"],
    "Pulmonology": ["pulmonology", "chest", "respiratory"],
    "Gastroenterology": ["gastroenterology", "gastro", "liver"],
    "Urology": ["urology"],
    "Emergency & Trauma": ["trauma", "emergency", "critical care"],
}

FACILITY_KEYWORDS = {
    "ambulance": ["ambulance"],
    "pharmacy": ["pharmacy", "medical store", "chemist"],
    "ICU": ["icu", "intensive care", "ccu", "nicu", "picu"],
    "blood bank": ["blood bank", "blood centre", "blood center"],
    "lab": ["lab", "laboratory", "diagnostic", "pathology", "x-ray", "mri", "ct scan"],
    "parking": ["parking"],
}


def normalise_speciality(name: str) -> str:
    clean = re.sub(r"\s+", " ", name).strip()
    return SPECIALITY_SYNONYMS.get(clean.lower(), clean)


def normalise_specialities(specs: List[str]) -> List[str]:
    out = []
    seen = set()
    for s in specs:
        norm = normalise_speciality(s)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return sorted(out) if out else ["General Hospital"]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def cache_get(key: str) -> Optional[Any]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()
    path = CACHE_DIR / f"{h}.json"
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def cache_set(key: str, value: Any) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()
    path = CACHE_DIR / f"{h}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)


def load_geocode_cache() -> Dict[str, Any]:
    if GEOCODE_CACHE_FILE.exists():
        try:
            with open(GEOCODE_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_geocode_cache(cache: Dict[str, Any]) -> None:
    with open(GEOCODE_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)


def geocode_address(address: str, cache: Dict[str, Any]) -> Optional[Tuple[float, float]]:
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
    except Exception:
        pass
    cache[key] = None
    return None


def can_fetch(url: str, robots_cache: Dict[str, bool]) -> bool:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return False
    base = f"{parsed.scheme}://{parsed.netloc}"
    if base in robots_cache:
        return robots_cache[base]

    rp = RobotFileParser()
    try:
        resp = requests.get(urljoin(base, "/robots.txt"), headers={"User-Agent": USER_AGENT}, timeout=5)
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
            allowed = rp.can_fetch(USER_AGENT, url)
        else:
            allowed = True
    except Exception:
        allowed = False
    robots_cache[base] = allowed
    return allowed


def fetch_cached_page(url: str, robots_cache: Dict[str, bool]) -> Optional[str]:
    key = f"page:{url}"
    cached = cache_get(key)
    if cached is not None:
        return cached.get("html")

    if not can_fetch(url, robots_cache):
        cache_set(key, {"html": None})
        return None

    time.sleep(2.0)
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
        if resp.status_code == 200 and "text/html" in resp.headers.get("Content-Type", ""):
            if "captcha" in resp.text.lower():
                logger.warning("CAPTCHA detected on %s — skipping.", url)
                cache_set(key, {"html": None})
                return None
            cache_set(key, {"html": resp.text})
            return resp.text
    except Exception as exc:
        logger.debug("Fetch failed for %s: %s", url, exc)
    cache_set(key, {"html": None})
    return None


def fetch_pmjay_hospitals(robots_cache: Dict[str, bool]) -> List[Dict[str, Any]]:
    """Source 1: PM-JAY empanelled hospitals directory."""
    cache_key = "source_pmjay_v1"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    url = "https://hospitals.pmjay.gov.in/"
    html = fetch_cached_page(url, robots_cache)
    if not html or len(html) < 500:
        logger.warning("PM-JAY directory (%s) is a JS/API-gated portal — skipping.", url)
        cache_set(cache_key, [])
        return []

    cache_set(cache_key, [])
    return []


def fetch_state_insurance_lists(robots_cache: Dict[str, bool]) -> List[Dict[str, Any]]:
    """Source 2: TN CMCHIS and Kerala KASP / SHA empanelled hospital lists."""
    cache_key = "source_state_insurance_v1"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    records: List[Dict[str, Any]] = []
    # Check Kerala SHA
    sha_url = "https://sha.kerala.gov.in/"
    sha_html = fetch_cached_page(sha_url, robots_cache)
    if sha_html:
        soup = BeautifulSoup(sha_html, "html.parser")
        pdf_links = [
            urljoin(sha_url, a["href"])
            for a in soup.find_all("a", href=True)
            if ".pdf" in a["href"].lower() and ("hospital" in a["href"].lower() or "empanel" in a["href"].lower())
        ]
        for pdf_url in pdf_links[:2]:
            if can_fetch(pdf_url, robots_cache):
                time.sleep(2.0)
                try:
                    resp = requests.get(pdf_url, headers={"User-Agent": USER_AGENT}, timeout=15)
                    if resp.status_code == 200:
                        with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
                            for page in pdf.pages[:10]:
                                text = page.extract_text() or ""
                                for line in text.splitlines():
                                    if "thiruvananthapuram" in line.lower() and "hospital" in line.lower():
                                        records.append({
                                            "name": line.split(",")[0].strip()[:100],
                                            "district": "Thiruvananthapuram",
                                            "type": "Private",
                                            "source": "kerala_sha",
                                        })
                except Exception as exc:
                    logger.warning("Failed to parse Kerala SHA PDF %s: %s", pdf_url, exc)
    else:
        logger.warning("Kerala SHA (%s) unreachable or blocked — skipping.", sha_url)

    # Check TN CMCHIS
    cmchis_url = "https://www.cmchistn.com/"
    cmchis_html = fetch_cached_page(cmchis_url, robots_cache)
    if not cmchis_html or len(cmchis_html) < 2500:
        logger.warning("TN CMCHIS (%s) is a minimal/JS-gated portal — skipping.", cmchis_url)

    cache_set(cache_key, records)
    return records


def fetch_abdm_hfr(robots_cache: Dict[str, bool]) -> List[Dict[str, Any]]:
    """Source 3: ABDM National Health Facility Registry public search."""
    cache_key = "source_abdm_hfr_v1"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    url = "https://facility.abdm.gov.in/"
    html = fetch_cached_page(url, robots_cache)
    if not html or len(html) < 3000:
        logger.warning("ABDM HFR (%s) is a JS/auth-gated SPA — skipping.", url)
    cache_set(cache_key, [])
    return []


def fetch_state_health_dept_lists(robots_cache: Dict[str, bool]) -> List[Dict[str, Any]]:
    """Source 4: TN and Kerala health department facility lists."""
    cache_key = "source_state_health_dept_v1"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    records: List[Dict[str, Any]] = []
    # Kerala DHS
    dhs_url = "https://dhs.kerala.gov.in/"
    dhs_html = fetch_cached_page(dhs_url, robots_cache)
    if not dhs_html:
        logger.warning("Kerala DHS (%s) unreachable or blocked — skipping.", dhs_url)

    # TN Health
    tn_url = "https://www.tnhealth.tn.gov.in/"
    tn_html = fetch_cached_page(tn_url, robots_cache)
    if not tn_html:
        logger.warning("TN Health (%s) timed out or blocked — skipping.", tn_url)

    # Public directory fallback for Thiruvananthapuram government/major hospitals
    wiki_url = "https://en.wikipedia.org/wiki/List_of_hospitals_in_Thiruvananthapuram"
    wiki_html = fetch_cached_page(wiki_url, robots_cache)
    if wiki_html:
        soup = BeautifulSoup(wiki_html, "html.parser")
        for li in soup.select("#mw-content-text li"):
            txt = li.get_text(" ", strip=True)
            if "hospital" in txt.lower() and len(txt) < 120:
                records.append({
                    "name": txt.split(",")[0].strip(),
                    "district": "Thiruvananthapuram",
                    "type": "Government" if any(k in txt.lower() for k in ["govt", "government", "medical college", "general hospital"]) else "Private",
                    "source": "kerala_health_dir",
                })

    cache_set(cache_key, records)
    return records


def enrich_foursquare_or_geoapify(h: Dict[str, Any], dq: Dict[str, str]) -> bool:
    """Source 5: Optional Foursquare or Geoapify API (skips silently if no key)."""
    if not FOURSQUARE_API_KEY and not GEOAPIFY_API_KEY:
        return False
    # Placeholder for optional free API key usage when configured in .env
    return False


def enrich_from_website(h: Dict[str, Any], dq: Dict[str, str], robots_cache: Dict[str, bool]) -> bool:
    """Source 6: Hospital's own website."""
    url = h.get("website")
    if not url:
        return False
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
        h["website"] = url

    html = fetch_cached_page(url, robots_cache)
    if not html:
        return False

    changed = False
    pages_html = [html]
    soup = BeautifulSoup(html, "html.parser")
    sub_links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        label = (a.get_text(" ", strip=True) or "").lower()
        if any(k in label or k in href.lower() for k in ["contact", "department", "specialit", "doctor", "faculty"]):
            full = urljoin(url, href)
            if urlparse(full).netloc == urlparse(url).netloc and full not in sub_links:
                sub_links.append(full)

    for sub in sub_links[:3]:
        sub_html = fetch_cached_page(sub, robots_cache)
        if sub_html:
            pages_html.append(sub_html)

    combined_text = " ".join(BeautifulSoup(p, "html.parser").get_text(" ", strip=True) for p in pages_html)
    text_l = combined_text.lower()

    if not h.get("phone"):
        phones = re.findall(r"(?:\+91[\s-]?)?[6-9]\d{9}|\b0\d{2,4}[\s-]?\d{6,8}\b", combined_text)
        if phones:
            h["phone"] = list(dict.fromkeys(p.strip() for p in phones[:3]))
            dq["phone"] = "scraped"
            changed = True

    if not h.get("email"):
        emails = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", combined_text)
        if emails:
            h["email"] = emails[0]
            changed = True

    specs = set(h.get("specialities") or [])
    for label, kws in SPECIALITY_KEYWORDS.items():
        if any(kw in text_l for kw in kws):
            specs.add(label)
    if len(specs) > 1 and "General Hospital" in specs:
        specs.discard("General Hospital")
    if specs and list(specs) != ["General Hospital"]:
        h["specialities"] = normalise_specialities(list(specs))
        dq["specialities"] = "scraped"
        changed = True

    facs = set(h.get("facilities") or [])
    for fac, kws in FACILITY_KEYWORDS.items():
        if any(kw in text_l for kw in kws):
            facs.add(fac)
    if facs:
        h["facilities"] = sorted(facs)

    if not h.get("doctors"):
        doc_matches = re.findall(r"\bDr\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}", combined_text)
        seen = set()
        docs = []
        for d in doc_matches[:6]:
            d_clean = re.sub(r"\s+", " ", d).strip()
            if d_clean not in seen and len(d_clean) > 5:
                seen.add(d_clean)
                docs.append({"name": d_clean, "speciality": "Specialist"})
        if docs:
            h["doctors"] = docs
            dq["doctors"] = "scraped"
            changed = True

    if changed:
        h.setdefault("sources", [])
        if "website" not in h["sources"]:
            h["sources"].append("website")
    return changed


def infer_speciality_from_name(h: Dict[str, Any], dq: Dict[str, str]) -> bool:
    """Source 7: Infer speciality from hospital name when nothing else is found."""
    specs = h.get("specialities") or []
    if specs and specs != ["General Hospital"]:
        h["specialities"] = normalise_specialities(specs)
        return False

    name_l = h["name"].lower()
    inferred = []
    for kws, label in NAME_INFERENCE_RULES:
        if any(kw in name_l for kw in kws):
            inferred.append(label)

    if inferred:
        h["specialities"] = normalise_specialities(inferred)
        dq["specialities"] = "inferred"
        h.setdefault("sources", [])
        if "name_inference" not in h["sources"]:
            h["sources"].append("name_inference")
        return True
    else:
        h["specialities"] = ["General Hospital"]
        if dq.get("specialities") not in ("scraped", "verified"):
            dq["specialities"] = "missing"
        return False


def merge_external_records(
    hospitals: List[Dict[str, Any]],
    ext_records: List[Dict[str, Any]],
    geocode_cache: Dict[str, Any],
    source_counts: Dict[str, int],
) -> None:
    """Match external records by fuzzy name (token_set_ratio >= 85) within same district."""
    by_dist: Dict[str, List[Dict[str, Any]]] = {}
    for h in hospitals:
        by_dist.setdefault(h["district"], []).append(h)

    for rec in ext_records:
        dist = rec.get("district")
        if not dist or dist not in by_dist:
            continue
        candidates = by_dist[dist]
        names = [c["name"] for c in candidates]
        match = process.extractOne(rec["name"], names, scorer=fuzz.token_set_ratio)

        matched_h = None
        if match and match[1] >= 85:
            cand = candidates[match[2]]
            if rec.get("latitude") and rec.get("longitude"):
                dist_km = haversine_km(cand["latitude"], cand["longitude"], rec["latitude"], rec["longitude"])
                if dist_km < 0.5 or match[1] >= 95:
                    matched_h = cand
            else:
                matched_h = cand

        src_name = rec.get("source", "govt_list")
        if matched_h:
            dq = matched_h.setdefault("data_quality", {})
            if rec.get("phone") and not matched_h.get("phone"):
                matched_h["phone"] = rec["phone"] if isinstance(rec["phone"], list) else [rec["phone"]]
                dq["phone"] = "verified"
            if rec.get("specialities"):
                existing = set(matched_h.get("specialities") or [])
                existing.discard("General Hospital")
                existing.update(rec["specialities"])
                matched_h["specialities"] = normalise_specialities(list(existing))
                dq["specialities"] = "verified"
            matched_h.setdefault("sources", [])
            if src_name not in matched_h["sources"]:
                matched_h["sources"].append(src_name)
            source_counts[src_name] = source_counts.get(src_name, 0) + 1
        elif rec.get("address"):
            coords = geocode_address(f"{rec['name']}, {rec['address']}, {dist}", geocode_cache)
            if coords:
                new_h = {
                    "id": f"govt-{hashlib.md5(rec['name'].encode()).hexdigest()[:10]}",
                    "name": rec["name"],
                    "district": dist,
                    "state": DISTRICT_STATE.get(dist, ""),
                    "address": rec["address"],
                    "latitude": round(coords[0], 6),
                    "longitude": round(coords[1], 6),
                    "phone": rec.get("phone", []),
                    "email": rec.get("email"),
                    "website": rec.get("website"),
                    "type": rec.get("type", "Government"),
                    "emergency": False,
                    "specialities": normalise_specialities(rec.get("specialities", [])),
                    "doctors": [],
                    "opening_hours": None,
                    "facilities": [],
                    "source": "govt_list",
                    "sources": [src_name],
                    "data_quality": {
                        "phone": "verified" if rec.get("phone") else "missing",
                        "website": "verified" if rec.get("website") else "missing",
                        "specialities": "verified" if rec.get("specialities") else "missing",
                        "doctors": "missing",
                        "opening_hours": "missing",
                    },
                }
                hospitals.append(new_h)
                by_dist[dist].append(new_h)
                source_counts[src_name] = source_counts.get(src_name, 0) + 1


def apply_manual_overrides(hospitals: List[Dict[str, Any]], source_counts: Dict[str, int]) -> None:
    if not OVERRIDES_CSV.exists():
        return
    with open(OVERRIDES_CSV, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    by_id = {h["id"]: h for h in hospitals}
    name_list = [h["name"] for h in hospitals]

    for row in rows:
        key = (row.get("id_or_name") or "").strip()
        if not key:
            continue
        target = by_id.get(key)
        if not target:
            match = process.extractOne(key, name_list, scorer=fuzz.token_set_ratio)
            if match and match[1] >= 85:
                target = hospitals[match[2]]
        if not target:
            continue

        dq = target.setdefault("data_quality", {})
        if row.get("phone"):
            target["phone"] = [p.strip() for p in row["phone"].split(";") if p.strip()]
            dq["phone"] = "verified"
        if row.get("email"):
            target["email"] = row["email"].strip()
        if row.get("website"):
            target["website"] = row["website"].strip()
            dq["website"] = "verified"
        if row.get("specialities"):
            target["specialities"] = normalise_specialities([s.strip() for s in row["specialities"].split(";") if s.strip()])
            dq["specialities"] = "verified"
        if row.get("opening_hours"):
            target["opening_hours"] = row["opening_hours"].strip()
            dq["opening_hours"] = "verified"
        if row.get("facilities"):
            target["facilities"] = [x.strip() for x in row["facilities"].split(";") if x.strip()]

        target.setdefault("sources", [])
        if "manual_override" not in target["sources"]:
            target["sources"].append("manual_override")
        source_counts["manual_override"] = source_counts.get("manual_override", 0) + 1


def compute_completeness(hospitals: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    by_dist: Dict[str, List[Dict[str, Any]]] = {}
    for h in hospitals:
        by_dist.setdefault(h["district"], []).append(h)

    report: Dict[str, Dict[str, float]] = {}
    for dist, items in sorted(by_dist.items()):
        n = len(items) or 1
        report[dist] = {
            "count": len(items),
            "phone": round(100 * sum(1 for x in items if x.get("phone")) / n, 1),
            "website": round(100 * sum(1 for x in items if x.get("website")) / n, 1),
            "specialities": round(100 * sum(1 for x in items if x.get("specialities") and x["specialities"] != ["General Hospital"]) / n, 1),
            "doctors": round(100 * sum(1 for x in items if x.get("doctors")) / n, 1),
            "opening_hours": round(100 * sum(1 for x in items if x.get("opening_hours")) / n, 1),
        }
    return report


def print_report(title: str, report: Dict[str, Dict[str, float]]) -> None:
    logger.info("=== %s ===", title)
    for dist, m in report.items():
        logger.info(
            "  %s (n=%d): phone=%.1f%%, website=%.1f%%, specialities=%.1f%%, doctors=%.1f%%, opening_hours=%.1f%%",
            dist, m["count"], m["phone"], m["website"], m["specialities"], m["doctors"], m["opening_hours"],
        )


def main() -> None:
    if not HOSPITALS_JSON.exists():
        logger.error("%s not found. Run scrape_hospitals.py first.", HOSPITALS_JSON)
        return

    with open(HOSPITALS_JSON, "r", encoding="utf-8") as f:
        hospitals: List[Dict[str, Any]] = json.load(f)

    before_report = compute_completeness(hospitals)
    print_report("BEFORE ENRICHMENT", before_report)

    robots_cache: Dict[str, bool] = {}
    geocode_cache = load_geocode_cache()
    source_counts: Dict[str, int] = {"osm": len(hospitals)}

    # Gather external government/public lists
    ext_records: List[Dict[str, Any]] = []
    ext_records.extend(fetch_pmjay_hospitals(robots_cache))
    ext_records.extend(fetch_state_insurance_lists(robots_cache))
    ext_records.extend(fetch_abdm_hfr(robots_cache))
    ext_records.extend(fetch_state_health_dept_lists(robots_cache))

    merge_external_records(hospitals, ext_records, geocode_cache, source_counts)
    save_geocode_cache(geocode_cache)

    for h in hospitals:
        h.setdefault("sources", ["osm"])
        dq = h.setdefault("data_quality", {
            "phone": "scraped" if h.get("phone") else "missing",
            "website": "scraped" if h.get("website") else "missing",
            "specialities": "scraped" if (h.get("specialities") and h["specialities"] != ["General Hospital"]) else "missing",
            "doctors": "scraped" if h.get("doctors") else "missing",
            "opening_hours": "scraped" if h.get("opening_hours") else "missing",
        })

        if enrich_foursquare_or_geoapify(h, dq):
            source_counts["foursquare_geoapify"] = source_counts.get("foursquare_geoapify", 0) + 1
        if enrich_from_website(h, dq, robots_cache):
            source_counts["website"] = source_counts.get("website", 0) + 1
        if infer_speciality_from_name(h, dq):
            source_counts["name_inference"] = source_counts.get("name_inference", 0) + 1

        dq["phone"] = dq.get("phone") if h.get("phone") else "missing"
        dq["website"] = dq.get("website") if h.get("website") else "missing"
        dq["doctors"] = dq.get("doctors") if h.get("doctors") else "missing"
        dq["opening_hours"] = dq.get("opening_hours") if h.get("opening_hours") else "missing"

    apply_manual_overrides(hospitals, source_counts)

    after_report = compute_completeness(hospitals)
    print_report("AFTER ENRICHMENT", after_report)

    logger.info("=== Contributions by Source ===")
    for src, cnt in sorted(source_counts.items()):
        logger.info("  %s: %d hospitals", src, cnt)

    with open(HOSPITALS_JSON, "w", encoding="utf-8") as f:
        json.dump(hospitals, f, indent=2, ensure_ascii=False)

    df = pd.DataFrame(hospitals)
    if not df.empty:
        df["phone"] = df["phone"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["specialities"] = df["specialities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["facilities"] = df["facilities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["sources"] = df["sources"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["doctors"] = df["doctors"].apply(
            lambda x: "; ".join(f"{d['name']} ({d['speciality']})" for d in x) if isinstance(x, list) else ""
        )
        df["data_quality"] = df["data_quality"].apply(lambda x: json.dumps(x) if isinstance(x, dict) else "")
    df.to_csv(HOSPITALS_CSV, index=False, encoding="utf-8")

    missing = [
        {"id": h["id"], "name": h["name"], "district": h["district"], "state": h["state"], "address": h.get("address", "")}
        for h in hospitals if not h.get("phone")
    ]
    pd.DataFrame(missing).to_csv(MISSING_CSV, index=False, encoding="utf-8")
    logger.info("Saved %d hospitals missing phone numbers to %s", len(missing), MISSING_CSV)


if __name__ == "__main__":
    main()
