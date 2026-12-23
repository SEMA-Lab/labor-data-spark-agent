"""All repetitions of the battery, per question and per arm.
  python bench/report.py [out/battery] [bench/test/questions.jsonl]
Writes <battery dir>/report.json and prints one line per question: in how many repetitions the
final query returned the reference result. Totals are given twice: over all questions, and over
the questions on which the two reference models reached the same most frequent result.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score as S  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
battery = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out" / "battery"
refs = [json.loads(l) for l in Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "bench" / "test" / "questions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
report = {}
# The noskill-open arms hold no tool call with one SELECT: they are scored by bench/score_open.py.
for arm in sorted(p.name for p in battery.iterdir() if p.is_dir() and not p.name.startswith("noskill-open")):
    rows = []
    for rep in sorted((battery / arm).glob("rep-*")):
        for ref in refs:
            file = rep / "events" / (ref["id"] + ".json")
            if file.exists():
                row = S.score(ref, S.from_harness(file))
                row.update(rep=rep.name, persona=ref["persona"])
                rows.append(row)
    per = {}
    for row in rows:
        q = per.setdefault(row["id"], {"runs": 0, "final_match": 0, "any_match": 0, "in_format": 0, "timeout": 0, "no_query": 0, "seconds": []})
        q["runs"] += 1
        q["final_match"] += row["final_match"]
        q["any_match"] += row["any_match"]
        q["in_format"] += row["in_format"]
        q["timeout"] += row["outcome"] == "timeout"
        q["no_query"] += row["queries"] == 0
        q["seconds"].append(row["seconds"])
    for q in per.values():
        q["median_seconds"] = sorted(q.pop("seconds"))[q["runs"] // 2]
    total = {k: sum(q[k] for q in per.values()) for k in ("runs", "final_match", "any_match", "in_format", "timeout", "no_query")}
    by = {}
    for key, field in (("persona", "persona"), ("question_author", "question_author")):
        for row in rows:
            g = by.setdefault(key, {}).setdefault(row[field], {"runs": 0, "final_match": 0})
            g["runs"] += 1
            g["final_match"] += row["final_match"]
    agreed = {r["id"] for r in refs if r.get("modal_agreement") != "different"}
    total_agreed = {k: sum(q[k] for i, q in per.items() if i in agreed) for k in ("runs", "final_match", "any_match", "in_format")}
    first4 = [r for r in rows if r["rep"] <= "rep-04"]
    total_first4 = {"runs": len(first4), **{k: sum(r[k] for r in first4) for k in ("final_match", "any_match", "in_format")}}
    report[arm] = {"total": total, "total_where_reference_models_agree": total_agreed, "total_first_4_repetitions": total_first4, "by": by, "per_question": per, "rows": rows}
    print("==", arm, total)
    print("   where the two reference models agree:", total_agreed)
    print("   first 4 repetitions:", total_first4)
    for qid, q in per.items():
        print(f'  {qid}  final {q["final_match"]:2d}/{q["runs"]}  any {q["any_match"]:2d}  format {q["in_format"]:2d}  timeouts {q["timeout"]}  no query {q["no_query"]}  median {q["median_seconds"]} s')
    print("  by:", json.dumps(by))
(battery / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
