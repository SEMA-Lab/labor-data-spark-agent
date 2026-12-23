"""Scores a system on the out-of-sample questions by running the SQL it ran, not by reading its prose.

  python bench/score.py bench/test/questions.jsonl harness <events dir> <score.json>
  python bench/score.py bench/test/questions.jsonl calls   <dir with ID.calls.jsonl and ID.answer.md> <score.json>

For each question: every SELECT the system ran is run again and its result compared with the
reference result (same rule as the agreement between the two reference models: same numbers,
rounding tolerated, extra label or count columns tolerated).
  final_match  the last successful query gives the reference result
  any_match    some query of the run gives it
  reported     share of the reference numbers (first 3 rows) that appear in the written answer
  in_format    at most three sentences outside the table, a markdown table, no lists or headings
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
import reference as R  # noqa: E402
from score_runs import has, numbers, parts, shape  # noqa: E402


def from_harness(path):
    run = json.loads(path.read_text(encoding="utf-8"))
    all_parts = parts(run)
    sqls = []
    for p in all_parts:
        if p.get("type") == "tool" and "labor_data" in p.get("name", "") and ("query" in p["name"] or "chart" in p["name"]):
            value = p.get("input")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except json.JSONDecodeError:
                    value = {}
            if isinstance(value, dict) and value.get("sql"):
                sqls.append(value["sql"])
    texts = [p.get("text") or "" for p in all_parts if p.get("type") == "text" and (p.get("text") or "").strip()]
    tools = [p["name"].replace("skills_op_labor_data_pt_", "").replace("skills_op_labor_data_", "") for p in all_parts if p.get("type") == "tool"]
    return {"sqls": sqls, "answer": texts[-1] if texts else "", "seconds": run.get("seconds"), "outcome": run.get("outcome"), "tool_calls": tools}


def from_calls(folder, qid):
    calls = [json.loads(l) for l in (folder / f"{qid}.calls.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()] if (folder / f"{qid}.calls.jsonl").exists() else []
    answer = (folder / f"{qid}.answer.md").read_text(encoding="utf-8") if (folder / f"{qid}.answer.md").exists() else ""
    seconds = round(calls[-1]["at"] - calls[0]["at"], 1) if calls else None
    return {"sqls": [c["input"][0] for c in calls if c["tool"] == "query" and c["input"]], "answer": answer, "seconds": seconds,
            "outcome": "answered" if answer.strip() else "no answer", "tool_calls": [c["tool"] for c in calls]}


def score(ref, run):
    results = []
    for sql in run["sqls"]:
        try:
            results.append(R.run_sql(sql)[1])
        except Exception:
            results.append(None)
    matches = [rows is not None and R.verdict({"rows": ref["result"]}, {"rows": rows}) in ("same", "same-core") for rows in results]
    done = [m for m, rows in zip(matches, results) if rows is not None]
    head = [float(c) for row in ref["result"][:3] for c in row if isinstance(c, (int, float)) and not isinstance(c, bool)]
    reported = numbers(run["answer"])
    sentences, table_rows, lists = shape(run["answer"])
    return {"id": ref["id"], "question_author": ref["question_author"], "outcome": run["outcome"], "seconds": run["seconds"],
            "queries": len(run["sqls"]), "query_errors": sum(r is None for r in results),
            "final_match": bool(done) and done[-1], "any_match": any(matches),
            "reported": round(sum(has(reported, v) for v in head) / len(head), 3) if head else None,
            "sentences": sentences, "table_rows": table_rows, "in_format": bool(run["answer"].strip()) and sentences <= 3 and table_rows >= 1 and not lists,
            "tool_calls": run["tool_calls"], "last_sql": run["sqls"][-1] if run["sqls"] else None, "answer": run["answer"]}


if __name__ == "__main__":
    refs = [json.loads(l) for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]
    kind, folder = sys.argv[2], Path(sys.argv[3])
    rows = []
    for ref in refs:
        if kind == "harness":
            file = folder / (ref["id"] + ".json")
            run = from_harness(file) if file.exists() else {"sqls": [], "answer": "", "seconds": None, "outcome": "not run", "tool_calls": []}
        else:
            run = from_calls(folder, ref["id"])
        row = score(ref, run)
        rows.append(row)
        print(row["id"], "final" if row["final_match"] else "any  " if row["any_match"] else "NO   ", f'reported={row["reported"]}', f'{row["sentences"]} sent, {row["table_rows"]} rows, format {"ok" if row["in_format"] else "NO"}', f'| {row["queries"]} queries, {row["query_errors"]} failed | {row["seconds"]} s', row["outcome"])
    total = {"questions": len(rows), "final_match": sum(r["final_match"] for r in rows), "any_match": sum(r["any_match"] for r in rows),
             "final_match_and_reported": sum(r["final_match"] and (r["reported"] or 0) >= 0.99 for r in rows),
             "in_format": sum(r["in_format"] for r in rows), "final_match_and_in_format": sum(r["final_match"] and r["in_format"] for r in rows)}
    print(total)
    Path(sys.argv[4]).write_text(json.dumps({**total, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
