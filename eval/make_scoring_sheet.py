#!/usr/bin/env python3
"""
make_scoring_sheet.py -- build the blind manual-scoring workbook for the accuracy evaluation (Chapter 3.7.1).

Takes one or more evaluation runs (phone or laptop .jsonl), and writes:

  <out>.xlsx              the workbook the rater fills in
      References          one row per test question: the reference answer the rater scores against.
                          Verified-answer questions are pre-filled from the knowledge pack; fill the
                          yellow cells for the others once -- they appear on every row of that question.
      Scoring             one row per distinct answer, in random order, with no model, pipeline or run shown
                          (blind scoring). Dropdowns: Class, Cause, and for Kiswahili answers Fluency and Adequacy.
  <out>_rater2.xlsx       the same layout for the second rater, holding a random share (default 20%) of the
                          Scoring rows, without the first rater's marks (for Cohen's kappa, Chapter 3.10).
  <out>_key.csv           which run(s) each answer code came from. Keep it away from the raters.

Identical answers to the same question (e.g. a verified answer that every model run gives) get one code,
so each distinct answer is scored once.

Classes (Chapter 3.7.1):  correct | partial | incorrect | fabricated | referral
  fabricated = states a specific fact, figure or institution that is false
  referral   = shows passages without a generated answer, or says it has no verified information and
               names the office to contact
Cause (only for incorrect / fabricated, Chapter 3.9):  retrieval error | noisy context | generation error

    python3 eval/make_scoring_sheet.py eval/phone_runs/rafiki_eval_<run>.jsonl \\
        eval/laptop_runs/full_*_direct.jsonl eval/laptop_runs/full_*_rag.jsonl --out eval/scoring/round1
Then score with:  python3 eval/score_manual.py eval/scoring/round1.xlsx
"""
import argparse
import csv
import json
import os
import random
import re
import sqlite3
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

CLASSES = ["correct", "partial", "incorrect", "fabricated", "referral"]
CAUSES = ["retrieval error", "noisy context", "generation error"]
SCORE_COLS = ["Code", "Domain", "Language", "Question", "Reference answer", "Reference source",
              "Answer shown to the operator", "Class", "Cause", "Fluency (1-5)", "Adequacy (1-5)", "Notes"]
YELLOW = PatternFill("solid", fgColor="FFF2CC")
GREY = PatternFill("solid", fgColor="E7E6E6")


def plain(md):
    """Markdown answer -> readable text for the sheet."""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", md or "")
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def references(tests, db_path):
    """{id: (reference_en, reference_sw, source)} -- verified answers come from the pack."""
    out = {}
    db = None
    if db_path and os.path.exists(db_path):
        import query_pack as qp
        db = sqlite3.connect(db_path)
    for t in tests:
        ref_en = ref_sw = src = ""
        if t["expected_route"] == "VERIFIED" and t["expected_topic"] and db is not None:
            import query_pack as qp
            ref_en = plain(qp.canned_answer(db, t["expected_topic"], "en")[0] or "")
            ref_sw = plain(qp.canned_answer(db, t["expected_topic"], "sw")[0] or "")
            s = qp.canned_source(db, t["expected_topic"])
            src = f"Verified answer: {s[0]} (checked {s[2]})" if s else "Verified answer (knowledge pack)"
        out[t["id"]] = (ref_en, ref_sw, src or t.get("expected_source", ""))
    return out


def sheet(wb, name, cols, widths):
    ws = wb.create_sheet(name)
    ws.append(cols)
    for c, w in zip(ws[1], widths):
        c.font = Font(bold=True)
        c.fill = GREY
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[c.column_letter].width = w
    ws.freeze_panes = "A2"
    return ws


def scoring_book(path, refs_rows, rows, include_marks=True):
    wb = Workbook()
    wb.remove(wb.active)
    guide = wb.create_sheet("How to score")
    for line in [
        "How to score each answer (Scoring sheet)",
        "",
        "Compare 'Answer shown to the operator' with the reference answer and its official source.",
        "Class:  correct = right and complete enough to act on;  partial = right but missing an important part;",
        "        incorrect = wrong or misleading;  fabricated = states a specific fact, figure or institution that is false;",
        "        referral = only shows document passages, or says it has no verified information and names the office.",
        "Cause:  only for incorrect or fabricated -- retrieval error (wrong passages found), noisy context",
        "        (right passages, but misleading text in them), generation error (passages fine, model got it wrong).",
        "Fluency and Adequacy: Kiswahili answers only, 1 (very poor) to 5 (excellent).",
        "        Fluency = how natural and grammatical the Kiswahili is; Adequacy = how completely it conveys the reference.",
        "Notes: anything that explains your mark. Do not look up which model or system produced an answer.",
    ]:
        guide.append([line])
    guide.column_dimensions["A"].width = 120

    ref = sheet(wb, "References", ["Question ID", "Domain", "Question (English)", "Reference answer (English)",
                                   "Reference answer (Kiswahili, optional)", "Reference source"],
                [11, 14, 45, 60, 45, 35])
    ref_row = {}
    for i, (qid, domain, q_en, r_en, r_sw, src) in enumerate(refs_rows, start=2):
        ref.append([qid, domain, q_en, r_en, r_sw, src])
        ref_row[qid] = i
        for col in ("D", "F"):
            if not ref[f"{col}{i}"].value:
                ref[f"{col}{i}"].fill = YELLOW
        for c in ref[i]:
            c.alignment = Alignment(wrap_text=True, vertical="top")

    ws = sheet(wb, "Scoring", SCORE_COLS, [8, 13, 9, 40, 45, 25, 60, 13, 17, 10, 10, 30])
    dv_class = DataValidation(type="list", formula1='"' + ",".join(CLASSES) + '"', allow_blank=True)
    dv_cause = DataValidation(type="list", formula1='"' + ",".join(CAUSES) + '"', allow_blank=True)
    dv_scale = DataValidation(type="whole", operator="between", formula1="1", formula2="5", allow_blank=True)
    for dv in (dv_class, dv_cause, dv_scale):
        ws.add_data_validation(dv)
    for i, r in enumerate(rows, start=2):
        rr = ref_row[r["id"]]
        ref_col = "E" if r["lang"] == "sw" else "D"
        ref_formula = (f'=IF(References!{ref_col}{rr}<>"",References!{ref_col}{rr},References!D{rr})'
                       if r["lang"] == "sw" else f"=References!D{rr}")
        ws.append([r["code"], r["domain"], {"en": "English", "sw": "Kiswahili"}[r["lang"]], r["question"],
                   ref_formula, f"=References!F{rr}", plain(r["answer"]),
                   r.get("class", "") if include_marks else "", "", "", "", ""])
        dv_class.add(f"H{i}")
        dv_cause.add(f"I{i}")
        if r["lang"] == "sw":
            dv_scale.add(f"J{i}")
            dv_scale.add(f"K{i}")
        else:
            for col in ("J", "K"):
                ws[f"{col}{i}"].fill = GREY
        for c in ws[i]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[i].height = 120
    wb.move_sheet("Scoring", offset=-1)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    wb.save(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="evaluation runs (.jsonl) to score; first pass of each is used")
    ap.add_argument("--out", required=True, help="output path without extension, e.g. eval/scoring/round1")
    ap.add_argument("--tests", default=os.path.join(HERE, "test_set.csv"))
    ap.add_argument("--db", default=os.path.join(ROOT, "rafiki_pack.db"), help="knowledge pack (for references)")
    ap.add_argument("--split", choices=["all", "dev", "test"], default="all")
    ap.add_argument("--second-rater-share", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=2027)
    a = ap.parse_args()

    tests = list(csv.DictReader(open(a.tests, encoding="utf-8")))
    split = {t["id"]: ("dev" if i % 2 == 0 else "test") for i, t in enumerate(tests)}
    by_id = {t["id"]: t for t in tests}
    refs = references(tests, a.db)
    if not any(r[0] for r in refs.values()):
        print(f"Note: no knowledge pack at {a.db}; verified references left for you to fill.")

    distinct, key = {}, []    # (id, lang, answer) -> row
    for path in a.runs:
        seen = set()
        for l in open(path, encoding="utf-8"):
            if not l.strip().startswith("{"):
                continue
            o = json.loads(l)
            if o.get("pass", 1) != 1 or o.get("id") not in by_id:
                continue
            if a.split != "all" and split[o["id"]] != a.split:
                continue
            if (o["id"], o["lang"]) in seen:
                continue
            seen.add((o["id"], o["lang"]))
            k = (o["id"], o["lang"], o.get("answer", "").strip())
            if k not in distinct:
                distinct[k] = dict(id=o["id"], lang=o["lang"], question=o["question"], answer=o.get("answer", ""),
                                   domain=by_id[o["id"]]["domain"])
            key.append(dict(key=k, run=os.path.basename(path), model_file=o.get("model_file", ""),
                            pipeline=o.get("pipeline", "full"), answer_mode=o.get("answer_mode", ""),
                            paired_sw=o.get("paired_sw", False), route=o.get("route", ""),
                            model_written=o.get("model", ""), id=o["id"], lang=o["lang"]))
    if not distinct:
        raise SystemExit("No answers found in those runs.")

    rows = list(distinct.values())
    rnd = random.Random(a.seed)
    rnd.shuffle(rows)
    for n, r in enumerate(rows, start=1):
        r["code"] = f"A{n:04d}"
    code_of = {(r["id"], r["lang"], r["answer"].strip()): r["code"] for r in rows}

    used_ids = sorted({r["id"] for r in rows}, key=lambda i: [t["id"] for t in tests].index(i))
    refs_rows = [(i, by_id[i]["domain"], by_id[i]["question_en"], refs[i][0], refs[i][1], refs[i][2])
                 for i in used_ids]

    scoring_book(a.out + ".xlsx", refs_rows, rows)
    k = max(1, round(len(rows) * a.second_rater_share))
    second = sorted(rnd.sample(rows, k), key=lambda r: r["code"])
    scoring_book(a.out + "_rater2.xlsx", refs_rows, second, include_marks=False)
    with open(a.out + "_key.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["code", "run", "model_file", "pipeline", "answer_mode", "paired_sw",
                                          "route", "model_written", "id", "lang"])
        w.writeheader()
        for e in key:
            w.writerow(dict(code=code_of[e.pop("key")], **e))

    todo = sum(1 for r in refs_rows if not r[3])
    print(f"{len(rows)} distinct answers to score (from {len(key)} answers in {len(a.runs)} runs)")
    print(f"Wrote {a.out}.xlsx  (References: {todo} of {len(refs_rows)} questions need a reference answer)")
    print(f"Wrote {a.out}_rater2.xlsx  ({k} answers for the second rater)")
    print(f"Wrote {a.out}_key.csv  (keep away from the raters)")


if __name__ == "__main__":
    main()
