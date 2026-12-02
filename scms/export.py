"""Excel export of pipeline results (one workbook: Papers, Paper Terms, Review Queue)."""
from __future__ import annotations
import json
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .schemas import FIELDS

F = "Arial"
HEAD = (Font(name=F, bold=True, color="FFFFFF", size=10), PatternFill("solid", start_color="1F4E78"))
BODY = Font(name=F, size=10)
FLAG = PatternFill("solid", start_color="FFF2CC")
B = Border(*(Side(style="thin", color="D9D9D9"),) * 4)


def _sheet(wb, title, headers, widths):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for i, w in enumerate(widths, 1):
        c = ws.cell(row=1, column=i)
        c.font, c.fill = HEAD
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    return ws


def _finish(ws, flag_col=None, flag_val=None):
    for row in ws.iter_rows(min_row=2):
        flag = flag_col and row[flag_col - 1].value == flag_val
        for c in row:
            c.font, c.border = BODY, B
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if flag:
                c.fill = FLAG
    ws.auto_filter.ref = ws.dimensions


def export(results_dir: str | Path, out_path: str | Path) -> Path:
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(results_dir).glob("*.json"))]
    wb = Workbook()
    wb.remove(wb.active)
    ws = _sheet(wb, "Papers", ["Paper ID", "Title", "Study type", "Status"] + FIELDS, [24, 48, 16, 14] + [28] * len(FIELDS))
    for r in recs:
        ex = r.get("extraction") or {}
        ws.append([r["paper_id"], r.get("title"), r.get("study_type"), r.get("status")] +
                  ["; ".join(v["value"] for v in ex.get(f, [])) for f in FIELDS])
    _finish(ws, 4, "needs_review")
    ws = _sheet(wb, "Paper Terms", ["Paper ID", "Field", "Value", "Evidence", "Normalized", "Status", "Ontology IDs (match)", "Note"],
                [24, 22, 30, 60, 26, 14, 60, 40])
    for r in recs:
        for f, vals in (r.get("extraction") or {}).items():
            for v in vals:
                m = (r.get("mappings") or {}).get(f, {}).get(v["value"], {})
                ids = "\n".join(f"{e['id']} ({e['label']}) [{e['match']}]" for e in m.get("mappings", []))
                status = m.get("status", "—") if f in (r.get("mappings") or {}) else "location"
                ws.append([r["paper_id"], f, v["value"], v.get("evidence", ""), m.get("normalized") or "", status, ids, m.get("note", "")])
    _finish(ws, 6, "needs curation")
    ws = _sheet(wb, "Review Queue", ["Paper ID", "Kind", "Field / element", "Term or values", "Note"], [24, 16, 22, 50, 60])
    for r in recs:
        for it in r.get("review_items") or []:
            ws.append([r["paper_id"], it["kind"], it.get("field") or it.get("element"),
                       it.get("term") or "; ".join(it.get("values", [])), it.get("note", "")])
    _finish(ws)
    wb.save(out_path)
    return Path(out_path)
