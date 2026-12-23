"""The skill's three reading tools on the command line, for a system that is not driven by the harness.
Returns exactly what the skill returns to the local agent, and logs every call.

  python bench/tool.py <calls.jsonl> tables
  python bench/tool.py <calls.jsonl> columns <table> [search words]
  python bench/tool.py <calls.jsonl> query "<one SELECT>"
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("LABOR_DATA_DIR", str(ROOT / "dataset"))
sys.path.insert(0, str(ROOT / "skill" / "labor-data" / "scripts"))
import labor  # noqa: E402

log, op, *rest = sys.argv[1:]
started = time.time()
try:
    if op == "tables":
        result = labor.list_tables()
    elif op == "columns":
        result = labor.columns(rest[0], " ".join(rest[1:]) or None)
    elif op == "query":
        result = labor.query(rest[0])
    else:
        raise ValueError("Unknown tool " + op + ". Tools: tables, columns, query.")
except Exception as error:
    result = {"error": str(error).replace(labor.data_dir().as_posix(), "<data>")}
Path(log).parent.mkdir(parents=True, exist_ok=True)
with open(log, "a", encoding="utf-8") as stream:
    stream.write(json.dumps({"at": round(started, 1), "tool": op, "input": rest, "error": result.get("error")}, ensure_ascii=False) + "\n")
sys.stdout.reconfigure(encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=1))
