"""Turn the agent-reviewed results for the 119 included papers into pipeline result files,
running the same mapping stage (curated mappings + ontology DB). This seeds the knowledge graph today,
before any new model run, and is the format the pipeline writes for new papers."""
from __future__ import annotations
import json, re
from pathlib import Path

from .config import load_config, resolve
from .evaluate import GOLD, gold_values
from .mapping import load_curated, map_paper
from .ontology_db import OntologyDB
from .schemas import FIELDS


def import_reviewed(out_dir: str | Path | None = None, cfg: dict | None = None, llm=None, log=print) -> Path:
    cfg = cfg or load_config()
    db, curated = OntologyDB(cfg=cfg), load_curated()
    out = Path(out_dir) if out_dir else resolve(cfg, "work/reviewed_results/x").parent
    out.mkdir(parents=True, exist_ok=True)
    recs = json.load(open(GOLD, encoding="utf-8"))
    for rec in recs:
        ex = {}
        for f in FIELDS:
            ev = rec["fields"].get(f, {}).get("evidence", "")
            ex[f] = [{"value": v, "evidence": ev, "section": "reviewer"} for v in gold_values(rec, f)]
        maps = map_paper(ex, db, curated, cfg, llm)
        items = [{"kind": "unmapped_term", "element": el, "term": t, "note": r["note"]}
                 for el, d in maps.items() for t, r in d.items() if r["status"] != "mapped"]
        pid = re.sub(r"[^A-Za-z0-9]+", "_", rec["file"]).strip("_")[:80]
        res = {"paper_id": pid, "title": rec["title"], "study_type": rec.get("study_type"), "extraction": ex,
               "mappings": maps, "review_items": items, "status": "needs_review" if items else "done",
               "source": "agent-reviewed v2"}
        (out / f"{pid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"wrote {len(recs)} result files to {out}")
    return out
