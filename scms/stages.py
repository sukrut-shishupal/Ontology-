"""Pure, deterministic pipeline stages shared by the LangGraph pipeline and by `scms replay`.

Keeping them here (no model calls, no I/O) guarantees that a replay of stored model outputs runs exactly
the same code as a live run, so the numbers in docs/TEST_REPORT.md can be regenerated bit for bit.
"""
from __future__ import annotations
from typing import Callable

from .schemas import FIELDS, Verification

NULLS = {"", "not stated", "not reported", "none", "n/a", "na", "unknown", "not specified"}
ScoreFn = Callable[[dict], float]   # value dict -> evidence score 0-100


def is_null(value: str) -> bool:
    """'Not stated' and friends mean an empty field, not a value."""
    return (value or "").strip().lower() in NULLS


def check_values(values: list[dict], score: ScoreFn, thr: float) -> tuple[list, list]:
    keep, dropped = [], []
    for v in values:
        if is_null(v.get("value", "")):
            continue
        s = score(v)
        (keep if s >= thr else dropped).append({**v, "evidence_score": round(s)})
    return keep, dropped


def check_extraction(extraction: dict, score: ScoreFn, thr: float) -> tuple[dict, list]:
    """Evidence check: keep only values whose quote is found in the paper."""
    new, dropped = {}, []
    for f in FIELDS:
        keep, drop = check_values(extraction.get(f, []), score, thr)
        new[f] = keep
        dropped += [{"field": f, **d} for d in drop]
    return new, dropped


def apply_verification(extraction: dict, ver: Verification, score: ScoreFn, thr: float) -> dict:
    """Apply the verifier's removals and (evidence-checked) additions.
    Returns extraction, disputed fields, feedback for a re-extraction, and a per-field log."""
    ex = {f: list(v) for f, v in extraction.items()}
    disputed, feedback, log = [], [], []
    for chk in ver.checks:
        if chk.field not in ex:
            continue
        rm = {r.lower() for r in chk.remove}
        removed = [v["value"] for v in ex[chk.field] if v["value"].lower() in rm]
        ex[chk.field] = [v for v in ex[chk.field] if v["value"].lower() not in rm]
        adds, rejected = check_values([a.model_dump() for a in chk.add], score, thr)
        have = {v["value"].lower() for v in ex[chk.field]}
        adds = [{**a, "added_by": "verifier"} for a in adds if a["value"].lower() not in have]
        ex[chk.field] += adds
        if chk.verdict != "correct" and (removed or adds):
            disputed.append(chk.field)
            feedback.append(f"- {chk.field}: remove {removed or '[]'}; add {[a['value'] for a in adds] or '[]'}. {chk.reason}")
        log.append({"field": chk.field, "verdict": chk.verdict, "removed": removed,
                    "added": [a["value"] for a in adds], "add_rejected_no_evidence": [a["value"] for a in rejected]})
    if len(ex.get("indoor_outdoor", [])) > 1:
        ex["indoor_outdoor"] = ex["indoor_outdoor"][-1:]
    return {"extraction": ex, "disputed": disputed, "feedback": "\n".join(feedback), "log": log}


def review_items(extraction: dict, disputed: list, mappings: dict) -> list:
    items = [{"kind": "disputed_field", "field": f, "values": [v["value"] for v in extraction.get(f, [])]} for f in disputed]
    items += [{"kind": "unmapped_term", "element": el, "term": t, "note": r["note"]}
              for el, d in mappings.items() for t, r in d.items() if r["status"] != "mapped"]
    return items
