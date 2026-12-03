"""Term → ontology mapping.

Order of precedence for each extracted term:
 1. curated, audited mappings (data/curated_mappings.json), after alias normalisation;
 2. otherwise candidates retrieved from the local ontology DB and chosen by the model, from the list only;
 3. without a model (dry run), only exact label/synonym hits are accepted.
Every chosen ID is then validated against the ontology DB (exists, not obsolete, label matches) and
match types are corrected by rule (ECTO exposure terms and QUDT quantity kinds are 'related' for substances).
"""
from __future__ import annotations
import json, re
from pathlib import Path

from .ontology_db import OntologyDB, term_link
from .prompts import map_prompt
from .schemas import MappingResult
from .normalize import canonical

CURATED_FILE = Path(__file__).resolve().parent.parent / "data" / "curated_mappings.json"
TIME_RX = [("s", r"\bhz\b|\d\s*(s|sec|seconds?)\b|\bsecond"), ("min", r"min"), ("h", r"hour|\bh\b|\d\s*h\b|-h\b|\bhr\b"),
           ("week", r"week"), ("day", r"\bday|daily|24-h"), ("month", r"month"), ("year", r"year|annual|\byr\b")]


def load_curated(path: Path = CURATED_FILE) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def normalize(element: str, term: str, curated: dict) -> str | None:
    vocab = curated.get(element, {})
    if element in ("units", "indoor_outdoor"):
        term = canonical(element, term)
    if term in vocab:
        return term
    alias = curated.get("aliases", {}).get(element, {}).get(term)
    if alias:
        return alias
    low = term.lower().strip()
    for k in sorted(vocab, key=len, reverse=True):
        if low == k.lower() or low.startswith(k.lower() + " ("):
            return k
    return None


def time_unit(value: str) -> str | None:
    s = value.lower()
    for unit, rx in TIME_RX:
        if re.search(rx, s):
            return unit
    return None


def classify_instrument(name: str, curated: dict) -> dict | None:
    for it in curated["instrument_catalog"]:
        if name == it["name"] or re.search(it["regex"], name):
            return it
    return None


def _entry(c: dict, source: str) -> dict:
    return {"ontology": c.get("ontology") or c["id"].split(":")[0], "id": c["id"], "label": c["label"],
            "link": c.get("link") or term_link(c["id"]), "match": c.get("match", "exact"), "source": source}


def _rule_match(element: str, tid: str, label: str, match: str) -> str:
    if element == "measured_species":
        if tid.startswith("ECTO:") and label.lower().startswith("exposure to") and match in ("exact", "close"):
            return "related"
        if tid.startswith("quantitykind:") and match == "exact":
            return "related"
    return match


def map_terms(element: str, terms: list[str], db: OntologyDB, curated: dict, cfg: dict, llm=None) -> dict:
    """Returns {term: {"normalized": str|None, "mappings": [entry...], "status": mapped|needs curation, "note": str}}"""
    out, pending = {}, []
    prefixes = cfg["element_ontologies"].get(element)
    k = cfg["pipeline"]["candidates_per_term"]
    for term in dict.fromkeys(terms):
        key = normalize(element, term, curated)
        if key and curated[element].get(key):
            out[term] = {"normalized": key, "mappings": [_entry(c, "curated") for c in curated[element][key]],
                         "status": "mapped", "note": "curated mapping"}
            continue
        q = re.sub(r"\s*\(.*?\)", "", term).strip() or term
        cands = db.search(term, prefixes, k=k)
        if q != term:
            seen = {c.id for c in cands}
            cands += [c for c in db.search(q, prefixes, k=k) if c.id not in seen]
        cands = sorted(cands, key=lambda c: -c.score)[:k]
        pending.append((term, cands))
    if not pending:
        return out
    if llm is None:  # dry run: accept only exact label/synonym hits
        for term, cands in pending:
            exact = [c for c in cands if c.score >= 99]
            out[term] = {"normalized": term,
                         "mappings": [_entry({"id": c.id, "label": c.label, "match": _rule_match(element, c.id, c.label, "exact")}, "lexical")
                                      for c in exact[:3]],
                         "status": "mapped" if exact else "needs curation",
                         "note": "exact label/synonym match (no model)" if exact else
                                 "suggestions: " + "; ".join(f"{c.id} {c.label} ({c.score:.0f})" for c in cands[:3])}
        return out
    items = [{"term": t, "candidates": [{"id": c.id, "label": c.label, "definition": c.definition} for c in cands]}
             for t, cands in pending if cands]
    choices = {}
    for i in range(0, len(items), 15):
        res: MappingResult = llm.invoke(map_prompt(element, items[i:i + 15]), MappingResult, "map")
        choices.update({c.term: c for c in res.choices})
    for term, cands in pending:
        allowed = {c.id: c for c in cands}
        ch = choices.get(term)
        maps, rejected = [], []
        if ch:
            for tid, mt in zip(ch.chosen_ids, ch.match_types + ["related"] * len(ch.chosen_ids)):
                if tid not in allowed:
                    rejected.append(f"{tid} (not a candidate)")
                    continue
                ok, why = db.validate(tid, allowed[tid].label)
                if not ok:
                    rejected.append(f"{tid} ({why})")
                    continue
                maps.append(_entry({"id": tid, "label": allowed[tid].label,
                                    "match": _rule_match(element, tid, allowed[tid].label, mt)}, "model"))
        note = (ch.reason if ch else "no model answer") + (f"; rejected {', '.join(rejected)}" if rejected else "")
        out[term] = {"normalized": term, "mappings": maps, "status": "mapped" if maps else "needs curation", "note": note}
    return out


def map_paper(final: dict, db: OntologyDB, curated: dict, cfg: dict, llm=None) -> dict:
    """final: {field: [ {value, evidence, ...} ]} → mappings per SCMS element."""
    vals = lambda f: [v["value"] for v in final.get(f, [])]
    res = {
        "measured_species": map_terms("measured_species", vals("measured_species"), db, curated, cfg, llm),
        "units": map_terms("units", vals("units"), db, curated, cfg, llm),
        "micro_environment": map_terms("micro_environment", vals("micro_environment"), db, curated, cfg, llm),
    }
    io = {}
    for v in vals("indoor_outdoor"):
        key = normalize("indoor_outdoor", v, curated)
        io[v] = {"normalized": key, "mappings": [_entry(c, "curated") for c in curated["indoor_outdoor"].get(key, [])],
                 "status": "mapped" if key else "needs curation", "note": ""}
    res["indoor_outdoor"] = io
    for f in ("data_collection_resolution", "averaging_period"):
        d = {}
        for v in vals(f):
            u = time_unit(v)
            d[v] = {"normalized": u, "mappings": [_entry(c, "curated") for c in curated["time_unit"].get(u, [])],
                    "status": "mapped" if u else "needs curation", "note": ""}
        res[f] = d
    inst = {}
    props = curated["instrument_properties"]
    for v in final.get("instruments_or_data_sources", []):
        name = v["value"] + (f" {v.get('detail', '')}" if v.get("detail") else "")
        it = classify_instrument(name, curated)
        if it:
            role = [_entry(c, "curated") for c in curated["sosa_role"].get(it["sosa_role"], [])]
            extra = [_entry(c, "curated") for c in curated["instrument_class"].get(it["name"], [])]
            inst[v["value"]] = {"normalized": it["name"], "type": it["type"], "manufacturer": it["manufacturer"],
                                "sosa_role": it["sosa_role"], "mappings": role + extra + [_entry(c, "curated") for c in props["MODEL_NAME"]],
                                "status": "mapped", "note": "instrument catalog"}
        else:
            inst[v["value"]] = {"normalized": None, "mappings": [], "status": "needs curation",
                                "note": "not in the instrument catalog: add it to data/curated_mappings.json"}
    res["instruments_or_data_sources"] = inst
    return res
