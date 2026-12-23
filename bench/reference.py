"""Out-of-sample questions and their reference, written by hosted models that did not write the skill.

  python bench/reference.py profile                                   # which codes really occur in the data
  python bench/reference.py questions --model kimi-k3 --prefix K      # 4 candidates per persona
  python bench/reference.py questions --model agnes-3.0-pro --prefix A
  python bench/reference.py solve --model kimi-k3 --role author --reps 1
  python bench/reference.py solve --model agnes-3.0-pro --role annotator --reps 1
  python bench/reference.py select                                    # keep 3 per author and persona
  python bench/reference.py solve --model kimi-k3 --role author --reps 10 --selected
  python bench/reference.py solve --model agnes-3.0-pro --role annotator --reps 10 --selected
  python bench/reference.py build                                     # questions.jsonl with the reference

All commands take --out (default bench/test). Keys come from the environment, see PROVIDERS.
Only the public dictionary, the question texts and aggregated results are sent to the providers.
"""
import argparse
import concurrent.futures
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("LABOR_DATA_DIR", str(ROOT / "dataset"))
sys.path.insert(0, str(ROOT / "skill" / "labor-data" / "scripts"))
import labor  # noqa: E402

# model -> (base URL, name of the environment variable that holds the key)
PROVIDERS = {
    "kimi-k3": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_INTL_API_KEY"),
    "glm-5.4": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_INTL_API_KEY"),
    "agnes-3.0-pro": ("https://apihub.agnes-ai.com/v1", "AGNES_API_KEY"),
    "agnes-3.0-flash": ("https://apihub.agnes-ai.com/v1", "AGNES_API_KEY"),
}
DICTIONARY = json.loads((ROOT / "skill" / "labor-data" / "reference" / "dictionary.json").read_text(encoding="utf-8"))
DATA_TABLES = ["rais_jobs", "rais_establishments", "caged_movements", "caged_late", "caged_deleted"]
PERSONAS = {"E": "economist", "S": "sociologist", "J": "journalist"}
CANDIDATES, KEEP = 4, 3
MAX_STEPS = 12
LOCK = threading.Lock()


def chat(model, messages, tools=None, tries=4):
    base, key = PROVIDERS[model]
    body = {"model": model, "messages": messages, "max_tokens": 32000}
    if tools:
        body["tools"] = tools
    request = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": "Bearer " + os.environ[key], "Content-Type": "application/json"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            if error.code < 500 and error.code != 429:
                raise RuntimeError(f"HTTP {error.code}: {detail}") from None
            last = f"HTTP {error.code}: {detail}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as error:
            last = repr(error)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("gave up: " + last)


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def load(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")


# ---------- profile ----------

def cmd_profile(args):
    """Codes that really occur in each coded column. The dictionary lists codes the release never uses,
    and a question about one of those has a table of zeros for an answer."""
    con, profile = labor.connect(), {}
    for table in DATA_TABLES:
        for column in DICTIONARY["tables"][table]["columns"]:
            if "codes" not in column:
                continue
            present = [str(r[0]) for r in con.execute(f"SELECT DISTINCT {column['name']} FROM {table} ORDER BY 1").fetchall()]
            profile.setdefault(table, {})[column["name"]] = {
                "present": present, "listed_but_absent": [c for c in column["codes"] if c not in present],
                "constant": len(present) == 1}
    save(ROOT / "bench" / "profile.json", profile)
    for table, columns in profile.items():
        print(table, "constant:", [c for c, v in columns.items() if v["constant"]])


# ---------- questions ----------

RULES = """You write test questions for a small benchmark. An analyst agent will answer each question by running ONE read-only DuckDB SELECT over ONE of the data tables described below (a small lookup table for state or sector names may be joined).

DATA DICTIONARY (JSON):
{dictionary}

CODES THAT REALLY OCCUR IN THIS RELEASE (JSON; never build a question on a code under "listed_but_absent" or on a column marked "constant"):
{profile}

QUESTIONS THAT ALREADY EXIST (do not repeat or paraphrase any of them):
{seen}

Write exactly {n} NEW questions in English, in your own voice and about what you care about:
- Question 1 on rais_jobs, question 2 on caged_movements, questions 3 and 4 on any data table (use rais_establishments, caged_late or caged_deleted at least once).
- Plain language: never name a table, a column or an SQL expression. Category codes may appear as numbers beside their meaning, for example "companies (code 0)".
- The question text alone must fix one answer. Say in the question itself: which records count (for the yearly job records: only those active on December 31, or every record of the year; for monthly movements: hires, separations or both); for any average, median or minimum of pay, that records with zero pay are left out; whether categories recorded as ignored or not identified are kept as their own rows or left out; the columns to show; the order, the tie-break and the number of rows.
- The answer is a table of 2 to 30 rows.
- At least 2 of the {n} questions need more than a plain count by group: a share, a ratio between groups, a conditional aggregate, a threshold on groups, or a top-k inside a filter.

Return ONLY a JSON object: {{"questions": [{{"table": "...", "question": "...", "operation": "short label"}}]}}"""


def cmd_questions(args):
    out = Path(args.out)
    profile = load(ROOT / "bench" / "profile.json") or sys.exit("run profile first")
    seen = [json.loads(line)["question"] for line in (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    for path in sorted(out.glob("candidates-*.json")):
        seen += [q["question"] for q in load(path)]
    items, raw = [], []
    for letter, persona in PERSONAS.items():
        system = (ROOT / "bench" / "personas" / (persona + ".md")).read_text(encoding="utf-8").strip()
        user = RULES.format(n=CANDIDATES, dictionary=json.dumps({t: DICTIONARY["tables"][t] for t in DICTIONARY["tables"]}, ensure_ascii=False),
                            profile=json.dumps(profile, ensure_ascii=False), seen=json.dumps(seen, ensure_ascii=False, indent=0))
        reply = chat(args.model, [{"role": "system", "content": system}, {"role": "user", "content": user}])
        raw.append({"persona": persona, "system": system, "user": user, "reply": reply})
        save(out / "authoring" / f"questions-{args.prefix}-raw.json", raw)
        for number, item in enumerate(parse_json(reply["choices"][0]["message"]["content"])["questions"], 1):
            if item["table"] not in DATA_TABLES:
                raise SystemExit("unknown table in question: " + str(item))
            item = {"id": f"{args.prefix}{letter}{number}", "persona": persona, "question_author": args.model, **item}
            items.append(item)
            seen.append(item["question"])
            print(item["id"], item["table"], "|", item["question"], flush=True)
    save(out / f"candidates-{args.prefix}.json", items)


# ---------- solve ----------

TOOLS = [
    {"type": "function", "function": {"name": "list_tables", "description": "Tables, what one row is, row counts.",
                                      "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "columns", "description": "Columns, types, meanings and code lists of one table.",
                                      "parameters": {"type": "object", "properties": {"table": {"type": "string"}, "search": {"type": "string"}}, "required": ["table"]}}},
    {"type": "function", "function": {"name": "query", "description": "Run one read-only DuckDB SELECT and see the result (at most 60 seconds).",
                                      "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {"name": "submit", "description": "Give the final SELECT whose result is the answer to the question. Call it once, after checking the result.",
                                      "parameters": {"type": "object", "properties": {"sql": {"type": "string"}, "answer": {"type": "string", "description": "At most three sentences: how the answer was reached and the answer."}}, "required": ["sql", "answer"]}}},
]
SOLVER = """You answer one question about Brazilian labor-market microdata by writing one DuckDB SELECT.
Look at the tables and columns first, run the query, check that the result answers exactly what was asked, then call submit with the final SELECT.
Follow the definitions written in the question literally. Return only the columns the question asks for, with clear names. Do not round unless asked."""


def run_sql(sql):
    """The skill's guarded reader (one SELECT, read-only, timeout), without its hints, so the solver decides alone."""
    result = labor.query(sql, output="rows", include_zero_pay=True)
    return result["columns"], result["sheets"][0]["rows"]


def hide(text):
    """The local data folder never goes to a provider."""
    return text.replace(labor.data_dir().as_posix(), "<data>").replace(str(labor.data_dir()), "<data>")


def tool(name, arguments):
    try:
        if name == "list_tables":
            return labor.list_tables()
        if name == "columns":
            return labor.columns(arguments["table"], arguments.get("search"))
        if name in ("query", "submit"):
            names, rows = run_sql(arguments["sql"])
            return {"columns": names, "row_count": len(rows), "rows": rows[:60]}
    except Exception as error:  # the model reads the error and tries again
        return {"error": str(error)[:800]}
    return {"error": "unknown tool " + name}


def solve_one(model, item, rep):
    messages = [{"role": "system", "content": SOLVER}, {"role": "user", "content": "Question: " + item["question"]}]
    record = {"id": item["id"], "rep": rep, "model": model, "steps": [], "sql": None, "answer": None, "columns": None, "rows": None, "error": None}
    started = time.time()
    try:
        for _ in range(MAX_STEPS):
            message = chat(model, messages, TOOLS)["choices"][0]["message"]
            messages.append(message)
            calls = message.get("tool_calls") or []
            if not calls:
                messages.append({"role": "user", "content": "Call submit with the final SELECT."})
                continue
            for call in calls:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    arguments, result = {}, {"error": "arguments were not valid JSON"}
                else:
                    result = tool(name, arguments)
                record["steps"].append({"tool": name, "arguments": arguments, "error": result.get("error") if isinstance(result, dict) else None})
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": hide(json.dumps(result, ensure_ascii=False, default=str))[:20000]})
                if name == "submit" and "error" not in result:
                    record.update(sql=arguments["sql"], answer=arguments.get("answer"))
                    record["columns"], record["rows"] = run_sql(arguments["sql"])
            if record["sql"]:
                break
        else:
            record["error"] = "no submit within the step limit"
    except Exception as error:
        record["error"] = hide(str(error))[:500]
    record["seconds"] = round(time.time() - started, 1)
    return json.loads(hide(json.dumps(record, ensure_ascii=False, default=str)))


def candidates(out):
    items = []
    for path in sorted(Path(out).glob("candidates-*.json")):
        items += load(path)
    return items


def cmd_solve(args):
    out = Path(args.out)
    target = out / "authoring" / f"solve-{args.role}.json"
    done = {(r["id"], r["rep"]): r for r in load(target, [])}
    items = candidates(out)
    if args.selected:
        chosen = {q["id"] for q in load(out / "questions.json")}
        items = [q for q in items if q["id"] in chosen]
    todo = [(q, rep) for q in items for rep in range(1, args.reps + 1) if (q["id"], rep) not in done or (done[(q["id"], rep)]["error"] and args.retry)]
    print(len(todo), "to solve", flush=True)

    def work(pair):
        record = solve_one(args.model, *pair)
        with LOCK:
            done[(record["id"], record["rep"])] = record
            save(target, [done[k] for k in sorted(done)])
            print(record["id"], "rep", record["rep"], args.role, "rows", None if record["rows"] is None else len(record["rows"]), "steps", len(record["steps"]), record["seconds"], "s", record["error"] or "", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, todo))


# ---------- compare ----------

def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def close(x, y):
    """Equal numbers, also when one side rounded the other (0.007241 against 0.01)."""
    if abs(x - y) <= 1e-6 * max(1.0, abs(x), abs(y)):
        return True
    # Within half a unit of the last decimal the rounded side kept (0 to 4 decimals).
    return any(round(r, d) == r and abs(v - r) <= 0.5 * 10 ** -d * (1 + 1e-9) + 1e-12 for v, r in ((x, y), (y, x)) for d in range(0, 5))


def numeric_columns(rows):
    """Each all-number column as a sorted list. Text columns (names, labels) are left out of the comparison."""
    out = []
    for i in range(len(rows[0]) if rows else 0):
        values = [number(r[i]) for r in rows]
        if all(v is not None for v in values):
            out.append(sorted(values))
    return out


def degenerate(rows):
    """A measure that is the same in every row (all zero, all one value) answers nothing."""
    return len(rows) > 1 and any(len(set(col)) == 1 for col in numeric_columns(rows))


def verdict(a, b):
    if a["rows"] is None or b["rows"] is None:
        return "missing"
    if len(a["rows"]) != len(b["rows"]):
        return "different"
    cols_a, cols_b = numeric_columns(a["rows"]), numeric_columns(b["rows"])
    equal = lambda x, y: all(close(p, q) for p, q in zip(x, y))
    # A share is the same answer as a fraction (0.5014) or as a percentage (50.14): the questions do not fix the unit.
    match = lambda x, y: equal(x, y) or equal([v * 100 for v in x], y) or equal(x, [v * 100 for v in y])
    small, large = (cols_a, cols_b) if len(cols_a) <= len(cols_b) else (cols_b, cols_a)
    if not small or not all(any(match(col, other) for other in large) for col in small):
        return "different"
    # Same numbers; one side may carry an extra column (a code beside its label, a count behind a share).
    return "same" if len(cols_a) == len(cols_b) else "same-core"


def same(a, b):
    return verdict(a, b) in ("same", "same-core")


def clusters(records):
    """Repetitions grouped by result: the first of each group stands for it. Largest group first."""
    groups = []
    for record in records:
        if record["rows"] is None:
            continue
        for group in groups:
            if same(group[0], record):
                group.append(record)
                break
        else:
            groups.append([record])
    return sorted(groups, key=len, reverse=True)


def by_id(path):
    out = {}
    for record in load(path, []):
        out.setdefault(record["id"], []).append(record)
    return out


def cmd_select(args):
    """After one solution by each model: keep, per author and persona, the first candidates on which the
    two models agree, whose result is not the same number in every row and has 2 to 30 rows."""
    out = Path(args.out)
    author, annotator = by_id(out / "authoring" / "solve-author.json"), by_id(out / "authoring" / "solve-annotator.json")
    kept, report, count = [], [], {}
    for item in candidates(out):
        a = next((r for r in author.get(item["id"], []) if r["rep"] == 1), {"rows": None})
        b = next((r for r in annotator.get(item["id"], []) if r["rep"] == 1), {"rows": None})
        agreement = verdict(a, b)
        reason = None
        if agreement not in ("same", "same-core"):
            reason = "the two models did not reach the same result (" + agreement + ")"
        elif degenerate(a["rows"]):
            reason = "a measure is the same in every row"
        elif not 2 <= len(a["rows"]) <= 30:
            reason = f"{len(a['rows'])} rows, outside 2 to 30"
        key = (item["question_author"], item["persona"])
        if reason is None and count.get(key, 0) >= KEEP:
            reason = "spare: the quota of its author and persona was already filled"
        if reason is None:
            count[key] = count.get(key, 0) + 1
            kept.append(item)
        report.append({"id": item["id"], "kept": reason is None, "reason": reason, "agreement": agreement})
        print(item["id"], "KEEP" if reason is None else "drop: " + reason)
    save(out / "authoring" / "selection.json", report)
    save(out / "questions.json", [{"id": q["id"], "question": q["question"]} for q in kept])
    print(len(kept), "kept;", {f"{k[0]}/{k[1]}": v for k, v in count.items()})


def cmd_build(args):
    """questions.jsonl: the reference is the author's most frequent result over its repetitions."""
    out = Path(args.out)
    author, annotator = by_id(out / "authoring" / "solve-author.json"), by_id(out / "authoring" / "solve-annotator.json")
    chosen = {q["id"] for q in load(out / "questions.json")}
    lines = []
    for item in candidates(out):
        if item["id"] not in chosen:
            continue
        ga, gb = clusters(author.get(item["id"], [])), clusters(annotator.get(item["id"], []))
        ref = ga[0][0] if ga else None
        line = {**item, "reference_author": ref and ref["model"], "reference_sql": ref and ref["sql"], "result_columns": ref and ref["columns"],
                "result": ref and ref["rows"], "reference_answer": ref and ref["answer"],
                "author_runs": sum(r["rows"] is not None for r in author.get(item["id"], [])), "author_runs_failed": sum(r["rows"] is None for r in author.get(item["id"], [])), "author_runs_with_reference_result": len(ga[0]) if ga else 0, "author_distinct_results": len(ga),
                "annotator": gb[0][0]["model"] if gb else None, "annotator_sql": gb[0][0]["sql"] if gb else None,
                "annotator_runs": sum(r["rows"] is not None for r in annotator.get(item["id"], [])), "annotator_runs_failed": sum(r["rows"] is None for r in annotator.get(item["id"], [])), "annotator_distinct_results": len(gb),
                "annotator_runs_with_reference_result": sum(same(ref, r) for r in annotator.get(item["id"], [])) if ref else 0,
                "modal_agreement": verdict(ref, gb[0][0]) if ref and gb else "missing"}
        lines.append(line)
        print(line["id"], line["persona"][:4], "author", f'{line["author_runs_with_reference_result"]}/{line["author_runs"]}', "annotator", f'{line["annotator_runs_with_reference_result"]}/{line["annotator_runs"]}', line["modal_agreement"])
    (out / "questions.jsonl").write_text("".join(json.dumps(l, ensure_ascii=False, default=str) + "\n" for l in lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("profile", "questions", "solve", "select", "build"):
        p = sub.add_parser(name)
        p.add_argument("--out", default=str(ROOT / "bench" / "test"))
        if name in ("questions", "solve"):
            p.add_argument("--model", required=True, choices=list(PROVIDERS))
        if name == "questions":
            p.add_argument("--prefix", required=True)
        if name == "solve":
            p.add_argument("--role", required=True, choices=["author", "annotator"])
            p.add_argument("--reps", type=int, default=1)
            p.add_argument("--workers", type=int, default=3)
            p.add_argument("--selected", action="store_true")
            p.add_argument("--retry", action="store_true")
    args = parser.parse_args()
    globals()["cmd_" + args.command](args)


if __name__ == "__main__":
    main()
