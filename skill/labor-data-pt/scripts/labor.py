# -*- coding: utf-8 -*-
"""labor-data-pt skill (Portuguese clone of labor-data; only the texts the model reads differ): read-only questions over the public labor parquet tables.

  query -> one SQL SELECT written by the model, run by DuckDB. Every answer comes from here.
  chart -> only when a chart is asked: runs the SELECT, draws the picture in Python (Pillow) and
           saves beside it a CSV with exactly the rows that were drawn.
"""
import csv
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
EXTRA = {"state_code": {str(r[0]): f"{r[1]} {r[2]}" for r in DICTIONARY["lookups"]["states"]} | {"99": "desconhecida"}}


def timed(con, run):
    """Runs a query with a time limit: a join that multiplies rows must stop, not hang the agent."""
    timer = threading.Timer(SECONDS, con.interrupt)
    timer.start()
    try:
        return run()
    except duckdb.InterruptException:
        raise ValueError(f"A consulta rodou por mais de {SECONDS} segundos e foi interrompida. Provavelmente junta ou varre demais. Use uma tabela de dados, filtre-a e agregue com GROUP BY.") from None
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
        raise FileNotFoundError("Pasta dos dados de trabalho não encontrada: " + str(path) + ". Monte-a com build_dataset.py e escreva o caminho em data_dir.txt.")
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
                cells.append(code_labels[name].get(str(row[index]), "código outro ou desconhecido"))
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
    result["answer_format"] = "Escreva no máximo 3 frases (como chegou ao resultado, depois a resposta), depois esta tabela, e pare. Use apenas números mostrados aqui."
    if len(rows) > INLINE_ROWS:
        result["note"] = f"table_markdown mostra as primeiras {INLINE_ROWS} de {len(rows)} linhas. Acrescente ORDER BY e LIMIT, ou passe output para salvar todas as linhas."
    if output is not None:
        result["sheets"] = [{"name": "result", "headers": columns, "rows": rows}]
    return result


def hint(error, sql):
    """The fix a small model needs, next to the engine message."""
    text = str(error).split("\n\n")[0].strip()
    names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql))
    tips = []
    if "does not exist" in text and "Table" in text:
        tips.append("Tabelas: " + ", ".join(TABLES) + ".")
    if "not found in FROM clause" in text or "Referenced column" in text:
        used = [t for t in TABLES if t in names]
        for table in used[:2]:
            tips.append(f"Colunas de {table}: " + ", ".join(c["name"] for c in TABLES[table]["columns"]) + ".")
    if "GROUP BY" in text:
        tips.append("Toda coluna selecionada que não está dentro de COUNT/SUM/AVG tem de estar no GROUP BY.")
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
            "next": "Chame columns com o nome de uma tabela para ver suas colunas e códigos antes de escrever uma consulta."}


def columns(table, search=None):
    """Columns, types, meanings and code lists of one table. search keeps only matching columns."""
    if table not in TABLES:
        raise ValueError("Tabela desconhecida " + table + ". Tabelas: " + ", ".join(TABLES) + ".")
    info = TABLES[table]
    listed = info["columns"]
    if search:
        words = [w for w in re.split(r"[^a-z0-9à-ÿ]+", search.lower()) if len(w) > 1]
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
        notes.append("SELECT * devolve linhas brutas. Chame columns para nomes e códigos e depois agregue.")
    if "rais_jobs" in tables and "active_dec31" not in low:
        notes.append("Isto usa todo vínculo que existiu em 2025, inclusive os que terminaram. Se a pergunta é sobre empregos ou trabalhadores no fim do ano, acrescente active_dec31 = 1.")
    if tables & {"caged_movements", "caged_late", "caged_deleted"} and re.search(r"sex_code\s*=\s*2\b", low):
        notes.append("Nas tabelas do CAGED sex_code é 1 masculino e 3 feminino. Não existe 2.")
    if "rais_jobs" in tables and not tables & {"caged_movements", "caged_late", "caged_deleted"} and re.search(r"sex_code\s*=\s*3\b", low):
        notes.append("Em rais_jobs sex_code é 1 masculino e 2 feminino. Não existe 3.")
    if "caged_movements" in tables and re.search(r"(avg|median)\s*\(\s*(\w+\.)?wage\b", low) and "net_change" not in low:
        notes.append("Isto mistura admissões e desligamentos. Para salário de admissão acrescente net_change = 1.")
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
            out[name] = {code: found[0].get(code, "código outro ou desconhecido") for code in sorted(present, key=lambda v: (len(v), v)) if code != "None"}
    return out


def query(sql, output=None, include_zero_pay=False):
    """One read-only SELECT over the labor tables."""
    text = sql.strip().rstrip(";").strip()
    statements = duckdb.extract_statements(text)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Envie exatamente um comando SELECT (WITH ... SELECT pode). Nada mais é permitido.")
    low = text.lower()
    used = {t for t in TABLES if re.search(r"\b" + t + r"\b", low)}
    data_tables = sorted(t for t in used if t in BIG)
    if len(data_tables) > 1 and re.search(r"\bjoin\b", low) and not re.search(r"\bgroup\s+by\b.*\bjoin\b", low, re.S):
        raise ValueError("Não junte " + " e ".join(data_tables) + ": as tabelas de dados não têm chave em comum, então a junção multiplica linhas. "
                         "Cada tabela já tem suas próprias colunas state_code, municipality_code e de atividade. Use uma tabela de dados; junte apenas states ou cnae_sections para nomes.")
    missing = [] if include_zero_pay else zero_pay(re.sub(r"\s+", " ", low))
    if missing:
        raise ValueError(f"{missing[0]} é 0 quando não há remuneração registrada, então a média ou a mediana ficaria baixa demais. Acrescente {missing[0]} > 0 ao WHERE e rode de novo. "
                         "Somente se a pergunta pedir para manter remuneração zero, passe include_zero_pay: true.")
    con = connect()
    started = time.time()
    try:
        cursor = timed(con, lambda: con.execute(text))
        columns = [d[0] for d in cursor.description]
        rows = timed(con, lambda: cursor.fetchmany(MAX_ROWS + 1))
    except duckdb.Error as error:
        raise hint(error, text) from None
    if len(rows) > MAX_ROWS:
        raise ValueError(f"O resultado tem mais de {MAX_ROWS} linhas. Agregue com GROUP BY, ou acrescente ORDER BY e LIMIT.")
    extra = {"engine": "duckdb-sql", "sql": text}
    code_labels, notes = labels(used, columns, rows), review(text, used)
    if notes:
        extra["notes"] = notes
    return pack(columns, rows, started, output, code_labels=code_labels, **extra)


PALETTE = ["#2f6db3", "#d9822b", "#4b9b6e"]


def chart(sql, image, data, kind="bar", title=None, include_zero_pay=False):
    """A chart of one SELECT: the first column names each mark, the computed number columns are the series."""
    from PIL import Image, ImageDraw, ImageFont
    result = query(sql, output=data, include_zero_pay=include_zero_pay)
    columns, rows = result["columns"], result["sheets"][0]["rows"]
    if not 1 <= len(rows) <= 40:
        raise ValueError(f"Um gráfico precisa de 1 a 40 linhas e este resultado tem {len(rows)}. Agregue mais, ou acrescente ORDER BY e LIMIT.")
    series = [i for i, name in enumerate(columns) if i > 0 and not re.search(r"_(code|flag|month)$", name)
              and all(isinstance(r[i], (int, float)) and not isinstance(r[i], bool) for r in rows)][:3]
    if not series:
        raise ValueError("Nada a desenhar: depois da primeira coluna o SELECT tem de devolver pelo menos uma coluna numérica calculada (uma contagem, uma soma, uma média).")
    used = {t for t in TABLES if re.search(r"\b" + t + r"\b", sql.lower())}
    code_labels = labels(used, columns, rows)
    meaning = code_labels.get(columns[0], {})
    names = [str(r[0]) + (" " + meaning[str(r[0])] if str(r[0]) in meaning else "") for r in rows]
    # The CSV holds exactly the rows of the picture, with the meaning of each code beside it.
    header, body = [], []
    for index, name in enumerate(columns):
        header.append(name)
        if name in code_labels:
            header.append(name + "_meaning")
    for row in rows:
        line = []
        for index, name in enumerate(columns):
            line.append(row[index])
            if name in code_labels:
                line.append(code_labels[name].get(str(row[index]), "código outro ou desconhecido"))
        body.append(line)
    Path(data).parent.mkdir(parents=True, exist_ok=True)
    with open(data, "w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows([header] + body)

    font, small, big = ImageFont.load_default(15), ImageFont.load_default(13), ImageFont.load_default(19)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    width_of = lambda text, f: probe.textlength(text, font=f)
    values = [float(r[i]) for r in rows for i in series]
    low, high = min(0.0, min(values)), max(0.0, max(values))
    span = (high - low) or 1.0
    show = lambda v: cell("value", float(v) if isinstance(v, float) else v)
    top = 70 + 24 * (len(series) > 1)
    if kind == "line":
        width, height, left, right, bottom = 1100, 560, 100, 60, 70
        picture = Image.new("RGB", (width, height), "white"); draw = ImageDraw.Draw(picture)
        plot_w, plot_h = width - left - right, height - top - bottom
        y_of = lambda v: top + plot_h - (v - low) / span * plot_h
        x_of = lambda n: left + (plot_w * n / (len(rows) - 1) if len(rows) > 1 else plot_w / 2)
        # Round steps on the value axis: 1, 2 or 5 times a power of ten.
        raw = span / 5
        power = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 10 ** -len(str(int(1 / raw)))
        unit = next(m * power for m in (1, 2, 5, 10) if m * power >= raw)
        high = low + unit * -(-span // unit)
        span = high - low
        for step in range(int(round(span / unit)) + 1):
            v = low + unit * step
            draw.line([(left, y_of(v)), (width - right, y_of(v))], fill="#dddddd")
            draw.text((left - 8 - width_of(show(round(v, 2)), small), y_of(v) - 8), show(round(v, 2)), fill="#444444", font=small)
        for k, i in enumerate(series):
            points = [(x_of(n), y_of(float(r[i]))) for n, r in enumerate(rows)]
            if len(points) > 1:
                draw.line(points, fill=PALETTE[k], width=3)
            for x, y in points:
                draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=PALETTE[k])
        for n, name in enumerate(names):
            text = name if len(name) <= 18 else name[:17] + "…"
            x = min(max(4, x_of(n) - width_of(text, small) / 2), width - 4 - width_of(text, small))
            draw.text((x, top + plot_h + 10 + 16 * (n % 2)), text, fill="#222222", font=small)
    else:
        bar, gap = 18, 12
        group = bar * len(series) + gap
        label_w = int(min(360, max(width_of(n, font) for n in names))) + 20
        value_w = int(max(width_of(show(v), small) for r in rows for v in [r[i] for i in series])) + 16
        width, left, bottom = 1100, label_w, 30
        height = top + group * len(rows) + bottom
        picture = Image.new("RGB", (width, height), "white"); draw = ImageDraw.Draw(picture)
        plot_w = width - left - value_w - 20
        x_of = lambda v: left + (v - low) / span * plot_w
        for n, (name, row) in enumerate(zip(names, rows)):
            y = top + n * group
            while width_of(name, font) > label_w - 14:
                name = name[:-2] + "…"
            draw.text((left - 10 - width_of(name, font), y + (group - gap) / 2 - 9), name, fill="#222222", font=font)
            for k, i in enumerate(series):
                v = float(row[i])
                x0, x1 = sorted((x_of(0.0), x_of(v)))
                draw.rectangle([x0, y + k * bar, max(x1, x0 + 1), y + (k + 1) * bar - 2], fill=PALETTE[k])
                draw.text((x1 + 6, y + k * bar), show(row[i]), fill="#444444", font=small)
        draw.line([(x_of(0.0), top - 4), (x_of(0.0), height - bottom + 4)], fill="#888888")
    draw.text((20, 16), title or (", ".join(columns[i] for i in series) + " por " + columns[0]), fill="#111111", font=big)
    if len(series) > 1:
        x = 20
        for k, i in enumerate(series):
            draw.rectangle([x, 50, x + 14, 64], fill=PALETTE[k])
            draw.text((x + 20, 48), columns[i], fill="#222222", font=small)
            x += 40 + int(width_of(columns[i], small))
    Path(image).parent.mkdir(parents=True, exist_ok=True)
    picture.save(image, "PNG")
    out = {key: result[key] for key in ("columns", "row_count", "elapsed_seconds", "engine", "sql", "notes", "table_markdown", "totals") if key in result}
    out.update(chart=Path(image).as_posix(), csv=Path(data).as_posix(), kind=kind, series=[columns[i] for i in series],
               answer_format="Publique os dois arquivos com artifact. Depois escreva no máximo 3 frases: como os números foram calculados, o que o gráfico mostra e que o CSV tem os dados por trás dele.")
    return out
