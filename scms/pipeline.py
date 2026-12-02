"""The LangGraph state machine.

ingest → extract → evidence_check → verify ─┬─(changes and rounds left)→ extract (with the reviewer's feedback)
                                            └─(agreed or out of rounds)→ map_terms → review_gate → save

* Every value must carry a verbatim quote; evidence_check drops values whose quote is not in the paper.
* verify is an independent model call; its corrections are evidence-checked too.
* review_gate pauses the paper (LangGraph interrupt) when fields stayed in dispute or terms could not be mapped;
  `scms review` resumes it with a person's decision. In queue mode it records the items and carries on.
* A SQLite checkpointer makes runs resumable: rerunning skips papers already saved.
"""
from __future__ import annotations
import json, re, sqlite3, time
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command

from .config import load_config, resolve
from .mapping import load_curated, map_paper
from .ontology_db import OntologyDB
from .prompts import extract_prompt, verify_prompt
from .schemas import FIELDS, Extraction, Verification
from .text import evidence_score, model_text, pdf_title, pdf_to_text, sections


class PaperState(TypedDict, total=False):
    paper_id: str
    pdf_path: str
    title: str
    text: str                 # text sent to the models
    full_text: str            # whole paper (for evidence checks)
    methods_found: bool
    study_type: str
    extraction: dict          # field -> [Value dict]
    round: int
    feedback: str
    log: list                 # audit trail of what each node did
    disputed: list            # fields the verifier still changed in the last round
    mappings: dict
    review_items: list
    review_decision: Any
    status: str


def _vocab_hint(curated: dict) -> str:
    sp = ", ".join(list(curated["measured_species"])[:30])
    mi = ", ".join(curated["micro_environment"])
    return f"species like {sp}; micro-environments: {mi}; indoor_outdoor: Indoor | Outdoor | Indoor and outdoor"


def build_graph(cfg: dict | None = None, llm=None, db: OntologyDB | None = None, checkpointer=None, review_mode: str = "queue"):
    cfg = cfg or load_config()
    db = db or OntologyDB(cfg=cfg)
    curated = load_curated()
    thr = cfg["pipeline"]["evidence_min_similarity"]
    max_rounds = cfg["pipeline"]["max_reextract_rounds"]

    def log(state, node, **kw):
        return (state.get("log") or []) + [{"node": node, "t": round(time.time(), 1), **kw}]

    def ingest(state: PaperState):
        raw = pdf_to_text(state["pdf_path"])
        sec = sections(raw)
        title = state.get("title") or pdf_title(state["pdf_path"]) or Path(state["pdf_path"]).stem
        return {"title": title, "full_text": sec["full"], "methods_found": sec["methods_found"],
                "text": model_text(sec, cfg["pipeline"]["max_text_chars"]), "round": 0, "feedback": "",
                "log": log(state, "ingest", chars=len(raw), methods_found=sec["methods_found"])}

    def extract(state: PaperState):
        ex: Extraction = llm.invoke(extract_prompt(cfg, _vocab_hint(curated), state["title"], state["text"], state.get("feedback", "")),
                                    Extraction, "extract")
        d = ex.model_dump()
        return {"study_type": d.pop("study_type"), "extraction": d, "round": state.get("round", 0) + 1,
                "log": log(state, "extract", round=state.get("round", 0) + 1, n_values=sum(len(v) for v in d.values()))}

    def _check(values: list[dict], full: str) -> tuple[list, list]:
        keep, dropped = [], []
        for v in values:
            s = evidence_score(v.get("evidence", ""), full)
            (keep if s >= thr else dropped).append({**v, "evidence_score": round(s)})
        return keep, dropped

    def evidence_check(state: PaperState):
        new, dropped = {}, []
        for f in FIELDS:
            keep, drop = _check(state["extraction"].get(f, []), state["full_text"])
            new[f] = keep
            dropped += [{"field": f, **d} for d in drop]
        return {"extraction": new, "log": log(state, "evidence_check", dropped=dropped)}

    def verify(state: PaperState):
        ver: Verification = llm.invoke(verify_prompt(cfg, state["title"], state["text"], json.dumps(state["extraction"], ensure_ascii=False)),
                                       Verification, "verify")
        ex = {f: list(v) for f, v in state["extraction"].items()}
        changes, fb, disputed = 0, [], []
        for chk in ver.checks:
            if chk.field not in ex:
                continue
            rm = {r.lower() for r in chk.remove}
            before = len(ex[chk.field])
            ex[chk.field] = [v for v in ex[chk.field] if v["value"].lower() not in rm]
            adds, _ = _check([a.model_dump() for a in chk.add], state["full_text"])
            have = {v["value"].lower() for v in ex[chk.field]}
            adds = [a for a in adds if a["value"].lower() not in have]
            ex[chk.field] += adds
            n = (before - len(ex[chk.field]) + len(adds)) if chk.remove else len(adds)
            if chk.verdict != "correct" and (chk.remove or adds):
                changes += max(n, 1)
                disputed.append(chk.field)
                fb.append(f"- {chk.field}: remove {chk.remove or '[]'}; add {[a['value'] for a in adds] or '[]'}. {chk.reason}")
        if "indoor_outdoor" in ex and len(ex["indoor_outdoor"]) > 1:
            ex["indoor_outdoor"] = ex["indoor_outdoor"][-1:]
        return {"extraction": ex, "feedback": "\n".join(fb), "disputed": disputed,
                "log": log(state, "verify", round=state["round"], changes=changes, disputed=disputed, notes=ver.notes)}

    def route_after_verify(state: PaperState):
        if state.get("disputed") and state["round"] < max_rounds:
            return "extract"
        return "map_terms"

    def map_terms(state: PaperState):
        m = map_paper(state["extraction"], db, curated, cfg, llm)
        items = [{"kind": "disputed_field", "field": f, "values": [v["value"] for v in state["extraction"].get(f, [])]}
                 for f in state.get("disputed", [])]
        items += [{"kind": "unmapped_term", "element": el, "term": t, "note": r["note"]}
                  for el, d in m.items() for t, r in d.items() if r["status"] != "mapped"]
        return {"mappings": m, "review_items": items, "log": log(state, "map_terms", unmapped=sum(i["kind"] == "unmapped_term" for i in items))}

    def review_gate(state: PaperState):
        items = state.get("review_items") or []
        if not items:
            return {"status": "done"}
        if review_mode == "interrupt":
            decision = interrupt({"paper_id": state["paper_id"], "title": state["title"], "items": items})
            return {"review_decision": decision, "status": "reviewed", "log": log(state, "review_gate", decision=decision)}
        return {"status": "needs_review"}

    def save(state: PaperState):
        out_dir = resolve(cfg, cfg["pipeline"]["results_dir"] + "/x").parent
        rec = {k: state.get(k) for k in ("paper_id", "title", "pdf_path", "study_type", "extraction", "mappings",
                                         "review_items", "review_decision", "status", "methods_found", "log")}
        dec = state.get("review_decision")
        if isinstance(dec, dict) and dec.get("fields"):
            for f, vals in dec["fields"].items():
                rec["extraction"][f] = [{"value": v, "evidence": "set by reviewer", "section": "human"} for v in vals]
        (out_dir / f"{state['paper_id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        return {}

    g = StateGraph(PaperState)
    for name, fn in [("ingest", ingest), ("extract", extract), ("evidence_check", evidence_check), ("verify", verify),
                     ("map_terms", map_terms), ("review_gate", review_gate), ("save", save)]:
        g.add_node(name, fn)
    g.add_edge(START, "ingest")
    g.add_edge("ingest", "extract")
    g.add_edge("extract", "evidence_check")
    g.add_edge("evidence_check", "verify")
    g.add_conditional_edges("verify", route_after_verify, {"extract": "extract", "map_terms": "map_terms"})
    g.add_edge("map_terms", "review_gate")
    g.add_edge("review_gate", "save")
    g.add_edge("save", END)
    return g.compile(checkpointer=checkpointer)


def paper_id(pdf: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", pdf.stem).strip("_")[:80]


def checkpointer_for(cfg: dict):
    from langgraph.checkpoint.sqlite import SqliteSaver
    con = sqlite3.connect(resolve(cfg, cfg["pipeline"]["checkpoint_db"]), check_same_thread=False)
    return SqliteSaver(con)


def run_folder(pdf_dir: str, cfg: dict | None = None, llm=None, review_mode: str = "queue", limit: int | None = None, log=print):
    cfg = cfg or load_config()
    graph = build_graph(cfg, llm=llm, checkpointer=checkpointer_for(cfg), review_mode=review_mode)
    out_dir = resolve(cfg, cfg["pipeline"]["results_dir"] + "/x").parent
    pdfs = sorted(p for p in Path(pdf_dir).iterdir() if p.suffix.lower() == ".pdf")
    done = 0
    for pdf in pdfs[:limit]:
        pid = paper_id(pdf)
        if (out_dir / f"{pid}.json").exists():
            continue
        cfgt = {"configurable": {"thread_id": pid}}
        snap = graph.get_state(cfgt)
        inp = None if snap and snap.next else {"paper_id": pid, "pdf_path": str(pdf)}
        res = graph.invoke(inp, cfgt)
        if "__interrupt__" in res:
            log(f"{pid}: waiting for review ({len(res['__interrupt__'][0].value['items'])} items)")
        else:
            log(f"{pid}: {res.get('status')}")
        done += 1
    return done


def resume_review(paper: str, decision: dict, cfg: dict | None = None, llm=None):
    cfg = cfg or load_config()
    graph = build_graph(cfg, llm=llm, checkpointer=checkpointer_for(cfg), review_mode="interrupt")
    return graph.invoke(Command(resume=decision), {"configurable": {"thread_id": paper}})
