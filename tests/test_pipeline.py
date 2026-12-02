"""End-to-end run of the LangGraph pipeline with a scripted model (no API key needed)."""
import json
from pathlib import Path

import scms.pipeline as P
from scms.llm import ReplayLLM
from scms.schemas import Extraction, Verification, MappingResult

PAPER = """Personal exposure to fine particles in Fort Collins, CO
Abstract
We measured personal PM2.5 exposure of 40 adults in Fort Collins, Colorado, USA, using wearable sensors over 48 h.
Introduction
Carbon monoxide is a known pollutant.
Methods
Participants wore a Plantower PMS5003 sensor that logged PM2.5 every 1 min at home and while commuting.
Relative humidity and temperature were recorded by the same device. Concentrations are reported in µg/m3.
Results
Mean PM2.5 was 12 µg/m3.
References
1. Someone et al.
"""


def v(value, evidence):
    return {"value": value, "evidence": evidence, "section": "methods"}


def scripted(role, schema, prompt):
    if schema is Extraction:
        second = "reviewer checked your previous answer" in prompt
        ex = {"study_type": "direct measurement",
              "measured_species": [v("PM2.5", "logged PM2.5 every 1 min"), v("Temperature", "Relative humidity and temperature were recorded")],
              "instruments_or_data_sources": [v("Plantower PMS series", "wore a Plantower PMS5003 sensor")],
              "units": [v("µg/m³", "Concentrations are reported in µg/m3")],
              "data_collection_resolution": [v("1 min", "logged PM2.5 every 1 min")],
              "averaging_period": [v("48 h", "using wearable sensors over 48 h")],
              "micro_environment": [v("Home / residence", "at home and while commuting"), v("Transportation / commute", "at home and while commuting")],
              "indoor_outdoor": [v("Indoor and outdoor", "at home and while commuting")],
              "country": [v("USA", "Fort Collins, Colorado, USA")], "state_region": [v("Colorado", "Fort Collins, Colorado, USA")],
              "city": [v("Fort Collins", "Fort Collins, Colorado, USA")]}
        if not second:  # first pass: one context error and one hallucinated value
            ex["measured_species"] += [v("Carbon monoxide (CO)", "Fort Collins, CO"), v("Ozone (O3)", "ozone was measured hourly by the station")]
        else:
            ex["measured_species"].append(v("Relative humidity", "Relative humidity and temperature were recorded"))
        return ex
    if schema is Verification:
        species = [s for s in prompt.split("PAPER TEXT")[0].split('"value": "')[1:]]
        has_co = any(s.startswith("Carbon monoxide") for s in species)
        if has_co:
            return {"checks": [{"field": "measured_species", "verdict": "partially_correct", "remove": ["Carbon monoxide (CO)"],
                                "add": [v("Relative humidity", "Relative humidity and temperature were recorded")],
                                "reason": "CO is the Colorado abbreviation; RH was measured"}]}
        return {"checks": [{"field": f, "verdict": "correct"} for f in ("measured_species", "units")]}
    if schema is MappingResult:
        return {"choices": []}
    raise AssertionError(schema)


def run(cfg, monkeypatch, tmp_path, mode="queue"):
    monkeypatch.setattr(P, "pdf_to_text", lambda p: PAPER)
    monkeypatch.setattr(P, "pdf_title", lambda p: "Personal exposure to fine particles")
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "paper one.pdf").write_bytes(b"%PDF-1.4 stub")
    llm = ReplayLLM(scripted)
    P.run_folder(str(pdf_dir), cfg, llm=llm, review_mode=mode, log=lambda *a: None)
    return llm


def test_loop_evidence_and_mapping(cfg, monkeypatch, tmp_path):
    llm = run(cfg, monkeypatch, tmp_path)
    assert llm.calls.count("extract") == 2 and llm.calls.count("verify") == 2   # verifier sent it back once
    rec = json.loads((Path(cfg["pipeline"]["results_dir"]) / "paper_one.json").read_text())
    species = [x["value"] for x in rec["extraction"]["measured_species"]]
    assert "Carbon monoxide (CO)" not in species                       # removed by the verifier
    assert "Ozone (O3)" not in species                                 # hallucinated quote dropped by evidence_check
    assert "Relative humidity" in species
    dropped = [e for e in rec["log"] if e["node"] == "evidence_check"][0]["dropped"]
    assert any(d["value"] == "Ozone (O3)" for d in dropped)
    pm = rec["mappings"]["measured_species"]["PM2.5"]["mappings"]
    assert any(m["id"] == "ENVO:01000415" for m in pm)
    ecto = [m for m in pm if m["id"].startswith("ECTO:")]
    assert ecto and all(m["match"] == "related" for m in ecto)        # exposure terms are not equivalents
    assert rec["mappings"]["instruments_or_data_sources"]["Plantower PMS series"]["sosa_role"] == "Sensor"
    assert rec["mappings"]["units"]["µg/m³"]["mappings"][0]["id"] == "unit:MicroGM-PER-M3"
    assert rec["status"] == "done"


def test_rerun_skips_saved_papers(cfg, monkeypatch, tmp_path):
    llm = run(cfg, monkeypatch, tmp_path)
    assert llm.calls == []   # already saved by the previous test
