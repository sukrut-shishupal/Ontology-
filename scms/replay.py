"""`scms replay`: re-run every deterministic stage of the pipeline on stored model outputs and re-score.

Without PDFs, each quote's evidence score is taken from the stored test run (all quotes were found then).
With --pdf-dir, each quote is re-checked against your copy of the paper: the normalised text at the stored
offset must hash to the stored fingerprint. The result files, the scores and the review queue are then
compared with docs/test_scores.csv, so anyone can confirm the reported numbers.
"""
from __future__ import annotations
import csv, hashlib, json, re
from pathlib import Path

from .config import load_config, resolve
from .evaluate import evaluate
from .mapping import load_curated, map_paper
from .normalize import canonical
from .ontology_db import OntologyDB
from .provenance import ROOT, run_info, sha256_file
from .schemas import FIELDS, Verification
from .stages import apply_verification, check_extraction, review_items
from .text import _n, pdf_to_text, sections

FIXTURE = ROOT / "data" / "test_run_2026-12-02" / "model_outputs.json"
EXPECTED = ROOT / "docs" / "test_scores.csv"


def _scorer(text_norm: str | None):
    def score(v: dict) -> float:
        if text_norm is None:  # no PDFs: trust the stored check
            return 100.0 if v.get("evidence_found_in_test") else 0.0
        i, n = v.get("evidence_offset", -1), v.get("evidence_len", 0)
        if i < 0:
            return 0.0
        return 100.0 if hashlib.sha256(text_norm[i:i + n].encode()).hexdigest() == v.get("evidence_sha256") else 0.0
    return score


def replay(out_dir: str | Path | None = None, pdf_dir: str | Path | None = None, fixture: Path = FIXTURE,
           cfg: dict | None = None, log=print) -> dict:
    cfg = cfg or load_config()
    db, curated = OntologyDB(cfg=cfg), load_curated()
    thr = cfg["pipeline"]["evidence_min_similarity"]
    out = Path(out_dir) if out_dir else resolve(cfg, "work/replay_results/x").parent
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        old.unlink()
    fx = json.loads(Path(fixture).read_text(encoding="utf-8"))
    prov = run_info(cfg, mode="replay")
    stats = {"papers": 0, "pdf_checked": 0, "pdf_hash_mismatch": 0, "quote_mismatch": 0, "values": 0,
             "disputed_papers": 0, "needs_review": 0, "unmapped_terms": 0, "unmapped_instruments": 0}
    pdfs = {p.name: p for p in Path(pdf_dir).iterdir()} if pdf_dir else {}
    term_status: dict[tuple, bool] = {}
    for pid, p in fx["papers"].items():
        text_norm = None
        if pdf_dir:
            pdf = pdfs.get(p["pdf_file"])
            if pdf is None:
                log(f"  {pid}: {p['pdf_file']} not found in {pdf_dir}; using the stored evidence check")
            else:
                stats["pdf_checked"] += 1
                if sha256_file(pdf) != p["pdf_sha256"]:
                    stats["pdf_hash_mismatch"] += 1
                text_norm = _n(sections(pdf_to_text(pdf))["full"])
        score = _scorer(text_norm)
        ex, dropped = check_extraction(p["extraction"], score, thr)
        if text_norm is not None:
            stats["quote_mismatch"] += len(dropped)
        vdoc = json.loads(json.dumps(p["verification"]))
        for chk in vdoc.get("checks", []):
            for a in chk.get("add", []):
                a.setdefault("evidence", "")   # the quote itself is not stored, only its fingerprint
        ver = apply_verification(ex, Verification.model_validate(vdoc), score, thr)
        final = ver["extraction"]
        for f, vals in final.items():
            for v in vals:
                v["canonical"] = canonical(f, v["value"], db)
        maps = map_paper(final, db, curated, cfg, llm=None)
        items = review_items(final, ver["disputed"], maps)
        for el, d in maps.items():
            for t, r in d.items():
                term_status[(el, t)] = term_status.get((el, t), False) or r["status"] == "mapped"
        rec = {"paper_id": pid, "title": p["title"], "study_type": p["extraction"].get("study_type"), "extraction": final,
               "mappings": maps, "review_items": items, "status": "needs_review" if items else "done",
               "disputed": ver["disputed"], "verify_log": ver["log"], "provenance": prov}
        (out / f"{pid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        stats["papers"] += 1
        stats["values"] += sum(len(v) for v in final.values())
        stats["disputed_papers"] += bool(ver["disputed"])
        stats["needs_review"] += bool(items)
        stats["unmapped_terms"] += sum(i["kind"] == "unmapped_term" for i in items)
        stats["unmapped_instruments"] += sum(i["kind"] == "unmapped_term" and i["element"] == "instruments_or_data_sources" for i in items)
    stats["distinct_terms"] = len(term_status)
    stats["distinct_terms_mapped"] = sum(term_status.values())
    scores = evaluate(out)
    return {"stats": stats, "scores": scores, "results_dir": str(out)}


def scores_table(scores: dict) -> list[dict]:
    rows = []
    for f in FIELDS + ["ALL"]:
        s = scores[f]
        p, r = s["precision"], s["recall"]
        rows.append({"field": f, "precision": round(p, 3), "recall": round(r, 3),
                     "f1": round(2 * p * r / (p + r), 3) if p and r else None, "predicted": s["predicted"], "gold": s["gold"]})
    return rows


def write_scores(scores: dict, path: Path = EXPECTED):
    rows = scores_table(scores)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def compare(scores: dict, path: Path = EXPECTED, tol: float = 0.0015) -> list[str]:
    """Differences between a replay and the reported scores (empty list = reproduced)."""
    if not path.exists():
        return [f"{path} not found"]
    want = {r["field"]: r for r in csv.DictReader(open(path))}
    diffs = []
    for r in scores_table(scores):
        w = want.get(r["field"])
        if not w:
            diffs.append(f"{r['field']}: not in {path.name}")
            continue
        for k in ("precision", "recall", "predicted", "gold"):
            a, b = float(r[k]), float(w[k])
            if abs(a - b) > (tol if k in ("precision", "recall") else 0):
                diffs.append(f"{r['field']} {k}: replay {a} vs reported {b}")
    return diffs
