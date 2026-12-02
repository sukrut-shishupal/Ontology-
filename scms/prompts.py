from __future__ import annotations


def field_block(cfg: dict) -> str:
    return "\n".join(f"- {k}: {v['definition']}" for k, v in cfg["fields"].items())


def extract_prompt(cfg: dict, vocab_hint: str, title: str, text: str, feedback: str = "") -> str:
    fb = f"\n\nA reviewer checked your previous answer and found these problems. Fix them:\n{feedback}\n" if feedback else ""
    return f"""You extract Sensor Common Metadata Specification (SCMS) data elements from an environmental-health paper.

Rules:
- Use only the paper text below. Read Methods and the abstract; use Results and tables for units and resolution.
- Ignore the Introduction, Discussion, References, author affiliations and manufacturer addresses when you decide what the study did or where it took place.
- Every value needs an evidence quote copied VERBATIM from the text (5-40 words). A value without a verbatim quote is discarded.
- Prefer these standard names when they fit: {vocab_hint}
- Leave a field empty if the paper does not state it.

Field definitions:
{field_block(cfg)}
{fb}
TITLE: {title}

PAPER TEXT:
{text}"""


def verify_prompt(cfg: dict, title: str, text: str, extraction_json: str) -> str:
    return f"""You are an independent reviewer. Another model extracted SCMS data elements from the paper below. Check every field against the text. Do not trust the extraction.

Common errors to look for: words matched out of context (e.g., 'CO' in a state abbreviation, an author named Park); locations taken from affiliations; hospitals that only supplied health records listed as micro-environments; averaging windows put in data_collection_resolution; units from flow rates or lab conditions; covariates and named instruments that were missed.

For each field give a verdict, the values to remove, and the values to add, each with a VERBATIM quote.

Field definitions:
{field_block(cfg)}

TITLE: {title}

EXTRACTION:
{extraction_json}

PAPER TEXT:
{text}"""


def map_prompt(element: str, items: list[dict]) -> str:
    lines = []
    for it in items:
        lines.append(f"\nTERM: {it['term']}")
        for c in it["candidates"]:
            lines.append(f"  - {c['id']} | {c['label']} | {c['definition'][:220]}")
    return f"""Map each SCMS '{element}' term to ontology terms. Choose ONLY from the candidates listed under each term; never invent an ID.

Pick a SKOS match type from the definitions:
- exact: same concept; close: near-equivalent; broad: the ontology term is more general; narrow: more specific;
- related: linked but not equivalent. Use related for ECTO 'exposure to X' terms and for QUDT quantity kinds
  (e.g., Mole Fraction) when the source term is a substance, because they describe the exposure or the measured quantity, not the thing itself.
Pick at most 3 IDs per term, and none if nothing fits.
{''.join(lines)}"""
