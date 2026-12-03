"""Canonical forms for extracted values, so that 'United States' = 'USA', 'µg m−3' = 'µg/m³' and
'US EPA Air Quality System (AQS)' = the catalog entry 'Regulatory monitoring stations (e.g., EPA AQS)'.
Used by the pipeline (before mapping) and by the evaluation (on both sides), so spelling never counts as an error."""
from __future__ import annotations
import re, unicodedata
from functools import lru_cache

COUNTRY = {
    "united states": "USA", "united states of america": "USA", "us": "USA", "u.s.": "USA", "u.s.a.": "USA", "usa": "USA",
    "united kingdom": "UK", "uk": "UK", "england": "UK", "scotland": "UK", "wales": "UK", "great britain": "UK", "northern ireland": "UK",
    "korea": "South Korea", "republic of korea": "South Korea", "south korea": "South Korea",
    "people's republic of china": "China", "pr china": "China", "p.r. china": "China",
}
UNIT_ALIAS = {
    "dba": "dB(A)", "db(a)": "dB(A)", "deg c": "°C", "degc": "°C", "celsius": "°C", "ppbv": "ppb", "ppmv": "ppm",
    "p/cc": "particles/cm³", "pt/cc": "particles/cm³", "#/cm3": "particles/cm³", "n/cm3": "particles/cm³", "cm-3": "particles/cm³",
    "particles/cm3": "particles/cm³", "h-1": "h⁻¹ (per hour)", "1/h": "h⁻¹ (per hour)", "ach": "h⁻¹ (per hour)",
}


def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("−", "-").replace("–", "-").strip()
    return re.sub(r"\s+", " ", s)


def unit_key(s: str) -> str:
    """'µg m−3' / 'ug/m3' / 'μg/m³' → 'μg/m3'"""
    s = _clean(s)
    s = re.sub(r"\s*\(.*?\)\s*$", "", s) or s           # drop trailing qualifiers: '°C (Celsius)'
    s = re.sub(r"^u(?=g|m)", "μ", s)                     # ug → μg
    s = re.sub(r"\s*([a-zA-Zμ]+)\s*-\s*(\d)", r"/\1\2", s) if re.search(r"\s[a-zA-Zμ]+\s*-\s*\d", s) else s  # 'μg m-3' → 'μg/m3'
    return s.replace("³", "3").replace("²", "2").replace(" ", "")


@lru_cache(maxsize=1)
def _unit_index():
    from .mapping import load_curated
    cur = load_curated()
    idx = {}
    for term, ents in cur["units"].items():
        idx[unit_key(term).lower()] = term
        for e in ents:
            idx.setdefault(e["id"], term)
    for k, v in UNIT_ALIAS.items():
        idx[unit_key(k).lower()] = v
    return idx


def canonical(field: str, value: str, db=None, for_eval: bool = False) -> str:
    """for_eval=True keeps instrument names that only fall in a broad catalog class as written, so two
    different datasets of the same class never count as a match when scoring."""
    v = _clean(value)
    if field == "country":
        return COUNTRY.get(v.lower().rstrip("."), v)
    if field == "units":
        idx = _unit_index()
        k = unit_key(v).lower()
        if k in idx:
            return idx[k]
        if db is not None:  # symbol / label match in QUDT, then back to the curated name for that unit
            want = unit_key(v)
            for c in db.search(want, ["unit"], k=5):  # unit symbols are case-sensitive: mbar != Mbar
                if c.score >= 99 and unit_key(c.matched) == want:
                    return idx.get(c.id, c.label)
        return v
    if field == "indoor_outdoor":
        low = v.lower()
        if "indoor" in low and "outdoor" in low or "both" in low:
            return "Indoor and outdoor"
        return "Indoor" if "indoor" in low else "Outdoor" if ("outdoor" in low or "ambient" in low) else v
    if field == "instruments_or_data_sources":
        from .mapping import load_curated, classify_instrument
        it = classify_instrument(v, load_curated())
        if not it or (for_eval and it.get("granularity") == "category"):
            return v
        return it["name"]
    return v
