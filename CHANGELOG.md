# Changelog

## 0.2.0 (2026-12-03): reproducibility

### Added
- `scms replay`: re-runs every deterministic stage on the stored 119-paper test run (`data/test_run_2026-12-02/model_outputs.json`) and checks the scores against `docs/test_scores.csv`. `--pdf-dir` re-checks every evidence quote against the PDFs; `--update-expected` rewrites the expected scores after an intended change.
- The stored test run keeps no paper text: each quote is a sha256 fingerprint with its offset and length in the normalized text, plus the PDF's sha256.
- `scms/stages.py`: evidence check, verifier corrections and review queue as pure functions shared by the live pipeline and the replay.
- `data/ontologies/MANIFEST.json`: release, source and sha256 of every bundled ontology file; `build-ontology-db` stops if a file differs (`--allow-ontology-drift` to override).
- A `provenance` block in every result file (version, git commit, models, Python and package versions, hashes of config, prompts, schemas, mappings and ontology manifest).
- `pyproject.toml` with an `scms` command; `requirements.lock` with the exact tested versions.
- GitHub Actions workflow: installs the lock file, builds the ontology DB, runs the tests and the replay on Python 3.12 and 3.13.
- 10 tests (19 in total): replay reproduces the scores, the fixture holds no quote text, manifest check, provenance, stages, and instrument-catalog consistency.
- `scms/normalize.py`: standard names for countries, units (case-sensitive symbols), indoor/outdoor and instruments, used for mapping and scoring.
- Instrument catalog: 69 → 115 entries, covering every instrument name the test run could not map. Entries are `specific` (one product) or `category` (a broad class, not collapsed when scoring). New SOSA role `Dataset` (schema:Dataset) for ancillary datasets such as land cover and census data.
- `dataset/` and `scripts/build_hf_dataset.py`: a Hugging Face–style dataset built from the checked data.
- `docs/TEST_REPORT.md`, `docs/test_scores.csv`, `docs/stage_comparison_2026-12-02.csv`.

### Fixed
- "Not stated" and similar markers were saved as values.
- Unit symbols matched case-insensitively ("mbar" mapped to megabar).
- The verifier's additions without a quote failed schema validation on replay.

### Changed
- Review queue on the test run: 106 → 91 papers; unmapped terms 341 → 146 (instruments 195 → 0). Scores unchanged except instruments (P/R 0.75 → 0.76).
- Dockerfile installs from the lock file and runs the tests and replay at build time.

### Removed
- `outputs/` (Excel export, knowledge graph Turtle file and query results): all generated, and stale after the catalog change. Rebuild with `scms import-reviewed && scms kg-build work/reviewed_results`, then `scms export` / `scms kg-query`.
- `deliverables/Ontology Mapping_Included Papers.xlsx`: the v1 workbook, superseded by the v2 reviewed workbook.
- `SCMS 4.0-2 (1).pdf` moved to `docs/SCMS_4.0-2_specification.pdf`.

## 0.1.0 (2026-12-01)
- LangGraph pipeline (extract, evidence check, verify loop, map, review gate), ontology DB (SQLite FTS5 + Oxigraph), RDF knowledge graph, evaluation harness, curated mappings and the reviewed set for 119 papers.
