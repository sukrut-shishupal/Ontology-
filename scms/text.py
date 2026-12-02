"""PDF text extraction, sectioning and evidence checking."""
from __future__ import annotations
import re, shutil, subprocess, unicodedata
from pathlib import Path
from rapidfuzz import fuzz

HEAD = r"\n\s*(?:\d+(?:\.\d+)*\.?\s*)?"


def pdf_to_text(path: str | Path) -> str:
    """pdftotext (poppler) when installed: better reading order. Otherwise pypdf."""
    path = Path(path)
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-q", "-enc", "UTF-8", str(path), "-"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.replace("\x0c", "\n")
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)


def pdf_title(path: str | Path) -> str:
    try:
        from pypdf import PdfReader
        t = (PdfReader(str(path)).metadata or {}).get("/Title") or ""
        return t.strip()
    except Exception:
        return ""


def sections(text: str) -> dict:
    """Split into abstract / methods / results; drop references and front-matter affiliations."""
    t = text
    refs = list(re.finditer(HEAD + r"(References|REFERENCES|Bibliography|Literature [Cc]ited)\s*\n", t))
    if refs and refs[-1].start() > len(t) * 0.4:
        t = t[:refs[-1].start()]
    ab = re.search(r"(?is)abstract(.{200,4000}?)" + HEAD + r"(Introduction|INTRODUCTION|Background|BACKGROUND|Keywords|KEYWORDS)", t)
    abstract = ab.group(1).strip() if ab else t[:3000]
    ms = re.search(HEAD + r"(Materials? and [Mm]ethods|MATERIALS? AND METHODS|Methods|METHODS|Methodology|Study design|Data and methods|Experimental)\s*\n", t)
    rs = re.search(HEAD + r"(Results|RESULTS|Results and [Dd]iscussion|RESULTS AND DISCUSSION)\s*\n", t[ms.end():]) if ms else None
    if ms and rs:
        methods = t[ms.start(): ms.end() + rs.start()]
        rest = t[ms.end() + rs.start():]
        disc = re.search(HEAD + r"(Discussion|DISCUSSION|Conclusions?|CONCLUSIONS?)\s*\n", rest)
        results = rest[: disc.start()] if disc else rest[:15000]
    else:
        methods, results = (t[ms.start(): ms.start() + 40000] if ms else t[:40000]), ""
    return {"abstract": abstract, "methods": methods, "results": results, "full": t, "methods_found": bool(ms)}


def model_text(sec: dict, max_chars: int) -> str:
    parts = [("ABSTRACT", sec["abstract"]), ("METHODS", sec["methods"]), ("RESULTS (for units and tables)", sec["results"])]
    out, budget = [], max_chars
    for name, body in parts:
        body = body[: max(0, budget)]
        if body:
            out.append(f"## {name}\n{body}")
            budget -= len(body)
    return "\n\n".join(out)


def _n(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"-\s*\n\s*", "", s)  # de-hyphenate line breaks
    return re.sub(r"\s+", " ", s).lower().strip()


def evidence_score(quote: str, text: str) -> float:
    """0-100: how well the quote matches somewhere in the text (verbatim = 100)."""
    q, t = _n(quote), _n(text)
    if not q:
        return 0.0
    if q in t:
        return 100.0
    return float(fuzz.partial_ratio(q, t)) if len(q) < 400 else 0.0
