"""Reproducibility guards: the reported scores replay exactly, the bundled ontologies match their manifest,
the deterministic stages behave as documented, and the public fixture carries no paper text."""
import json
import re

from scms.mapping import classify_instrument, load_curated
from scms.provenance import MANIFEST, run_info, verify_manifest
from scms.replay import EXPECTED, FIXTURE, compare, replay
from scms.schemas import Verification
from scms.stages import apply_verification, check_extraction, is_null


def test_replay_reproduces_reported_scores(cfg, tmp_path):
    """`scms replay` on the stored 119-paper run must give exactly the scores in docs/test_scores.csv."""
    res = replay(tmp_path / "replay", cfg=cfg, log=lambda *a: None)
    assert res["stats"]["papers"] == 119
    assert compare(res["scores"]) == [], "scores drifted: run `python -m scms replay` and explain the change"
    rec = json.loads(next((tmp_path / "replay").glob("*.json")).read_text())
    assert rec["provenance"]["mode"] == "replay" and rec["provenance"]["sha256_12"]["curated_mappings"]


def test_fixture_has_no_paper_text():
    """The public fixture stores quote fingerprints (sha256 + offset), never the quotes themselves."""
    fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for p in fx["papers"].values():
        groups = [v for f, vals in p["extraction"].items() if isinstance(vals, list) for v in vals]
        groups += [a for c in p["verification"]["checks"] for a in c.get("add", [])]
        for v in groups:
            assert "evidence" not in v and len(v["evidence_sha256"]) == 64


def test_expected_scores_file_is_present():
    head = EXPECTED.read_text().splitlines()[0]
    assert head == "field,precision,recall,f1,predicted,gold"


def test_ontology_manifest_matches_bundled_files():
    man = json.loads(MANIFEST.read_text())
    assert {e["file"] for e in man["files"]} >= {"ecto.obo", "envo.obo", "uo.obo", "obi.obo"}
    assert verify_manifest(log=lambda *a: None)


def test_provenance_block(cfg):
    info = run_info(cfg, mode="live")
    assert info["mode"] == "live" and info["models"]["extract_model"]
    assert all(info["sha256_12"][k] for k in ("config", "prompts", "schemas", "curated_mappings", "ontology_manifest"))


# --- deterministic stages -------------------------------------------------------------------------------

def _score(v):
    return 100.0 if v.get("evidence") == "in paper" else 0.0


def _v(value, evidence="in paper"):
    return {"value": value, "evidence": evidence}


def test_null_markers():
    assert is_null("Not stated") and is_null("  N/A ") and is_null("")
    assert not is_null("PM2.5")


def test_evidence_check_drops_unquoted_values():
    ex, dropped = check_extraction({"city": [_v("Denver"), _v("Boulder", "made up"), _v("not reported")]}, _score, 85)
    assert [v["value"] for v in ex["city"]] == ["Denver"]
    assert [d["value"] for d in dropped] == ["Boulder"]          # null markers are skipped, not "dropped"
    assert ex["measured_species"] == []


def test_verifier_corrections_need_evidence_too():
    ex = {"city": [_v("Denver"), _v("Park")], "indoor_outdoor": [_v("Indoor"), _v("Outdoor")]}
    ver = Verification.model_validate({"checks": [
        {"field": "city", "verdict": "incorrect", "remove": ["park"],
         "add": [_v("Boulder"), _v("Aurora", "not in paper")], "reason": "author name"}]})
    out = apply_verification(ex, ver, _score, 85)
    assert [v["value"] for v in out["extraction"]["city"]] == ["Denver", "Boulder"]
    assert out["extraction"]["city"][1]["added_by"] == "verifier"
    assert out["disputed"] == ["city"] and "remove ['Park']" in out["feedback"]
    assert out["log"][0]["add_rejected_no_evidence"] == ["Aurora"]
    assert [v["value"] for v in out["extraction"]["indoor_outdoor"]] == ["Outdoor"]   # at most one value


# --- curated vocabulary ---------------------------------------------------------------------------------

def test_instrument_catalog_is_consistent():
    cur = load_curated()
    cat = cur["instrument_catalog"]
    names = [it["name"] for it in cat]
    assert len(names) == len(set(names))
    grans = [it.get("granularity", "specific") for it in cat]
    assert grans == sorted(grans, key=lambda g: g == "category"), "category entries must come after specific ones"
    for it in cat:
        re.compile(it["regex"])
        assert it["sosa_role"] in cur["sosa_role"], it["name"]


def test_instrument_classification():
    cur = load_curated()
    cases = {
        "Met One HHPC 6+ optical particle counter": "Met One optical particle counter / neighborhood monitor",
        "Interagency Monitoring of Protected Visual Environments (IMPROVE) network": "IMPROVE network",
        "Centralized monitor at Reno-Tahoe International Airport (temperature)": "Weather station / meteorological record (other)",
        "US Census Bureau 2015 TIGER/Line database": "Geospatial ancillary dataset (land cover, roads, census, elevation)",
    }
    for name, want in cases.items():
        assert classify_instrument(name, cur)["name"] == want, name
    other = classify_instrument("a model to improve estimates", cur)      # acronyms stay case-sensitive
    assert other is None or other["name"] != "IMPROVE network"
