"""Scores a run without the skill, where the model computes with its own Python in the shell.

  python bench/score_open.py bench/test/questions.jsonl <events dir> <score.json>

There is no tool call holding one SELECT to run again, so this scorer reads numbers:
  in_outputs   share of the numbers of the reference result found in the output of some shell command
  in_answer    share of them found in the written answer
  correct      every number of the reference result is in the answer, or in one shell output
It also lists what the runner allowed and refused (see APPROVE_WORKSPACE in eval/run_agent.mjs).
A reference number counts as found when the text holds it or a rounding of it (2 to 4 decimals,
or times 100 for a share).
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from score_runs import has, numbers, parts, shape  # noqa: E402


def found(pool, value):
    return has(pool, value) or any(has(pool, round(value * k, d)) for k in (1, 100) for d in (2, 3, 4)) or (float(value).is_integer() and has(pool, int(value)))


def share(pool, wanted):
    return round(sum(found(pool, v) for v in wanted) / len(wanted), 3) if wanted else None


if __name__ == "__main__":
    refs = [json.loads(l) for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]
    folder, rows = Path(sys.argv[2]), []
    for ref in refs:
        file = folder / (ref["id"] + ".json")
        if not file.exists():
            continue
        run = json.loads(file.read_text(encoding="utf-8"))
        all_parts = parts(run)
        shell = [p for p in all_parts if p.get("type") == "tool" and p.get("name") == "bash"]
        outputs = [str(p.get("summary") or "") for p in shell if p.get("status") == "completed"]
        texts = [p.get("text") or "" for p in all_parts if p.get("type") == "text" and (p.get("text") or "").strip()]
        answer = texts[-1] if texts and run.get("outcome") == "done" else ""
        wanted = [float(c) for row in ref["result"] for c in row if isinstance(c, (int, float)) and not isinstance(c, bool)]
        per_output = [share(numbers(o), wanted) or 0 for o in outputs]
        in_answer = share(numbers(answer), wanted) or 0
        sentences, table_rows, lists = shape(answer)
        approvals = Counter(a["answer"] + ": " + a["why"] for a in run.get("approvals", []))
        row = {"id": ref["id"], "outcome": run.get("outcome"), "seconds": run.get("seconds"),
               "shell_calls": len(shell), "shell_completed": len(outputs),
               "tools": dict(Counter(p.get("name") for p in all_parts if p.get("type") == "tool")),
               "in_outputs": max(per_output, default=0), "in_answer": in_answer,
               "correct": in_answer >= 0.999 or max(per_output, default=0) >= 0.999,
               "in_format": bool(answer.strip()) and sentences <= 3 and table_rows >= 1 and not lists,
               "approvals": dict(approvals), "answer": answer}
        rows.append(row)
        print(row["id"], row["outcome"], f'{row["seconds"]} s', "correct" if row["correct"] else "NO", f'outputs={row["in_outputs"]} answer={row["in_answer"]}',
              f'shell {row["shell_completed"]}/{row["shell_calls"]}', "format ok" if row["in_format"] else "")
    total = {"questions": len(rows), "correct": sum(r["correct"] for r in rows), "answered": sum(bool(r["answer"].strip()) for r in rows),
             "timeout": sum(r["outcome"] == "timeout" for r in rows), "in_format": sum(r["in_format"] for r in rows),
             "approvals": dict(sum((Counter(r["approvals"]) for r in rows), Counter()))}
    print(total)
    Path(sys.argv[3]).write_text(json.dumps({**total, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
