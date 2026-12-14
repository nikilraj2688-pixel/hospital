"""
Fix district assignment (using shapely point-in-polygon against data/districts.geojson)
and speciality data quality (no default lists, honest verified/scraped/inferred counts).
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from shapely.geometry import Point, shape

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("fix_data_quality")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DISTRICTS_GEOJSON = DATA_DIR / "districts.geojson"
HOSPITALS_JSON = DATA_DIR / "hospitals.json"
HOSPITALS_CSV = DATA_DIR / "hospitals.csv"
MISMATCHES_CSV = DATA_DIR / "district_mismatches.csv"
MISSING_CSV = DATA_DIR / "missing_details.csv"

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


def infer_from_name(name: str, h_type: str) -> List[str]:
    name_l = name.lower()
    inferred = []
    for kws, label in NAME_INFERENCE_RULES:
        if any(re.search(rf"\b{re.escape(kw)}", name_l) for kw in kws):
            inferred.append(label)
    if inferred:
        return sorted(set(inferred))
    return ["General Clinic"] if h_type == "Clinic" else ["General Hospital"]


def check_std_mismatch(phones: List[str], district: str) -> str:
    joined = " ".join(phones)
    if "0471" in joined and district != "Thiruvananthapuram":
        return "STD 0471 (Thiruvananthapuram)"
    if "0462" in joined and district != "Tirunelveli":
        return "STD 0462 (Tirunelveli)"
    if "04652" in joined and district != "Kanyakumari":
        return "STD 04652 (Kanyakumari)"
    return ""


def main() -> None:
    with open(DISTRICTS_GEOJSON, "r", encoding="utf-8") as f:
        gj = json.load(f)
    polygons = [
        (feat["properties"]["name"], feat["properties"]["state"], shape(feat["geometry"]))
        for feat in gj["features"]
    ]

    with open(HOSPITALS_JSON, "r", encoding="utf-8") as f:
        hospitals: List[Dict[str, Any]] = json.load(f)

    before_counts: Dict[str, int] = {}
    for h in hospitals:
        before_counts[h["district"]] = before_counts.get(h["district"], 0) + 1

    kept: List[Dict[str, Any]] = []
    changed_district = 0
    dropped_outside = 0
    mismatches = []

    for h in hospitals:
        pt = Point(h["longitude"], h["latitude"])
        matched_dist = None
        matched_state = None
        for d_name, d_state, poly in polygons:
            if poly.contains(pt):
                matched_dist = d_name
                matched_state = d_state
                break

        if not matched_dist:
            dropped_outside += 1
            continue

        if matched_dist != h["district"]:
            changed_district += 1
            h["district"] = matched_dist
        h["state"] = matched_state

        std_conflict = check_std_mismatch(h.get("phone") or [], matched_dist)
        if std_conflict:
            mismatches.append({
                "id": h["id"],
                "name": h["name"],
                "assigned_district": matched_dist,
                "phone": "; ".join(h.get("phone") or []),
                "conflict": std_conflict,
            })

        # Fix specialities & data_quality honestly
        sources = h.get("sources") or ["osm"]
        dq = h.setdefault("data_quality", {})
        has_real_spec_source = any(s in sources for s in ("manual_override", "website", "govt_list", "kerala_sha", "kerala_health_dir"))

        if not has_real_spec_source:
            h["specialities"] = infer_from_name(h["name"], h.get("type", "Private"))
            dq["specialities"] = "inferred"
        else:
            if not h.get("specialities"):
                h["specialities"] = infer_from_name(h["name"], h.get("type", "Private"))
                dq["specialities"] = "inferred"
            else:
                dq["specialities"] = "verified" if "manual_override" in sources else "scraped"

        dq["phone"] = "verified" if ("manual_override" in sources and h.get("phone")) else ("scraped" if h.get("phone") else "missing")
        dq["website"] = "verified" if ("manual_override" in sources and h.get("website")) else ("scraped" if h.get("website") else "missing")
        dq["doctors"] = "scraped" if h.get("doctors") else "missing"
        dq["opening_hours"] = "verified" if ("manual_override" in sources and h.get("opening_hours")) else ("scraped" if h.get("opening_hours") else "missing")

        kept.append(h)

    after_counts: Dict[str, int] = {}
    for h in kept:
        after_counts[h["district"]] = after_counts.get(h["district"], 0) + 1

    logger.info("=== District Counts Before vs After Point-in-Polygon ===")
    for d in ("Tirunelveli", "Kanyakumari", "Thiruvananthapuram"):
        logger.info("  %s: %d -> %d", d, before_counts.get(d, 0), after_counts.get(d, 0))
    logger.info("Changed district: %d | Dropped outside all 3 polygons: %d | Total kept: %d",
                changed_district, dropped_outside, len(kept))

    top10 = sorted(kept, key=lambda x: len(x.get("specialities") or []), reverse=True)[:10]
    logger.info("=== Top 10 Hospitals by Speciality Count ===")
    for x in top10:
        logger.info("  %s (%s, %s): %d -> %s", x["name"], x["district"], x["type"], len(x["specialities"]), x["specialities"])

    with open(HOSPITALS_JSON, "w", encoding="utf-8") as f:
        json.dump(kept, f, indent=2, ensure_ascii=False)

    df = pd.DataFrame(kept)
    if not df.empty:
        df["phone"] = df["phone"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["specialities"] = df["specialities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["facilities"] = df["facilities"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["sources"] = df["sources"].apply(lambda x: "; ".join(x) if isinstance(x, list) else "")
        df["doctors"] = df["doctors"].apply(lambda x: "; ".join(f"{d['name']} ({d['speciality']})" for d in x) if isinstance(x, list) else "")
        df["data_quality"] = df["data_quality"].apply(lambda x: json.dumps(x) if isinstance(x, dict) else "")
    df.to_csv(HOSPITALS_CSV, index=False, encoding="utf-8")

    pd.DataFrame(mismatches).to_csv(MISMATCHES_CSV, index=False, encoding="utf-8")
    missing = [{"id": h["id"], "name": h["name"], "district": h["district"], "state": h["state"], "address": h.get("address", "")} for h in kept if not h.get("phone")]
    pd.DataFrame(missing).to_csv(MISSING_CSV, index=False, encoding="utf-8")


if __name__ == "__main__":
    main()
