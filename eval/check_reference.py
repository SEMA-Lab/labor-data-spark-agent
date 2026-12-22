# -*- coding: utf-8 -*-
"""Re-runs every reference query on the dataset and checks it returns the stored result table.
  python check_reference.py questions.jsonl <dataset dir>
"""
import json
import sys
from pathlib import Path

import duckdb

con = duckdb.connect()
for table in ("rais_jobs", "rais_establishments", "caged_movements", "caged_late", "caged_deleted"):
    folder, file = Path(sys.argv[2]) / table, Path(sys.argv[2]) / (table + ".parquet")
    if folder.is_dir() or file.exists():
        con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{folder.as_posix() + '/*.parquet' if folder.is_dir() else file.as_posix()}')")


def norm(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return str(value)


bad = 0
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    row = json.loads(line)
    got = sorted(([norm(v) for v in r] for r in con.execute(row["reference_sql"]).fetchall()), key=str)
    want = sorted(([norm(v) for v in r] for r in row["result"]), key=str)
    same = len(got) == len(want) and all(len(a) == len(b) and all(x == y or (isinstance(x, float) and isinstance(y, float) and abs(x - y) <= 0.011) for x, y in zip(a, b)) for a, b in zip(got, want))
    bad += not same
    print(row["id"], "ok" if same else "DIFFERENT")
print("all reference results reproduced" if not bad else f"{bad} differ")
sys.exit(1 if bad else 0)
