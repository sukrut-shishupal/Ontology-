"""Provenance: what produced a result. Every result file gets a `provenance` block, so a number can be traced
to the code commit, config, prompts, curated mappings, ontology releases and models that made it."""
from __future__ import annotations
import hashlib, json, platform, subprocess, sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "data" / "ontologies" / "MANIFEST.json"
__version__ = "0.2.0"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _short(path: Path) -> str | None:
    return sha256_file(path)[:12] if path.exists() else None


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, timeout=5)
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, timeout=5)
        return (out.stdout.strip() + ("-dirty" if dirty.stdout.strip() else "")) if out.returncode == 0 else None
    except Exception:
        return None


def _pkg(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def run_info(cfg: dict, mode: str) -> dict:
    return {
        "scms_version": __version__,
        "git_commit": git_commit(),
        "mode": mode,                                   # live | replay | import-reviewed
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": {k: cfg["llm"][k] for k in ("extract_model", "verify_model", "map_model")},
        "temperature": cfg["llm"]["temperature"],
        "sha256_12": {
            "config": _short(ROOT / "config" / "scms.yaml"),
            "prompts": _short(ROOT / "scms" / "prompts.py"),
            "schemas": _short(ROOT / "scms" / "schemas.py"),
            "curated_mappings": _short(ROOT / "data" / "curated_mappings.json"),
            "ontology_manifest": _short(MANIFEST),
        },
        "python": platform.python_version(),
        "packages": {p: _pkg(p) for p in ("langgraph", "langchain-anthropic", "pyoxigraph", "rapidfuzz", "pypdf", "pydantic")},
    }


def verify_manifest(log=print, strict: bool = False) -> bool:
    """Check bundled ontology files against the pinned sha256 in MANIFEST.json."""
    if not MANIFEST.exists():
        log("no ontology MANIFEST.json found")
        return False
    man = json.loads(MANIFEST.read_text())
    ok = True
    for e in man["files"]:
        p = MANIFEST.parent / e["file"]
        if not p.exists():
            continue
        got = sha256_file(p)
        if got != e["sha256"]:
            ok = False
            log(f"  {e['file']}: sha256 differs from MANIFEST ({got[:12]} != {e['sha256'][:12]})")
    if not ok and strict:
        sys.exit("ontology files differ from data/ontologies/MANIFEST.json (use --allow-ontology-drift to build anyway)")
    return ok
