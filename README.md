# SCMS literature-to-ontology pipeline

[![tests and replay](https://github.com/sukrut-shishupal/Ontology-/actions/workflows/ci.yml/badge.svg)](https://github.com/sukrut-shishupal/Ontology-/actions/workflows/ci.yml)

This pipeline reads environmental-health papers (PDFs). It extracts the **Sensor Common Metadata Specification (SCMS)** data elements: measured species, instruments, units, resolution, averaging period, micro-environment, indoor/outdoor setting and location. It then maps each value to ontology terms (ChEBI, ENVO, ECTO, QUDT, UO, OBI, SOSA/SSN, schema.org) and stores everything in an RDF knowledge graph that you can query with SPARQL. The specification itself is in `docs/SCMS_4.0-2_specification.pdf`.

It was built after an audit of a keyword-based first pass. That first pass had **0.80 precision and 0.50 recall**, and only 41% of fields were fully correct. So this design makes accuracy a property of the system rather than of one model call:

| Safeguard | What it prevents |
|---|---|
| Every value needs a **verbatim evidence quote**; `evidence_check` drops values whose quote is not in the paper | Hallucinated values |
| References and affiliations are stripped before extraction; the prompt names known traps | "CO" from "Fort Collins, CO"; author "Park" read as a park; locations from addresses |
| An **independent verifier model** checks every field and can send the paper back (up to 2 rounds) | Missed covariates and instruments; resolution vs averaging mix-ups |
| Ontology IDs come only from a **local ontology database**; every ID is validated (exists, not obsolete, label matches) | Invented or retired IDs |
| SKOS match types are chosen from definitions, and corrected by rule (ECTO "exposure to X" and QUDT quantity kinds are *related*, not *exact*) | Wrong equivalences |
| Disputed fields and unmapped terms go to a **human review queue** (LangGraph interrupt) | Silent errors |
| An **evaluation harness** and a **replay** of a stored test run check every change | Not knowing how accurate it is, or when it changes |

The architecture is also on a shared Whiteboard: https://claude.ai/artifact/TmggnpiLS68mtiauaaC23v

```
ingest → extract → evidence_check → verify ─┬─ disagree & rounds left → extract (with the reviewer's feedback)
                                            └─ agreed / out of rounds → map_terms → review_gate → save
                 ontology DB (SQLite FTS5 + Oxigraph) ──┘                              └→ knowledge graph (RDF)
```

## Install

```bash
git clone https://github.com/sukrut-shishupal/Ontology-.git && cd Ontology-
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.lock                        # the exact versions the results were produced with
pip install -e . --no-deps                              # adds the `scms` command
scms build-ontology-db --offline                        # ~5 s, from the checksummed copies in data/ontologies
python -m pytest                                        # 19 tests, no API key needed
```

`requirements.txt` holds the loose version ranges if you need to fit the package into another environment. Python 3.12 and 3.13 are tested.

If the repository sits on a network, synced or mounted drive and SQLite reports `disk I/O error`, keep the generated files elsewhere: `export SCMS_WORK_DIR=~/scms-work` (Windows: `set SCMS_WORK_DIR=%USERPROFILE%\scms-work`).

`pdftotext` (poppler) gives better text than the pure-Python fallback: `apt install poppler-utils`, `brew install poppler`, or conda `poppler`.

## Reproduce the reported results

```bash
scms replay                       # ~3 s: prints the scores and "REPRODUCED: scores match docs/test_scores.csv"
scms replay --pdf-dir path/to/Included    # also re-checks every evidence quote against your copy of the papers
```

The 2026-12-02 test ran the full pipeline on the 119 included papers (`docs/TEST_REPORT.md`). Its model outputs are stored in `data/test_run_2026-12-02/model_outputs.json`. `scms replay` re-runs every deterministic stage on them: evidence check, the verifier's corrections, name standardization, ontology mapping, ID validation and the review queue. It then re-scores against the reviewed set and compares with `docs/test_scores.csv`. It exits with an error if any number differs. The CI workflow runs it on every push.

The stored outputs contain no paper text. Each evidence quote is kept as a fingerprint (sha256, offset and length in the normalized paper text). With `--pdf-dir`, each PDF's sha256 is checked and each quote's fingerprint is recomputed from your copy.

Other things that make runs traceable:

- **Pinned ontologies.** `data/ontologies/MANIFEST.json` records the release, source URL and sha256 of each bundled file. `build-ontology-db` refuses to build from files that differ (`--allow-ontology-drift` overrides this). Downloaded extras (full ChEBI, PATO) are logged as unpinned.
- **Provenance in every result.** Each result file has a `provenance` block: package version, git commit, mode (live or replay), models, temperature, Python and package versions, and short sha256 hashes of the config, prompts, schemas, curated mappings and ontology manifest.
- **One code path.** The live LangGraph pipeline and the replay call the same functions in `scms/stages.py`, so a replay tests the code that runs live.

If you change the curated mappings or the normalization on purpose, run `scms replay --update-expected` and commit the new `docs/test_scores.csv` with the change, so the diff shows the effect.

## Run it on papers

```bash
export ANTHROPIC_API_KEY=...                # your key; it is read from the environment and never stored
scms run "path/to/Included"                 # resumable: re-running skips papers already saved
scms review                                 # papers waiting for review
scms review <paper_id>                      # resolve one interactively
scms export work/results results.xlsx
scms kg-build work/results
scms kg-query queries/instruments_pm25_homes.rq
scms evaluate work/results                  # precision/recall per field vs the gold set
```

Use `run --interactive` to pause each paper with open issues (LangGraph `interrupt`) until someone reviews it. Without it, papers finish with status `needs_review` and their items are listed in the Excel "Review Queue" sheet.

Models are set in `config/scms.yaml`. The extractor defaults to `claude-sonnet-5-5` and the verifier to `claude-opus-5-5`, so a stronger model checks the first. Temperature is 0. The fields, their definitions and the ontologies allowed per element are in the same file, so other projects can reuse the pipeline without changing code. Model outputs can still vary slightly between calls; the replay is what makes a given run exactly reproducible.

## What is in the repo

| Path | What it is |
|---|---|
| `scms/` | The package: pipeline (`pipeline.py`), shared stages (`stages.py`), replay, ontology DB, mapping, normalization, knowledge graph, evaluation, provenance |
| `config/scms.yaml` | Models, thresholds, SCMS fields and allowed ontologies |
| `data/ontologies/` | ECTO, ENVO, UO, OBI and QUDT releases with `MANIFEST.json` |
| `data/curated_mappings.json` | Audited term→ontology mappings (210 IDs verified against the releases), aliases, and a catalog of 115 instruments and data sources with SOSA roles |
| `data/reviewed/reviewed_papers.json` | The 119 papers with agent-reviewed values: the bundled (silver) gold set |
| `data/test_run_2026-12-02/` | Stored model outputs of the full test run, for `scms replay` |
| `docs/` | Test report, expected scores, stage comparison, mapping audit, first-pass baseline, SCMS specification |
| `deliverables/` | The reviewed mapping workbook for the 119 papers (v2) |
| `source_workbooks/` | The project's original instrument and output workbooks |
| `dataset/` + `scripts/build_hf_dataset.py` | A Hugging Face–style dataset built from the checked data (no paper text) |
| `queries/` | Example SPARQL queries |

Generated files (ontology DB, results, knowledge graph, Excel exports) go to `work/`, which is not committed. To rebuild the knowledge graph of the reviewed set: `scms import-reviewed && scms kg-build work/reviewed_results`.

The reviewed set is a "silver" standard: AI-reviewed, with 7 of 7 corrections spot-checked against the papers. For a publishable accuracy number, hand-label about 20 papers in the same format and pass `--gold`.

## Knowledge graph

Papers, instruments (typed `sosa:Sensor`, `sosa:Sampler`, `sosa:Platform`, `sosa:Procedure` or `schema:Dataset`), species, units, micro-environments and places are nodes. Each extracted value is also an `scms:Assertion` with its evidence quote and `prov:wasDerivedFrom` the paper. Local terms link to ontology classes with `skos:exactMatch` / `closeMatch` / `broadMatch` / `narrowMatch` / `relatedMatch`. The `rdfs:subClassOf` chain of every mapped class is copied in, so queries can roll up the hierarchy. See `queries/`.

The knowledge graph already turned up one finding: in ENVO, PM2.5, PM10 and UFP sit under *aerosol → aerosolised solids*, **not** under *particulate environmental material*. So a "particulate matter" roll-up has to start from ENVO:00010505.

## Adding vocabulary

Terms the pipeline cannot map land in the review queue. To map one permanently, add it to `data/curated_mappings.json` (under its element, with ontology/id/label/match). Instruments go in `instrument_catalog`, with a regex, a SOSA role and a `granularity`:

- `specific`: one product or product family (for example "Met One E-BAM"). Different wordings of it count as the same instrument when scoring.
- `category`: a broad class (for example "Geospatial ancillary dataset"). It gives the term a SOSA role and ontology links, but scoring keeps the name as written, so two different datasets of the same class never count as a match.

Category entries go after specific ones. Then run `python -m pytest` and `scms replay`.

## Docker

```bash
docker build -t scms-pipeline .        # installs the lock file, builds the ontology DB, runs the tests and the replay
docker run --rm -e ANTHROPIC_API_KEY -v "$PWD/papers:/papers" -v "$PWD/work:/app/work" scms-pipeline run /papers
```

## Known limits

- The full ChEBI release (from EBI) and PATO were not reachable where this was built, so only the ChEBI/PATO terms bundled inside ECTO are indexed (about 7,500 ChEBI). `build-ontology-db` without `--offline` adds the full releases on a machine that can reach them; those downloads are not pinned.
- Ontology retrieval is lexical (exact/synonym/symbol, then BM25 with fuzzy re-ranking). An embedding index could be added for paraphrased terms.
- The model steps of the stored test run were done by AI agents using the pipeline's exact prompts, because no API key was available. A live run with your key is still to be done; compare it with `scms evaluate`.
- There are known upstream ontology issues worth reporting: ENVO labels PM10 "respirable" (it is thoracic), and the ChEBI copy in ECTO makes ozone a "cyclic pyrimidine nucleotide".
