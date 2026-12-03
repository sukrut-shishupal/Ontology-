"""Build a Hugging Face dataset from the verified project data.

Unlike LLM-generated QA sets, every row here is derived deterministically from checked sources:
  * term mappings: curated/audited mappings and ontology-DB exact matches, IDs validated against the releases
  * term definitions: labels and definitions read from the ontology releases (ECTO, ENVO, UO, OBI, QUDT)
  * mapping judgements: the curator audit's verdicts with their reasons (why a match is exact / related / wrong)
  * extractions: agent-reviewed SCMS values for 119 papers, each with the reviewer's evidence note
  * SPARQL: questions, queries and the answers the knowledge graph returns
No paper full text is included.

Run from the repository root after `python -m scms build-ontology-db` and
`python -m scms import-reviewed && python -m scms kg-build work/reviewed_results`:
    python scripts/build_hf_dataset.py
"""
from __future__ import annotations
import json, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scms import kg  # noqa: E402
from scms.config import load_config, resolve  # noqa: E402
from scms.ontology_db import OntologyDB  # noqa: E402

OUT = ROOT / "dataset" / "data"
ELEMENT_NAME = {"measured_species": "Measured Species", "units": "Unit", "micro_environment": "Micro-environment",
                "indoor_outdoor": "Indoor/Outdoor Data Collection", "data_collection_resolution": "Data Collection Resolution",
                "averaging_period": "Averaging Period", "instruments_or_data_sources": "Instrument (Model Name)",
                "country": "Country", "state_region": "State (Province)", "city": "City"}
SYSTEM = "You are an ontology curator for the Sensor Common Metadata Specification (SCMS) used in environmental exposure research."


def onto_of(tid: str) -> str:
    p = tid.split(":")[0]
    return {"unit": "QUDT", "quantitykind": "QUDT", "CHEBI": "ChEBI"}.get(p, p)


def main():
    cfg = load_config()
    db = OntologyDB(cfg=cfg)
    curated = json.load(open(ROOT / "data/curated_mappings.json", encoding="utf-8"))
    audit = json.load(open(ROOT / "docs/mapping_audit.json", encoding="utf-8"))
    reviewed = json.load(open(ROOT / "data/reviewed/reviewed_papers.json", encoding="utf-8"))
    results = {json.loads(p.read_text())["paper_id"]: json.loads(p.read_text())
               for p in sorted(resolve(cfg, "work/reviewed_results/x").parent.glob("*.json"))}
    OUT.mkdir(parents=True, exist_ok=True)
    instr, mappings, extractions, defs_seen = [], [], [], set()

    def add(task, instruction, output, inp="", ontology="", source=""):
        instr.append({"task": task, "instruction": f"{SYSTEM}\n\n{instruction}", "input": inp, "output": output,
                      "ontology": ontology, "source": source})

    # 1. term mappings (curated + mapped terms seen in the 119 papers), one table row per (term, ontology ID)
    terms = defaultdict(dict)
    for el in ("measured_species", "units", "micro_environment", "indoor_outdoor"):
        for term, entries in curated.get(el, {}).items():
            terms[(el, term)] = {"entries": entries, "how": "curated (audited)"}
    for r in results.values():
        for el, d in r["mappings"].items():
            if el in ("instruments_or_data_sources", "data_collection_resolution", "averaging_period"):
                continue
            for t, m in d.items():
                key = (el, m.get("normalized") or t)
                if m["status"] == "mapped" and key not in terms:
                    terms[key] = {"entries": m["mappings"], "how": m["note"]}
    for (el, term), info in sorted(terms.items()):
        ents = [e for e in info["entries"] if e.get("id")]
        if not ents:
            continue
        lines = []
        for e in ents:
            t = db.get(e["id"])
            valid = bool(t) and not t["obsolete"] if ":" in e["id"] and onto_of(e["id"]) in ("ChEBI", "ENVO", "ECTO", "UO", "OBI", "QUDT", "PATO") else None
            mappings.append({"scms_element": ELEMENT_NAME.get(el, el), "term": term, "ontology": e.get("ontology") or onto_of(e["id"]),
                             "id": e["id"], "label": e["label"], "match_type": e["match"], "link": e.get("link", ""),
                             "id_validated_against_release": valid, "provenance": info["how"]})
            lines.append(f"- {e['id']} ({e['label']}) — skos:{e['match'].split()[0]}Match")
        add("map_term", f"Map the SCMS {ELEMENT_NAME.get(el, el)} term \"{term}\" to ontology terms. Give each ID, its label and the SKOS match type.",
            "\n".join(lines), ontology=", ".join(sorted({onto_of(e['id']) for e in ents})), source=info["how"])
        # 2. definitions of every mapped class
        for e in ents:
            t = db.get(e["id"]) if ":" in e["id"] else None
            if t and t["definition"] and e["id"] not in defs_seen:
                defs_seen.add(e["id"])
                parents = [db.get(p)["label"] for p in t["parents"] if db.get(p)][:3]
                add("define_term", f"What does {e['id']} denote, and where does it sit in its ontology?",
                    f"{t['id']} is \"{t['label']}\" in {onto_of(t['id'])}: {t['definition']}" + (f" Parent class(es): {', '.join(parents)}." if parents else ""),
                    ontology=onto_of(t["id"]), source=f"{t['source']} release")

    # 3. curator judgements: why a match type or term is right or wrong
    for a in audit:
        if a["verdict"] == "keep" or not a.get("reason"):
            continue
        cur = f"{a['ontology']} {a['id']}".strip()
        q = (f"Is the mapping of the SCMS term \"{a['term']}\" to {cur} correct? If not, how should it change?" if a["verdict"] != "add"
             else f"Is there an ontology term that should be added for the SCMS term \"{a['term']}\"?")
        ans = {"change_match_type": f"Change the match type to {a.get('new_match_type')}.",
               "replace": f"Replace it with {a.get('replacement_id')} ({a.get('replacement_label')}), match type {a.get('new_match_type')}.",
               "remove": "Remove this mapping.",
               "add": f"Add {a.get('replacement_id')} ({a.get('replacement_label')}) as a {a.get('new_match_type')} match."}[a["verdict"]]
        add("judge_mapping", q, f"{ans} Reason: {a['reason']}", ontology=a["ontology"] or onto_of(a.get("replacement_id", "x:")), source="curator audit")

    # 4. extractions from the reviewed papers (values + reviewer evidence notes; no paper full text)
    for rec in reviewed:
        for field, d in rec["fields"].items():
            vals = d.get("values")
            vals = [vals] if isinstance(vals, str) else (vals or [])
            vals = [v for v in vals if v and v != "Not stated"]
            pid = rec["file"]
            r = next((x for x in results.values() if x["title"] == rec["title"]), None)
            for v in vals:
                m = (r or {}).get("mappings", {}).get(field, {}).get(v, {}) if r else {}
                extractions.append({"paper_title": rec["title"], "study_type": rec.get("study_type"), "scms_element": ELEMENT_NAME[field],
                                    "value": v, "normalized": m.get("normalized"), "ontology_ids": [e["id"] for e in m.get("mappings", [])],
                                    "reviewer_evidence": d.get("evidence", ""), "review": "agent-reviewed (silver standard)"})
            if vals and d.get("evidence"):
                add("extract_field", f"From the reviewer's evidence note for the paper \"{rec['title']}\", list the SCMS {ELEMENT_NAME[field]} values.",
                    "; ".join(vals), inp=d["evidence"], source="agent-reviewed paper (evidence note, not full text)")

    # 5. SPARQL over the knowledge graph
    store = kg.open_store(cfg)
    qs = {"instruments_pm25_homes.rq": "Which instruments and data sources measured PM2.5 in homes, and in how many papers?",
          "species_counts.rq": "How many papers measured each species, and which ontology class does each map to?",
          "particulate_rollup.rq": "Which species in the knowledge graph fall under ENVO 'aerosol', and in how many papers?",
          "instruments_by_country.rq": "How many instruments of each SOSA role were used in each study country?"}
    for f, question in qs.items():
        sparql = (ROOT / "queries" / f).read_text()
        rows = kg.query(store, sparql)[:15]
        table = "\n".join(" | ".join(str(v) for v in row.values()) for row in rows)
        add("sparql", f"Write a SPARQL query over the SCMS knowledge graph to answer: {question} Then give the result.",
            f"```sparql\n{sparql.strip()}\n```\nResult (first {len(rows)} rows):\n{table}", ontology="SOSA, SKOS, schema.org", source="knowledge graph query")

    for name, rows in [("instructions", instr), ("term_mappings", mappings), ("extractions", extractions)]:
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    counts = defaultdict(int)
    for r in instr:
        counts[r["task"]] += 1
    summary = {"instructions": len(instr), "by_task": dict(counts), "term_mappings": len(mappings), "extractions": len(extractions)}
    (ROOT / "dataset" / "stats.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
