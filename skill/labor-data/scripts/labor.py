# -*- coding: utf-8 -*-
"""labor-data skill: read-only questions over the public labor parquet tables (DuckDB + Python).

Two ways to the same number:
  query    -> one SQL SELECT written by the model, run by DuckDB.
  tabulate -> a structured request (table, group_by, where, measure); Python validates every name
              against the dictionary and builds the relation with the DuckDB Python API.
"""
import json
import os
import re
import threading
import time
from decimal import Decimal
from pathlib import Path

import duckdb

SKILL = Path(__file__).resolve().parent.parent
DICTIONARY = json.loads((SKILL / "reference" / "dictionary.json").read_text(encoding="utf-8"))
TABLES = DICTIONARY["tables"]
LOOKUPS = {"states": ["state_code", "state_abbr", "state_name", "region_name"],
           "cnae_sections": ["cnae_section", "section_name"]}
INLINE_ROWS = 60
MAX_ROWS = 5000
SECONDS = int(os.environ.get("LABOR_QUERY_SECONDS", "60"))
BIG = [t for t in TABLES if t not in LOOKUPS]
# Columns that are codes of a lookup table: the result names them without a join.
EXTRA = {"state_code": {str(r[0]): f"{r[1]} {r[2]}" for r in DICTIONARY["lookups"]["states"]} | {"99": "unknown"}}


def timed(con, run):
    """Runs a query with a time limit: a join that multiplies rows must stop, not hang the agent."""
    timer = threading.Timer(SECONDS, con.interrupt)
    timer.start()
    try:
        return run()
    except duckdb.InterruptException:
        raise ValueError(f"The query ran for more than {SECONDS} seconds and was stopped. It probably joins or scans too much. Use one data table, filter it, and aggregate with GROUP BY.") from None
    finally:
        timer.cancel()


def data_dir():
    """LABOR_DATA_DIR, else the folder written in data_dir.txt, else ./data inside the skill."""
    value = os.environ.get("LABOR_DATA_DIR")
    pointer = SKILL / "data_dir.txt"
    if not value and pointer.exists():
        value = pointer.read_text(encoding="utf-8").strip()
    path = Path(value) if value else SKILL / "data"
    if not path.is_dir():
        raise FileNotFoundError("Labor data folder not found: " + str(path) + ". Build it with build_dataset.py and write its path in data_dir.txt.")
    return path.resolve()


def connect():
    folder = data_dir()
    con = duckdb.connect(":memory:")
    for name in TABLES:
        if name in LOOKUPS:
            con.execute(f"CREATE TABLE {name} ({', '.join(c['name'] + ' ' + c['type'] for c in TABLES[name]['columns'])})")
            con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(LOOKUPS[name]))})", DICTIONARY["lookups"][name])
        else:
            # A table is one file, or a folder of parts (rais_jobs comes as one file per region).
            file = ((folder / name).as_posix() + "/*.parquet" if (folder / name).is_dir() else (folder / (name + ".parquet")).as_posix()).replace("'", "''")
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{file}')")
    # The data folder is the only thing a query can reach, and nothing can be written.
    con.execute("SET memory_limit = '12GB'")
    con.execute("SET enable_progress_bar = false")
    con.execute("SET allowed_directories = ['" + folder.as_posix().replace("'", "''") + "']")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def plain(value):
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return round(value, 6)
    if value is None or isinstance(value, (int, str, bool)):
        return value
    return str(value)


KNOWN = {c["name"] for t in TABLES.values() for c in t["columns"]}


def cell(name, value):
    """Counts and money get thousands separators; codes, ages and other data columns stay as stored."""
    if value is None:
        return ""
    if isinstance(value, bool) or isinstance(value, str) or name in KNOWN:
        return str(value).replace("|", "/")
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.4f}".rstrip("0") if abs(value) < 10 and round(value, 2) != value else f"{value:,.2f}"
    return f"{int(value):,}"


def to_markdown(columns, rows, code_labels):
    """The result as a markdown table, with the meaning of each code beside it. The answer copies it."""
    headers, numeric = [], []
    for index, name in enumerate(columns):
        headers.append(name)
        numeric.append(name not in KNOWN and any(isinstance(r[index], (int, float)) and not isinstance(r[index], bool) for r in rows))
        if name in code_labels:
            headers.append(re.sub(r"_(code|flag)$", "", name) + ("" if re.search(r"_(code|flag)$", name) else "_label"))
            numeric.append(False)
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---:" if n else "---" for n in numeric) + "|"]
    for row in rows:
        cells = []
        for index, name in enumerate(columns):
            cells.append(cell(name, row[index]))
            if name in code_labels:
                cells.append(code_labels[name].get(str(row[index]), "other or unknown code"))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def pack(columns, rows, started, output, code_labels=None, **extra):
    rows = [[plain(v) for v in row] for row in rows]
    result = {"columns": columns, "row_count": len(rows), "elapsed_seconds": round(time.time() - started, 2), **extra}
    result["table_markdown"] = to_markdown(columns, rows[:INLINE_ROWS], code_labels or {})
    # Sums of the count columns, so the answer never has to add numbers by itself.
    totals = {name: f"{sum(r[i] for r in rows):,}" for i, name in enumerate(columns)
              if len(rows) > 1 and name not in KNOWN and not re.search(r"avg|mean|median|pct|percent|share|ratio|rate|min|max", name.lower())
              and all(isinstance(r[i], int) and not isinstance(r[i], bool) for r in rows)}
    if totals:
        result["totals"] = totals
    result["answer_format"] = "Write at most 3 sentences (how you got it, then the answer), then this table, then stop. Use only numbers shown here."
    if len(rows) > INLINE_ROWS:
        result["note"] = f"table_markdown shows the first {INLINE_ROWS} of {len(rows)} rows. Add ORDER BY and LIMIT, or pass output to save all rows."
    if output is not None:
        result["sheets"] = [{"name": "result", "headers": columns, "rows": rows}]
    return result


def hint(error, sql):
    """The fix a small model needs, next to the engine message."""
    text = str(error).split("\n\n")[0].strip()
    names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql))
    tips = []
    if "does not exist" in text and "Table" in text:
        tips.append("Tables: " + ", ".join(TABLES) + ".")
    if "not found in FROM clause" in text or "Referenced column" in text:
        used = [t for t in TABLES if t in names]
        for table in used[:2]:
            tips.append(f"Columns of {table}: " + ", ".join(c["name"] for c in TABLES[table]["columns"]) + ".")
    if "GROUP BY" in text:
        tips.append("Every selected column that is not inside COUNT/SUM/AVG must be in GROUP BY.")
    return ValueError(text + (" " + " ".join(tips) if tips else ""))


def list_tables():
    """Tables, what one row is, row counts."""
    con = connect()
    out = []
    for name, table in TABLES.items():
        rows = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        out.append({"table": name, "rows": rows, "one_row_is": table["row_is"], "use_for": table["use_for"],
                    "columns": len(table["columns"])})
    return {"dataset": DICTIONARY["dataset"], "tables": out,
            "next": "Call columns with one table name to see its columns and codes before writing a query."}


def columns(table, search=None):
    """Columns, types, meanings and code lists of one table. search keeps only matching columns."""
    if table not in TABLES:
        raise ValueError("Unknown table " + table + ". Tables: " + ", ".join(TABLES) + ".")
    info = TABLES[table]
    listed = info["columns"]
    if search:
        words = [w for w in re.split(r"[^a-z0-9]+", search.lower()) if len(w) > 1]
        keep = [c for c in listed if any(w in (c["name"] + " " + c["meaning"] + " " + " ".join(c.get("codes", {}).values())).lower() for w in words)]
        if keep:
            return {"table": table, "one_row_is": info["row_is"], "note": info["note"], "columns": keep,
                    "other_columns": [c["name"] for c in listed if c not in keep]}
    return {"table": table, "one_row_is": info["row_is"], "note": info["note"], "columns": listed}


MONEY = {"avg_monthly_pay", "avg_monthly_pay_mw", "december_pay", "december_pay_mw", "wage", "fixed_wage"}


def zero_pay(low):
    """Money columns averaged without excluding the zeros that mean 'no value'."""
    return [name for name in sorted(MONEY)
            if re.search(rf"(avg|median|quantile\w*|min)\s*\(\s*(\w+\.)?{name}\b", low) and not re.search(rf"{name}\s*>\s*0", low)]


def review(text, tables):
    """Likely mistakes that code can see in the SQL. A note, never a refusal: the question may want it."""
    low = re.sub(r"\s+", " ", text.lower())
    notes = []
    if re.search(r"select\s+\*", low):
        notes.append("SELECT * returns raw rows. Call columns for names and codes, then aggregate.")
    if "rais_jobs" in tables and "active_dec31" not in low:
        notes.append("This uses every job that existed in 2025, also the ones that ended. If the question is about jobs or workers at the end of the year, add active_dec31 = 1.")
    if tables & {"caged_movements", "caged_late", "caged_deleted"} and re.search(r"sex_code\s*=\s*2\b", low):
        notes.append("In CAGED tables sex_code is 1 male and 3 female. There is no 2.")
    if "rais_jobs" in tables and not tables & {"caged_movements", "caged_late", "caged_deleted"} and re.search(r"sex_code\s*=\s*3\b", low):
        notes.append("In rais_jobs sex_code is 1 male and 2 female. There is no 3.")
    if "caged_movements" in tables and re.search(r"(avg|median)\s*\(\s*(\w+\.)?wage\b", low) and "net_change" not in low:
        notes.append("This mixes hires and separations. For a hiring wage add net_change = 1.")
    return notes


def labels(tables, names, rows):
    """Meaning of each code that appears in a result column named like a code column of a used table."""
    out = {}
    for index, name in enumerate(names):
        found = [c["codes"] for t in tables if t not in LOOKUPS for c in TABLES[t]["columns"] if c["name"] == name and "codes" in c]
        if name in EXTRA:
            found = [EXTRA[name]]
        if found and all(f == found[0] for f in found):
            present = {str(row[index]) for row in rows[:INLINE_ROWS]}
            out[name] = {code: found[0].get(code, "other or unknown code") for code in sorted(present, key=lambda v: (len(v), v)) if code != "None"}
    return out


def query(sql, output=None, include_zero_pay=False):
    """One read-only SELECT over the labor tables."""
    text = sql.strip().rstrip(";").strip()
    statements = duckdb.extract_statements(text)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Send exactly one SELECT statement (WITH ... SELECT is fine). Nothing else is allowed.")
    low = text.lower()
    used = {t for t in TABLES if re.search(r"\b" + t + r"\b", low)}
    data_tables = sorted(t for t in used if t in BIG)
    if len(data_tables) > 1 and re.search(r"\bjoin\b", low) and not re.search(r"\bgroup\s+by\b.*\bjoin\b", low, re.S):
        raise ValueError("Do not join " + " and ".join(data_tables) + ": the data tables share no key, so a join multiplies rows. "
                         "Each table already has its own state_code, municipality_code and activity columns. Use one data table; join only states or cnae_sections for names.")
    missing = [] if include_zero_pay else zero_pay(re.sub(r"\s+", " ", low))
    if missing:
        raise ValueError(f"{missing[0]} is 0 when no pay was recorded, so the average or median would be too low. Add {missing[0]} > 0 to WHERE and run again. "
                         "Only if the question asks to keep zero pay, pass include_zero_pay: true.")
    con = connect()
    started = time.time()
    try:
        cursor = timed(con, lambda: con.execute(text))
        columns = [d[0] for d in cursor.description]
        rows = timed(con, lambda: cursor.fetchmany(MAX_ROWS + 1))
    except duckdb.Error as error:
        raise hint(error, text) from None
    if len(rows) > MAX_ROWS:
        raise ValueError(f"The result has more than {MAX_ROWS} rows. Aggregate with GROUP BY, or add ORDER BY and LIMIT.")
    extra = {"engine": "duckdb-sql", "sql": text}
    code_labels, notes = labels(used, columns, rows), review(text, used)
    if notes:
        extra["notes"] = notes
    return pack(columns, rows, started, output, code_labels=code_labels, **extra)


CONDITION = re.compile(r"^\s*([a-z_][a-z0-9_]*)\s*(=|!=|<>|>=|<=|>|<|in|not in|between)\s*(.+?)\s*$", re.I)
LITERAL = r"(?:-?\d+(?:\.\d+)?|'[^']*')"
VALUE = {"list": re.compile(rf"^\(\s*{LITERAL}(?:\s*,\s*{LITERAL})*\s*\)$"),
         "between": re.compile(rf"^{LITERAL}\s+and\s+{LITERAL}$", re.I), "one": re.compile(rf"^{LITERAL}$")}
MEASURES = {"count": "COUNT(*)", "sum": "SUM({c})", "avg": "AVG({c})", "median": "MEDIAN({c})", "min": "MIN({c})", "max": "MAX({c})"}


def tabulate(table, measure="count", column=None, group_by=None, where=None, top=None, output=None, include_zero_pay=False):
    """Python path: checks every name against the dictionary, then builds the relation step by step."""
    if table not in TABLES or table in LOOKUPS:
        raise ValueError("Unknown table " + str(table) + ". Tables: " + ", ".join(t for t in TABLES if t not in LOOKUPS) + ".")
    names = {c["name"]: c for c in TABLES[table]["columns"]}

    def known(name):
        if name not in names:
            raise ValueError(f"{table} has no column {name}. Columns: " + ", ".join(names) + ".")
        return name

    groups = [known(g) for g in (group_by or [])]
    conditions = []
    for item in where or []:
        match = CONDITION.match(item)
        if not match:
            raise ValueError(f"Cannot read the condition “{item}”. Write one column, one operator and a value, for example \"age >= 18\" or \"sex_code = 2\" or \"state_code in (33, 35)\".")
        name, operator, value = known(match.group(1).lower()), match.group(2).lower(), match.group(3)
        kind = "list" if operator in ("in", "not in") else "between" if operator == "between" else "one"
        if not VALUE[kind].match(value):
            raise ValueError(f"Cannot read the value in “{item}”. Use numbers, or text in single quotes.")
        conditions.append(f"{name} {operator} {value}")
    if measure not in MEASURES:
        raise ValueError("measure is one of: " + ", ".join(MEASURES) + ".")
    if measure != "count":
        if not column:
            raise ValueError(f"measure {measure} needs column, the numeric column to aggregate.")
        if names[known(column)]["type"] == "VARCHAR":
            raise ValueError(f"{column} is text; {measure} needs a numeric column.")
    if measure in ("avg", "median", "min") and column in MONEY and not include_zero_pay and not any(re.match(rf"{column} > ?0", c) for c in conditions):
        raise ValueError(f"{column} is 0 when no pay was recorded. Add \"{column} > 0\" to where and run again. Only if the question asks to keep zero pay, pass include_zero_pay: true.")
    expression = MEASURES[measure].format(c=column)
    value_name = "rows" if measure == "count" else f"{measure}_{column}"

    con = connect()
    started = time.time()
    relation = con.table(table)
    for condition in conditions:
        relation = relation.filter(condition)
    select = ", ".join(groups + [f"{expression} AS {value_name}", "COUNT(*) AS rows_used"] if measure != "count" else groups + [f"{expression} AS {value_name}"])
    relation = relation.aggregate(select, ", ".join(groups)) if groups else relation.aggregate(select)
    if groups:
        relation = relation.order(f"{value_name} DESC NULLS LAST, " + ", ".join(groups))
    columns, rows = list(relation.columns), timed(con, relation.fetchall)
    extra = {"engine": "python-duckdb-relation", "table": table, "where": conditions, "groups_total": len(rows)}
    if measure == "count" and groups:
        index = columns.index(value_name)
        total = sum(row[index] or 0 for row in rows)
        columns.append("percent_of_total")
        rows = [list(row) + [round(100.0 * float(row[index] or 0) / float(total), 2) if total else None] for row in rows]
        extra["total"] = plain(total)
    code_labels = {g: names[g].get("codes") or EXTRA[g] for g in groups if names[g].get("codes") or g in EXTRA}
    if top:
        rows = rows[:top]
    return pack(columns, rows, started, output, code_labels=code_labels, **extra)
