from __future__ import annotations
import os
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | os.PathLike | None = None) -> dict:
    path = Path(path) if path else ROOT / "config" / "scms.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["_root"] = str(ROOT)
    return cfg


def resolve(cfg: dict, rel: str) -> Path:
    """Paths in the config are relative to the repository root.
    Set SCMS_WORK_DIR to keep generated files (databases, results) elsewhere, e.g. when the repository sits on a
    network or synced drive where SQLite cannot lock files."""
    p = Path(rel)
    work = os.environ.get("SCMS_WORK_DIR")
    if work and not p.is_absolute() and p.parts and p.parts[0] == "work":
        p = Path(work).joinpath(*p.parts[1:])
    p = p if p.is_absolute() else Path(cfg["_root"]) / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
