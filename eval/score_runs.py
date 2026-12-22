# -*- coding: utf-8 -*-
"""Compares agent runs with the reference answers.

For each question the reference is a table. Its value cells are the numeric cells outside the first
(key) column. A value is "computed" when it appears in the output of a labor-data tool call of the
run, and "reported" when it appears in the final text (first three reference rows only).
Tolerance 0.011 absolute. The answer format is checked too: at most three sentences outside the
table, and a markdown table. The match is on numbers alone: it does not prove the label next to a
number is right, so a human still reads the answers.
  python score_runs.py questions.jsonl <events dir> [<score.json>]
"""
import json
import re
import sys
from pathlib import Path

NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def numbers(text):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return sorted({float(n) for n in NUMBER.findall(text)})


def has(pool, value):
    import bisect
    i = bisect.bisect_left(pool, value - 0.011)
    return i < len(pool) and pool[i] <= value + 0.011


def parts(run):
    last = {}
    for event in run["events"]:
        if event["type"] == "part.snapshot":
            last[(event.get("messageId"), event["part"].get("id"))] = event["part"]
    return list(last.values())


def shape(text):
    """Sentences outside the table, and table rows, of the final answer."""
    lines = text.strip().splitlines()
    table = [l for l in lines if l.strip().startswith("|")]
    prose = " ".join(l.strip() for l in lines if l.strip() and not l.strip().startswith("|"))
    prose = re.sub(r"`[^`]*`", "x", prose)
    return len(re.findall(r"[.!?:](?=\s|$)", prose)) or (1 if prose else 0), max(0, len(table) - 2), bool(re.search(r"^\s*(#|[-*] |\d+\. )", "\n".join(l for l in lines if not l.strip().startswith("|")), re.M))


def score(reference, run):
    values = [float(c) for row in reference["result"] for c in row[1:] if isinstance(c, (int, float)) and not isinstance(c, bool)]
    head = [float(c) for row in reference["result"][:3] for c in row[1:] if isinstance(c, (int, float)) and not isinstance(c, bool)]
    all_parts = parts(run)
    tools = [p for p in all_parts if p.get("type") == "tool"]
    labor = [p for p in tools if "labor_data" in p.get("name", "")]
    computed = numbers(" ".join(str(p.get("summary", "")) + str(p.get("output", "")) for p in labor if "query" in p["name"] or "tabulate" in p["name"]))
    texts = [p.get("text") or "" for p in all_parts if p.get("type") == "text" and (p.get("text") or "").strip()]
    text = texts[-1] if texts else ""   # the final answer is the last text part; earlier ones are narration
    sentences, table_rows, lists = shape(text)
    in_format = bool(text) and sentences <= 3 and table_rows >= 1 and not lists
    reported = numbers(text)
    error = next((e.get("error") for e in run["events"] if e["type"] == "run.finished" and e.get("error")), None)
    # Per reference column: the reference may hold more columns than the question asks for
    # (hires and separations beside the balance), so the columns are also scored one by one.
    width = len(reference["result"][0])
    by_column = {}
    for index in range(1, width):
        cells = [float(row[index]) for row in reference["result"] if isinstance(row[index], (int, float)) and not isinstance(row[index], bool)]
        if cells:
            by_column[reference["result_columns"][index]] = round(sum(has(computed, v) for v in cells) / len(cells), 3)
    c = sum(has(computed, v) for v in values) / len(values) if values else None
    r = sum(has(reported, v) for v in head) / len(head) if head else None
    return {"id": reference["id"], "question": run["question"], "outcome": run["outcome"], "run_error": error, "seconds": run["seconds"],
            "tool_calls": [p["name"].replace("skills_op_labor_data_", "") for p in tools],
            "tool_errors": sum(1 for p in tools if p.get("status") == "error" or '"error"' in str(p.get("summary", ""))[:40]),
            "used_sql": any("query" in p["name"] for p in labor), "used_python": any("tabulate" in p["name"] for p in labor),
            "computed_by_column": by_column, "one_column_complete": any(v >= 0.99 for v in by_column.values()),
            "computed": None if c is None else round(c, 3), "reported": None if r is None else round(r, 3),
            "verdict": "no answer" if not text.strip() else "correct" if c is not None and c >= 0.99 and r >= 0.99 else
                       "computed, not fully reported" if c is not None and c >= 0.99 else "partial" if c and c >= 0.5 else "wrong or missing",
            "sentences": sentences, "table_rows": table_rows, "in_format": in_format, "answer": text}


if __name__ == "__main__":
    reference = {r["id"]: r for r in map(json.loads, Path(sys.argv[1]).read_text(encoding="utf-8").splitlines())}
    rows = [score(reference[f.stem], json.loads(f.read_text(encoding="utf-8"))) for f in sorted(Path(sys.argv[2]).glob("*.json")) if f.stem in reference]
    tally = {}
    for row in rows:
        tally[row["verdict"]] = tally.get(row["verdict"], 0) + 1
        print(row["id"], f'{row["seconds"]:6.1f}s', f'computed={row["computed"]}', f'reported={row["reported"]}', row["verdict"], f'| {row["sentences"]} sent, {row["table_rows"]} rows, format {"ok" if row["in_format"] else "NO"}', "|", ",".join(row["tool_calls"]), "| errors", row["tool_errors"], row["run_error"] or "")
    print(len(rows), "runs", tally, "| both paths used:", sum(r["used_sql"] and r["used_python"] for r in rows), "| at least one reference column complete:", sum(r["one_column_complete"] for r in rows), "| in format:", sum(r["in_format"] for r in rows),
          "| correct and in format:", sum(r["in_format"] and r["verdict"] == "correct" for r in rows), "| median seconds:", sorted(r["seconds"] for r in rows)[len(rows) // 2] if rows else None)
    if len(sys.argv) > 3:
        Path(sys.argv[3]).write_text(json.dumps({"runs": len(rows), "tally": tally, "both_paths": sum(r["used_sql"] and r["used_python"] for r in rows), "one_column_complete": sum(r["one_column_complete"] for r in rows), "in_format": sum(r["in_format"] for r in rows), "correct_and_in_format": sum(r["in_format"] and r["verdict"] == "correct" for r in rows), "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
