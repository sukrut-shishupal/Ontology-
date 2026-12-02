# SCMS literature-to-ontology pipeline

This pipeline reads environmental-health papers (PDFs). It extracts the **Sensor Common Metadata Specification (SCMS)** data elements: measured species, instruments, units, resolution, averaging period, micro-environment, indoor/outdoor setting and location. It then maps each value to ontology terms (ChEBI, ENVO, ECTO, QUDT, UO, OBI, SOSA/SSN, schema.org) and stores everything in an RDF knowledge graph that you can query with SPARQL.

It was built after an audit of a keyword-based first pass. That first pass had **0.80 precision and 0.50 recall**, and only 41% of fields were fully correct. So this design makes accuracy a property of the system rather than of one model call:

| Safeguard | What it prevents |
|---|---|
| Every value needs a **verbatim evidence quote**; `evidence_check` drops values whose quote is not in the paper | Hallucinated values |
| References and affiliations are stripped before extraction; the prompt names known traps | "CO" from "Fort Collins, CO"; author "Park" read as a park; locations from addresses |
| An **independent verifier model** checks every field and can send the paper back (up to 2 rounds) | Missed covariates and instruments; resolution vs averaging mix-ups |
| Ontology IDs come only from a **local ontology database**; every ID is validated (exists, not obsolete, label matches) | Invented or retired IDs |
| SKOS match types are chosen from definitions, and corrected by rule (ECTO "exposure to X" and QUDT quantity kinds are *related*, not *exact*) | Wrong equivalences |
| Disputed fields and unmapped terms go to a **human review queue** (LangGraph interrupt) | Silent errors |
| An **evaluation harness** scores every run against a gold set | Not knowing how accurate it is |

The architecture is also on a shared Whiteboard: https://claude.ai/artifact/TmggnpiLS68mtiauaaC23v

```
ingest → extract → evidence_check → verify ─┬─ disagree & rounds left → extract (with the reviewer's feedback)
                                            └─ agreed / out of rounds → map_terms → review_gate → save
                 ontology DB (SQLite FTS5 + Oxigraph) ──┘                              └→ knowledge graph (RDF)
```

## Install

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m scms build-ontology-db            # ~5 s from the bundled copies in data/ontologies; downloads ChEBI/PATO if reachable
python -m pytest -q                         # 7 tests, no API key needed (a scripted model stands in for Claude)
```

If the repository sits on a network, synced or mounted drive and SQLite reports `disk I/O error`, keep the generated files elsewhere: `export SCMS_WORK_DIR=~/scms-work` (Windows: `set SCMS_WORK_DIR=%USERPROFILE%\scms-work`).

`pdftotext` (poppler) gives better text than the pure-Python fallback: `apt install poppler-utils`, `brew install poppler`, or conda `poppler`.

## Run it on papers

```bash
export ANTHROPIC_API_KEY=...                # your key; it is read from the environment and never stored
python -m scms run "path/to/Included"       # resumable: re-running skips papers already saved
python -m scms review                       # papers waiting for review
python -m scms review <paper_id>            # resolve one interactively
python -m scms export work/results results.xlsx
python -m scms kg-build work/results
python -m scms kg-query queries/instruments_pm25_homes.rq
python -m scms evaluate work/results        # precision/recall per field vs the gold set
```

Use `run --interactive` to pause each paper with open issues (LangGraph `interrupt`) until someone reviews it. Without it, papers finish with status `needs_review` and their items are listed in the Excel "Review Queue" sheet.

Models are set in `config/scms.yaml`. The extractor defaults to `claude-sonnet-5-5` and the verifier to `claude-opus-5-5`, so a stronger model checks the first. The fields, their definitions and the ontologies allowed per element are in the same file, so other projects can reuse the pipeline without changing code.

## Repository layout

- `scms/`, `tests/`, `config/`, `queries/`: the pipeline (LangGraph), ontology database, knowledge graph and evaluation code
- `deliverables/`: the v1 (keyword) and v2 (agent-reviewed) ontology-mapping workbooks for the 119 included papers
- `source_workbooks/`: the SCMS Instrument and Output ontology-mapping workbooks the mappings follow
- The paper PDFs are not included (copyright). Put them in a local folder and run `python -m scms run <folder>`.

## What is already in the repo

- `data/reviewed/reviewed_papers.json`: the 119 included papers with **agent-reviewed** values and evidence. This is the bundled gold set. It is a "silver" standard (AI-reviewed; 7 of 7 corrections spot-checked against the papers held up). For a publishable accuracy number, hand-label about 20 papers in the same format and pass `--gold`.
- `data/curated_mappings.json`: audited term→ontology mappings (210 IDs verified against the releases), aliases, and a catalog of 69 instruments and data sources with SOSA roles.
- `data/ontologies/`: ECTO, ENVO, UO, OBI and QUDT releases (2026), so the ontology DB builds offline.
- `outputs/`: the 119 reviewed papers run through the mapping stage, as an Excel workbook, an RDF knowledge graph (Turtle, ~28k triples) and example query results.
- `docs/baseline_v1_keyword.json`: the first-pass scores, for comparison with your first LLM run.

`python -m scms import-reviewed && python -m scms kg-build work/reviewed_results` rebuilds the knowledge graph from the reviewed set.

## Knowledge graph

Papers, instruments (typed `sosa:Sensor`, `sosa:Sampler`, `sosa:Platform` or `sosa:Procedure`), species, units, micro-environments and places are nodes. Each extracted value is also an `scms:Assertion` with its evidence quote and `prov:wasDerivedFrom` the paper. Local terms link to ontology classes with `skos:exactMatch` / `closeMatch` / `broadMatch` / `narrowMatch` / `relatedMatch`. The `rdfs:subClassOf` chain of every mapped class is copied in, so queries can roll up the hierarchy. See `queries/`.

The knowledge graph already turned up one finding: in ENVO, PM2.5, PM10 and UFP sit under *aerosol → aerosolised solids*, **not** under *particulate environmental material*. So a "particulate matter" roll-up has to start from ENVO:00010505.

## Adding vocabulary

Terms the pipeline cannot map land in the review queue. To map one permanently, add it to `data/curated_mappings.json` (under its element, with ontology/id/label/match). Then run `python -m pytest` and the ID validation. Instruments go in `instrument_catalog`, with a regex and a SOSA role.

## Sharing

Push this folder to a Git repository. `work/` is generated and ignored. Collaborators run the three install commands above. A `Dockerfile` is included for a fixed environment:

```bash
docker build -t scms-pipeline .
docker run --rm -e ANTHROPIC_API_KEY -v "$PWD/papers:/papers" -v "$PWD/work:/app/work" scms-pipeline run /papers
```

## Known limits

- The full ChEBI release (from EBI) and PATO were not reachable where this was built, so only the ChEBI/PATO terms bundled inside ECTO are indexed (about 7,500 ChEBI). `build-ontology-db` adds the full releases on a machine that can reach them.
- Ontology retrieval is lexical (exact/synonym/symbol, then BM25 with fuzzy re-ranking). An embedding index could be added for paraphrased terms.
- The LLM stages have been tested with a scripted model, not yet with live Claude calls: that needs your API key. Run `evaluate` after your first real run to compare against the baseline.
- There are known upstream ontology issues worth reporting: ENVO labels PM10 "respirable" (it is thoracic), and the ChEBI copy in ECTO makes ozone a "cyclic pyrimidine nucleotide".
