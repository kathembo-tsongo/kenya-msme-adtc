#!/usr/bin/env python3
"""
score_manual.py -- results from the manually scored workbook (make_scoring_sheet.py), Chapter 3.7 and 3.9.

For every system in the key (model + pipeline + answer language), over all its answers:
  Accuracy rate     correct / N            (Equation 3.2)   with a 95% Wilson interval
  Fabrication rate  fabricated / N         (Equation 3.3)   with a 95% Wilson interval
  also partial, incorrect and referral shares
broken down by language, domain and route; the English-minus-Kiswahili accuracy difference with a
95% interval (Newcombe's method); causes of incorrect and fabricated answers; mean Kiswahili fluency
and adequacy; and, when the second rater's workbook is given, Cohen's kappa on the shared answers.

    python3 eval/score_manual.py eval/scoring/round1.xlsx
    python3 eval/score_manual.py eval/scoring/round1.xlsx --rater2 eval/scoring/round1_rater2.xlsx \\
        --out eval/scoring/round1_results.md
The key is read from <workbook>_key.csv next to the workbook unless --key is given.
"""
import argparse
import csv
import math
import os
import statistics
from collections import Counter, defaultdict

from openpyxl import load_workbook

CLASSES = ["correct", "partial", "incorrect", "fabricated", "referral"]
CAUSES = ["retrieval error", "noisy context", "generation error"]
DOMAIN_ORDER = ["registration", "compliance", "taxation", "social_security", "health_social", "financing"]


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 3
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def newcombe(k1, n1, k2, n2):
    """95% interval for p1 - p2 (Newcombe 1998, method 10)."""
    p1, l1, u1 = wilson(k1, n1)
    p2, l2, u2 = wilson(k2, n2)
    d = p1 - p2
    return d, d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2), d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)


def kappa(pairs):
    """Cohen's kappa for a list of (rater1, rater2) labels."""
    n = len(pairs)
    if n == 0:
        return float("nan")
    po = sum(a == b for a, b in pairs) / n
    c1, c2 = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(c1[c] * c2[c] for c in set(c1) | set(c2)) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def read_marks(path):
    ws = load_workbook(path, data_only=True)["Scoring"]
    head = [c.value for c in ws[1]]
    col = {h: i for i, h in enumerate(head)}
    marks = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        code = row[col["Code"]]
        if not code:
            continue
        cls = (row[col["Class"]] or "").strip().lower()
        num = lambda v: float(v) if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()) else None
        marks[code] = dict(cls=cls if cls in CLASSES else "", cause=(row[col["Cause"]] or "").strip().lower(),
                           fluency=num(row[col["Fluency (1-5)"]]), adequacy=num(row[col["Adequacy (1-5)"]]),
                           bad_class=bool(cls) and cls not in CLASSES)
    return marks


def system_label(e):
    model = e["model_file"] or "phone model"
    parts = [model]
    if e["pipeline"] != "full":
        parts.append(f"{e['pipeline']} baseline")
    else:
        parts.append("full system")
    if e["answer_mode"] == "operator":
        parts.append("answers in operator language")
    if e["paired_sw"] in ("True", "true", True):
        parts.append("paired Kiswahili")
    return " · ".join(parts)


def fmt(p, lo, hi):
    return "–" if math.isnan(p) else f"{p:.1%} [{lo:.1%}, {hi:.1%}]"


def table(title, head, rows):
    out = [f"\n### {title}\n", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def rates_rows(groups, order=None):
    rows = []
    keys = sorted(groups, key=lambda g: (order.index(g) if order and g in order else 99, str(g)))
    for g in keys:
        rs = groups[g]
        n = len(rs)
        c = Counter(r["cls"] for r in rs)
        rows.append([g, n, fmt(*wilson(c["correct"], n)), fmt(*wilson(c["fabricated"], n)),
                     f"{c['partial'] / n:.0%}", f"{c['incorrect'] / n:.0%}", f"{c['referral'] / n:.0%}"])
    return rows


RATE_HEAD = ["", "N", "Accuracy [95% CI]", "Fabrication [95% CI]", "Partial", "Incorrect", "Referral"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workbook")
    ap.add_argument("--key")
    ap.add_argument("--rater2")
    ap.add_argument("--tests", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_set.csv"))
    ap.add_argument("--split", choices=["all", "dev", "test"], default="all",
                    help="test = the held-out half (the router was tuned on dev); rows alternate dev, test")
    ap.add_argument("--out", help="also write the tables to this Markdown file")
    a = ap.parse_args()

    key_path = a.key or os.path.splitext(a.workbook)[0] + "_key.csv"
    key = list(csv.DictReader(open(key_path, encoding="utf-8")))
    tests = list(csv.DictReader(open(a.tests, encoding="utf-8")))
    domain = {t["id"]: t["domain"] for t in tests}
    split = {t["id"]: ("dev" if i % 2 == 0 else "test") for i, t in enumerate(tests)}
    if a.split != "all":
        key = [e for e in key if split.get(e["id"]) == a.split]
    marks = read_marks(a.workbook)

    bad = sorted(c for c, m in marks.items() if m["bad_class"])
    unscored = sorted({e["code"] for e in key if not marks.get(e["code"], {}).get("cls")})
    out = [f"# Manual scoring results\n\nWorkbook: `{os.path.basename(a.workbook)}` · "
           f"{len(marks)} distinct answers · {len(key)} answers across systems · split: {a.split}"]
    if unscored:
        out.append(f"\n**{len(unscored)} answers are not scored yet** (left out below): "
                   + ", ".join(unscored[:15]) + (" …" if len(unscored) > 15 else ""))
    if bad:
        out.append(f"\n**Unrecognised Class values** in: {', '.join(bad)} (use: {', '.join(CLASSES)})")

    systems = defaultdict(list)
    for e in key:
        m = marks.get(e["code"])
        if not m or not m["cls"]:
            continue
        systems[system_label(e)].append(dict(e, **m, domain=domain.get(e["id"], "")))

    # overall, one row per system
    out.append(table("Accuracy and fabrication by system", ["System"] + RATE_HEAD[1:],
                     rates_rows({s: rs for s, rs in systems.items()})))

    for s, rs in systems.items():
        out.append(f"\n## {s}")
        out.append(table("By language", ["Language"] + RATE_HEAD[1:],
                         rates_rows(_group(rs, "lang"), ["en", "sw"])))
        en = [r for r in rs if r["lang"] == "en"]
        sw = [r for r in rs if r["lang"] == "sw"]
        if en and sw:
            d, lo, hi = newcombe(sum(r["cls"] == "correct" for r in en), len(en),
                                 sum(r["cls"] == "correct" for r in sw), len(sw))
            out.append(f"\nEnglish minus Kiswahili accuracy: {d:+.1%} [95% CI {lo:+.1%}, {hi:+.1%}]")
        out.append(table("By domain", ["Domain"] + RATE_HEAD[1:], rates_rows(_group(rs, "domain"), DOMAIN_ORDER)))
        out.append(table("By route", ["Route"] + RATE_HEAD[1:], rates_rows(_group(rs, "route"))))

        wrong = [r for r in rs if r["cls"] in ("incorrect", "fabricated")]
        if wrong:
            cc = Counter(r["cause"] or "(no cause given)" for r in wrong)
            out.append(table(f"Causes of the {len(wrong)} incorrect or fabricated answers", ["Cause", "n", "share"],
                             [[c, n, f"{n / len(wrong):.0%}"] for c, n in cc.most_common()]))
        flu = [r["fluency"] for r in sw if r["fluency"] is not None]
        ade = [r["adequacy"] for r in sw if r["adequacy"] is not None]
        if flu or ade:
            mod = [r for r in sw if r["model_written"] == "yes"]
            mf = [r["fluency"] for r in mod if r["fluency"] is not None]
            ma = [r["adequacy"] for r in mod if r["adequacy"] is not None]
            out.append(table("Kiswahili response quality (1-5)", ["Answers", "n", "Fluency mean (SD)", "Adequacy mean (SD)"],
                             [["all Kiswahili answers", len(sw), _ms(flu), _ms(ade)],
                              ["model-written only", len(mod), _ms(mf), _ms(ma)]]))

    if a.rater2:
        m2 = read_marks(a.rater2)
        pairs = [(marks[c]["cls"], m2[c]["cls"]) for c in m2 if m2[c]["cls"] and marks.get(c, {}).get("cls")]
        k = kappa(pairs)
        agree = sum(x == y for x, y in pairs)
        out.append(f"\n## Inter-rater agreement\n\nCohen's kappa on {len(pairs)} answers scored by both raters: "
                   f"**{k:.2f}** (raw agreement {agree}/{len(pairs)})")
        dis = [(c, marks[c]["cls"], m2[c]["cls"]) for c in sorted(m2)
               if m2[c]["cls"] and marks.get(c, {}).get("cls") and marks[c]["cls"] != m2[c]["cls"]]
        if dis:
            out.append(table("Disagreements to resolve by discussion", ["Code", "Rater 1", "Rater 2"], dis))

    text = "\n".join(out) + "\n"
    print(text)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text)
        print(f"Wrote {a.out}")


def _group(rs, field):
    g = defaultdict(list)
    for r in rs:
        g[r[field] or "(none)"].append(r)
    return g


def _ms(xs):
    if not xs:
        return "–"
    return f"{statistics.mean(xs):.2f} ({statistics.stdev(xs):.2f})" if len(xs) > 1 else f"{xs[0]:.2f}"


if __name__ == "__main__":
    main()
