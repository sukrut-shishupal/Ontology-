import json
from pathlib import Path

import scms.pipeline as P
from scms.evaluate import score_lists
from scms.llm import ReplayLLM
from tests.test_pipeline import PAPER, scripted, v
from scms.schemas import Extraction


def test_interrupt_and_resume(cfg, monkeypatch, tmp_path):
    """A term with no mapping pauses the paper; a reviewer's decision resumes it."""
    def fn(role, schema, prompt):
        out = scripted(role, schema, prompt)
        if schema is Extraction:
            out["measured_species"].append(v("Thermal inversion", "Relative humidity and temperature were recorded"))
        return out
    monkeypatch.setattr(P, "pdf_to_text", lambda p: PAPER)
    monkeypatch.setattr(P, "pdf_title", lambda p: "Paper two")
    cfg = {**cfg, "pipeline": {**cfg["pipeline"], "results_dir": str(tmp_path / "res"), "checkpoint_db": str(tmp_path / "c.sqlite")}}
    d = tmp_path / "pdfs"; d.mkdir(); (d / "paper two.pdf").write_bytes(b"%PDF")
    llm = ReplayLLM(fn)
    P.run_folder(str(d), cfg, llm=llm, review_mode="interrupt", log=lambda *a: None)
    assert not (tmp_path / "res" / "paper_two.json").exists()        # paused at review_gate
    P.resume_review("paper_two", {"fields": {"city": ["Fort Collins"]}, "reviewer": "test"}, cfg, llm=llm)
    rec = json.loads((tmp_path / "res" / "paper_two.json").read_text())
    assert rec["status"] == "reviewed" and rec["review_decision"]["reviewer"] == "test"
    assert any(i["term"] == "Thermal inversion" for i in rec["review_items"] if i["kind"] == "unmapped_term")


def test_scoring():
    assert score_lists(["PM2.5", "Ozone"], ["PM2.5", "Ozone (O3)", "NO2"]) == (2, 2, 3)
    assert score_lists(["Carbon monoxide (CO)"], ["Ozone (O3)"])[0] == 0


def test_not_stated_is_not_a_value(cfg, monkeypatch, tmp_path):
    def fn(role, schema, prompt):
        out = scripted(role, schema, prompt)
        if schema is Extraction:
            out["state_region"] = [v("Not stated", "Fort Collins, Colorado, USA")]
        return out
    monkeypatch.setattr(P, "pdf_to_text", lambda p: PAPER)
    monkeypatch.setattr(P, "pdf_title", lambda p: "Paper three")
    cfg = {**cfg, "pipeline": {**cfg["pipeline"], "results_dir": str(tmp_path / "r3"), "checkpoint_db": str(tmp_path / "c3.sqlite")}}
    d = tmp_path / "p3"; d.mkdir(); (d / "paper three.pdf").write_bytes(b"%PDF")
    P.run_folder(str(d), cfg, llm=ReplayLLM(fn), log=lambda *a: None)
    rec = json.loads((tmp_path / "r3" / "paper_three.json").read_text())
    assert rec["extraction"]["state_region"] == []


def test_canonical_names():
    from scms.normalize import canonical
    assert canonical("country", "United States") == "USA"
    assert canonical("units", "µg m−3") == canonical("units", "ug/m3") == "µg/m³"
    assert canonical("instruments_or_data_sources", "US EPA Air Quality System (AQS)").startswith("Regulatory monitoring")
    assert score_lists(["United States"], ["USA"], "country") == (1, 1, 1)
