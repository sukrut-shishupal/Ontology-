"""Command line: python -m scms <command> ...

  build-ontology-db           download/index ECTO, ENVO, UO, OBI, QUDT (+ChEBI, PATO when reachable)
  search "PM2.5" [--in ENVO]  look a term up in the ontology DB
  run PDF_DIR                 run the LangGraph pipeline on every PDF (needs ANTHROPIC_API_KEY)
  review [PAPER_ID]           list papers waiting for review, or resolve one interactively
  import-reviewed             load the agent-reviewed results for the 119 included papers
  kg-build [RESULTS_DIR]      build the RDF knowledge graph from result files
  kg-query FILE.rq            run a SPARQL query against the knowledge graph
  export [RESULTS_DIR] OUT    write results to an Excel workbook
  evaluate [RESULTS_DIR]      precision/recall per field against the gold set
  replay [--pdf-dir DIR]      re-run all deterministic stages on the stored 119-paper test run and check
                              that the scores in docs/TEST_REPORT.md are reproduced
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

from .config import load_config, resolve


def main(argv=None):
    ap = argparse.ArgumentParser(prog="scms", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build-ontology-db"); b.add_argument("--offline", action="store_true")
    b.add_argument("--allow-ontology-drift", action="store_true", help="build even if bundled files differ from MANIFEST.json")
    s = sub.add_parser("search"); s.add_argument("term"); s.add_argument("--in", dest="prefixes", nargs="*"); s.add_argument("-k", type=int, default=8)
    r = sub.add_parser("run"); r.add_argument("pdf_dir"); r.add_argument("--limit", type=int); r.add_argument("--interactive", action="store_true",
                                                                                                         help="pause each paper for human review (LangGraph interrupt)")
    v = sub.add_parser("review"); v.add_argument("paper_id", nargs="?")
    sub.add_parser("import-reviewed")
    k = sub.add_parser("kg-build"); k.add_argument("results_dir", nargs="?")
    q = sub.add_parser("kg-query"); q.add_argument("file")
    e = sub.add_parser("export"); e.add_argument("results_dir"); e.add_argument("out")
    rp = sub.add_parser("replay"); rp.add_argument("--pdf-dir"); rp.add_argument("--out")
    rp.add_argument("--update-expected", action="store_true", help="write the replay scores to docs/test_scores.csv")
    ev = sub.add_parser("evaluate"); ev.add_argument("results_dir", nargs="?"); ev.add_argument("--gold")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)

    if a.cmd == "build-ontology-db":
        from . import ontology_db
        ontology_db.build(cfg, download=not a.offline, strict=not a.allow_ontology_drift)
        ontology_db.build_rdf(cfg)
        print(json.dumps(ontology_db.OntologyDB(cfg=cfg).stats(), indent=1))
    elif a.cmd == "search":
        from .ontology_db import OntologyDB
        for c in OntologyDB(cfg=cfg).search(a.term, a.prefixes, k=a.k):
            print(f"{c.score:5.1f}  {c.id:28s} {c.label}   [{c.matched}]")
    elif a.cmd == "run":
        from .llm import get_llm
        from .pipeline import run_folder
        run_folder(a.pdf_dir, cfg, llm=get_llm(cfg), review_mode="interrupt" if a.interactive else "queue", limit=a.limit)
    elif a.cmd == "review":
        _review(cfg, a.paper_id)
    elif a.cmd == "import-reviewed":
        from .reviewed import import_reviewed
        import_reviewed(cfg=cfg)
    elif a.cmd == "kg-build":
        from . import kg
        kg.build(a.results_dir or resolve(cfg, cfg["pipeline"]["results_dir"] + "/x").parent, cfg)
    elif a.cmd == "kg-query":
        from . import kg
        rows = kg.query(kg.open_store(cfg), Path(a.file).read_text())
        if rows:
            cols = list(rows[0])
            print("\t".join(cols))
            for row in rows:
                print("\t".join(str(row[c]) if row[c] is not None else "" for c in cols))
    elif a.cmd == "export":
        from .export import export
        print(export(a.results_dir, a.out))
    elif a.cmd == "replay":
        from .replay import replay, compare, write_scores
        from .evaluate import format_table
        res = replay(a.out, a.pdf_dir, cfg=cfg)
        print(json.dumps(res["stats"], indent=1))
        print(format_table(res["scores"]))
        if a.update_expected:
            write_scores(res["scores"])
            print("wrote docs/test_scores.csv")
            return 0
        diffs = compare(res["scores"])
        print("REPRODUCED: scores match docs/test_scores.csv" if not diffs else "DIFFERENT:\n  " + "\n  ".join(diffs))
        return 1 if diffs else 0
    elif a.cmd == "evaluate":
        from .evaluate import evaluate, format_table, GOLD
        print(format_table(evaluate(a.results_dir or resolve(cfg, cfg["pipeline"]["results_dir"] + "/x").parent, a.gold or GOLD)))


def _review(cfg, paper_id):
    """Queue mode: edit a saved result. Interrupt mode: resume the paused LangGraph thread."""
    results = resolve(cfg, cfg["pipeline"]["results_dir"] + "/x").parent
    from .pipeline import checkpointer_for, build_graph, resume_review
    if not paper_id:
        for p in sorted(results.glob("*.json")):
            r = json.loads(p.read_text())
            if r.get("status") == "needs_review":
                print(f"{r['paper_id']}: {len(r['review_items'])} items")
        return
    print("For each item, press Enter to accept as is, or type corrected values separated by ';'.")
    path = results / f"{paper_id}.json"
    r = json.loads(path.read_text()) if path.exists() else None
    items = r["review_items"] if r else []
    if not r:  # paused thread (interrupt mode)
        graph = build_graph(cfg, llm=None, checkpointer=checkpointer_for(cfg), review_mode="interrupt")
        snap = graph.get_state({"configurable": {"thread_id": paper_id}})
        items = snap.tasks[0].interrupts[0].value["items"] if snap.tasks and snap.tasks[0].interrupts else []
    fields = {}
    for it in items:
        if it["kind"] == "disputed_field":
            ans = input(f"[{it['field']}] {it['values']} > ").strip()
            if ans:
                fields[it["field"]] = [x.strip() for x in ans.split(";") if x.strip()]
        else:
            print(f"unmapped {it['element']}: {it['term']}  ({it['note']}) — add it to data/curated_mappings.json to map it")
    decision = {"fields": fields, "reviewer": "human"}
    if r:
        for f, vals in fields.items():
            r["extraction"][f] = [{"value": v, "evidence": "set by reviewer", "section": "human"} for v in vals]
        r["status"], r["review_decision"] = "reviewed", decision
        path.write_text(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        resume_review(paper_id, decision, cfg)
    print("saved")


if __name__ == "__main__":
    sys.exit(main())
