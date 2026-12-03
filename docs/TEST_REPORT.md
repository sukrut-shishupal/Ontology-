# Test report: full pipeline on the 119 included papers (2026-12-02)

> **Reproduce these numbers:** `scms replay` (about 3 s, no PDFs or API key needed) re-runs every deterministic stage on the stored model outputs in `data/test_run_2026-12-02/` and checks the scores against `docs/test_scores.csv`. Add `--pdf-dir path/to/Included` to re-check every evidence quote against the papers. The tables below are the replay of the current code (updated 2026-12-03); the original run's figures, before the fixes listed at the end, are noted where they differ.

## How it was run
- The **pipeline's own code** ran every deterministic step on all 119 PDFs: PDF reading, section splitting, evidence check, applying the verifier's corrections, name standardization, ontology mapping and ID validation, the review queue and the knowledge graph.
- The **model steps** (extract, verify) were done by AI agents standing in for Claude, because there was no API key in the test environment. They used the pipeline's exact prompts and output formats. The extraction agents never saw the earlier reviewed values.
- **Scoring** compares the pipeline's output with the earlier agent review (`data/reviewed/reviewed_papers.json`, a silver standard). A **blind referee** then judged a stratified sample of the values where the two disagree, without knowing which side each value came from.

## Results per stage

| Stage | Result |
|---|---|
| Ingest | 119/119 PDFs read in 16.5 s; Methods section found in 110; Results captured in 109; none truncated (median 23.8k characters sent to the model) |
| Extract → evidence check | 2,322 values; **every evidence quote matched the paper text exactly** (0 dropped) |
| Verify | 26 values removed, 93 added (all 93 passed the evidence check); 58 papers had a disputed field, so they would get a second extraction round (60 in the original run, before "not stated" markers were dropped) |
| Final output | 2,386 values across 10 SCMS fields (2,389 in the original run) |
| Mapping (curated mappings + exact ontology match, no mapping model) | 706 of 834 distinct paper terms mapped (85%); 146 terms sent to review, none of them instruments. The original run mapped 82% and sent 344 terms to review, 195 of them instruments missing from the catalog |
| Knowledge graph | 119 papers, 29,502 facts in the original run (27,321 from the replay, whose results carry quote fingerprints instead of quote text); all example SPARQL queries run |
| Tests | 19/19 pass (10 added after this run, including the replay check) |

## Agreement with the reviewed set
Scored with standardized names on both sides ("United States" = "USA", "µg m−3" = "µg/m³").

| Field | v1 keyword F1 | Pipeline precision | Pipeline recall | Pipeline F1 |
|---|---|---|---|---|
| Measured species | 0.74 | 0.87 | 0.88 | 0.88 |
| Instruments / data sources | 0.65 | 0.76 | 0.76 | 0.76 |
| Units | 0.67 | 0.89 | 0.91 | 0.90 |
| Data collection resolution | 0.41 | 0.72 | 0.76 | 0.74 |
| Averaging period | 0.33 | 0.68 | 0.79 | 0.73 |
| Micro-environment | 0.66 | 0.91 | 0.83 | 0.87 |
| Indoor / outdoor | 0.69 | 0.97 | 0.96 | 0.97 |
| Country | 0.89 | 1.00 | 0.98 | 0.99 |
| State / region | 0.41 | 0.87 | 0.88 | 0.87 |
| City | 0.61 | 0.79 | 0.94 | 0.86 |
| **All fields** | **0.63** | **0.83** | **0.85** | **0.84** |

This measures agreement between two independent AI passes, not accuracy against the truth. Exact values (three decimals, with counts) are in `docs/test_scores.csv`; `docs/stage_comparison_2026-12-02.csv` adds the extraction-only stage.

## Blind referee on the disagreements
Of 702 disagreeing values, 56 were sampled (3 per field and side):

| | Correct | Partly | Incorrect |
|---|---|---|---|
| Only the pipeline found it (27) | 17 | 6 | 4 |
| Only the earlier review found it, i.e. the pipeline missed it (29) | 23 | 6 | 0 |

So most disagreements are values one side found and the other missed, not outright errors. Counting "partly" as half and assuming the 1,974 values both passes agree on are correct, the estimates are:
- **Pipeline: precision about 0.96, recall about 0.89.**
- Earlier review: precision about 0.99, recall about 0.89.

These are rough estimates: the sample is small, and the referee is also an AI. One of its 4 "incorrect" calls was wrong on spot check ("Finger Lakes region" does appear in the paper).

## Problems the test found (and fixes)
1. **Name variants counted as errors.** Fixed: `scms/normalize.py` standardizes countries, units (case-sensitive symbols: mbar ≠ Mbar), indoor/outdoor and instrument names before mapping and scoring.
2. **"Not stated" saved as a value.** Fixed: empty markers are dropped (new test).
3. **The review queue was too noisy:** 108 of 119 papers had at least one item in the original run, mostly instruments missing from the catalog. Fixed (2026-12-03): the instrument catalog grew from 69 to 115 entries, covering all 189 distinct unmapped names. Now 91 papers need review, for 146 non-instrument terms and 58 disputed fields. Broad classes (for example "Geospatial ancillary dataset") are marked `category`, and scoring keeps their names as written, so the catalog growth does not inflate the instrument score (0.75 → 0.76, from specific products such as IMPROVE and CHAP written in different ways).
4. **Instruments and averaging period** are the weakest fields (F1 0.73–0.76). The disagreements are mostly granularity: one combined "satellite + CTM" source vs separate entries, and 1-min logging vs 48-h averaging.

## Not yet tested
- Live Claude API calls (needs `ANTHROPIC_API_KEY`). After the first real run, run `python -m scms evaluate` to compare with this report.
- The mapping-model step (choosing among ontology candidates); this run used curated and exact matches only.
- The second extraction round for the 60 disputed papers.
- A human-labeled gold set, which is needed for a publishable accuracy figure.
