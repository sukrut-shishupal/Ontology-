"""Score pipeline results against a gold set, field by field (precision, recall, F1).

The bundled gold set (data/reviewed/reviewed_papers.json) is the agent-reviewed 'silver' standard for the 119
included papers. For a publishable number, hand-label ~20 papers in the same format and pass --gold.
"""
from __future__ import annotations
import json, re
from pathlib import Path
from rapidfuzz import fuzz

from .schemas import FIELDS
from .normalize import canonical

GOLD = Path(__file__).resolve().parent.parent / "data" / "reviewed" / "reviewed_papers.json"


def _pid(stem: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_")[:80]


def _n(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.%/³µμ°+ ]", " ", str(s).lower())).strip()


def _match(a: str, b: str) -> bool:
    a, b = _n(a), _n(b)
    return a == b or (min(len(a), len(b)) >= 4 and fuzz.token_set_ratio(a, b) >= 88)


def score_lists(pred: list[str], gold: list[str], field: str | None = None) -> tuple[int, int, int]:
    if field:
        pred = list(dict.fromkeys(canonical(field, x, for_eval=True) for x in pred))
        gold = list(dict.fromkeys(canonical(field, x, for_eval=True) for x in gold))
    used, tp = set(), 0
    for p in pred:
        for i, g in enumerate(gold):
            if i not in used and _match(p, g):
                used.add(i)
                tp += 1
                break
    return tp, len(pred), len(gold)


def gold_values(rec: dict, field: str) -> list[str]:
    v = rec["fields"].get(field, {}).get("values")
    if v is None:
        return []
    v = [v] if isinstance(v, str) else v
    return [x for x in v if x and x != "Not stated"]


def evaluate(results_dir: str | Path, gold_path: str | Path = GOLD, source: str = "extraction") -> dict:
    gold = {_pid(r["file"]): r for r in json.load(open(gold_path, encoding="utf-8"))}
    tot = {f: [0, 0, 0] for f in FIELDS}
    n = 0
    for f in sorted(Path(results_dir).glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        g = gold.get(r["paper_id"])
        if not g:
            continue
        n += 1
        for field in FIELDS:
            pred = [v["value"] for v in (r.get(source) or {}).get(field, [])]
            tp, np_, ng = score_lists(pred, gold_values(g, field), field)
            for i, x in enumerate((tp, np_, ng)):
                tot[field][i] += x
    rows = {}
    for field, (tp, np_, ng) in tot.items():
        p = tp / np_ if np_ else None
        rc = tp / ng if ng else None
        f1 = 2 * p * rc / (p + rc) if p and rc else None
        rows[field] = {"precision": p, "recall": rc, "f1": f1, "tp": tp, "predicted": np_, "gold": ng}
    TP, NP, NG = (sum(v[i] for v in tot.values()) for i in range(3))
    rows["ALL"] = {"precision": TP / NP if NP else None, "recall": TP / NG if NG else None, "tp": TP, "predicted": NP, "gold": NG}
    rows["_papers"] = n
    return rows


def format_table(rows: dict) -> str:
    out = [f"papers scored: {rows['_papers']}", f"{'field':30s} {'precision':>9s} {'recall':>7s} {'pred':>5s} {'gold':>5s}"]
    for k, v in rows.items():
        if k.startswith("_"):
            continue
        fmt = lambda x: f"{x:.2f}" if isinstance(x, float) else "  -"
        out.append(f"{k:30s} {fmt(v['precision']):>9s} {fmt(v['recall']):>7s} {v['predicted']:>5d} {v['gold']:>5d}")
    return "\n".join(out)
