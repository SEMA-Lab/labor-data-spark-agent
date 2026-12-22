# -*- coding: utf-8 -*-
"""Builds the typed, English-named parquet tables the labor-data skill reads, from the public
microdata files of the Brazilian Ministry of Labor (MTE): RAIS 2025 and Novo CAGED 2026-10.

Input: the delimited text files extracted from the ministry's .7z archives (or parquet copies of them).
Columns are picked by their official header name, renamed, and cast to numbers; nothing else changes.
Row counts of each output are checked against the input.

  python build_dataset.py --out <dir> \\
      --rais-jobs "<dir>/RAIS_VINC_PUB_*.COMT" --rais-establishments "<dir>/RAIS_ESTAB_PUB.COMT" \\
      --caged-movements "<dir>/CAGEDMOV202610.txt" --caged-late "<dir>/CAGEDFOR202610.txt" \\
      --caged-deleted "<dir>/CAGEDEXC202610.txt"

Any table can be left out. A source given as several files (the seven regional RAIS job files) is
written as one parquet per file inside a folder named after the table, so no file passes 2 GB.
Needs: pip install duckdb
"""
import argparse
import glob as globbing
import json
import time
from pathlib import Path

import duckdb

I, D, T = "INTEGER", "DOUBLE", "VARCHAR"

JOBS = [  # source column, new name, type
    ("Ind Vínculo Ativo 31/12 - Código", "active_dec31", I), ("Sexo - Código", "sex_code", I),
    ("Raça Cor - Código", "race_code", I), ("Escolaridade Após 2005 - Código", "education_code", I),
    ("Idade", "age", I), ("Faixa Etária - Código", "age_band_code", I),
    ("Nacionalidade - Código", "nationality_code", I), ("Ind Portador Defic - Código", "disability_flag", I),
    ("Tipo Deficiência - Código", "disability_type_code", I), ("CBO 2002 Ocupação - Código", "occupation_code", T),
    ("CNAE 2.0 Classe - Código", "cnae_class", T), ("CNAE 2.0 Subclasse - Codigo", "cnae_subclass", T),
    ("IBGE Subsetor - Código", "ibge_subsector_code", I), ("Natureza Jurídica - Código", "legal_form_code", I),
    ("Tamanho Estabelecimento - Código", "establishment_size_code", I),
    ("Tipo Estabelecimento - Código", "establishment_type_code", I),
    ("Ind Estabelecimento Participante SIMPLES - Código", "simples_flag", I),
    ("Município - Código", "municipality_code", I), ("Município Trab - Código", "worker_municipality_code", I),
    ("Tipo Vínculo - Código", "contract_type_code", I), ("Tipo Admissão Trabalhador - Código", "hire_type_code", I),
    ("Mês Admissão - Código", "hire_month", I), ("Mês Desligamento - Código", "separation_month", I),
    ("Motivo Desligamento - Código", "separation_reason_code", I), ("Qtd Hora Contr", "weekly_hours", I),
    ("Tempo Emprego", "tenure_months", D), ("Qtd Dias Afastamento", "leave_days", I),
    ("Causa Afastamento 1 - Código", "leave_reason_code", I), ("Vl Rem Média Nom", "avg_monthly_pay", D),
    ("Vl Rem Média (SM)", "avg_monthly_pay_mw", D), ("Vl Rem Dezembro Nom", "december_pay", D),
    ("Vl Rem Dezembro (SM)", "december_pay_mw", D), ("Faixa Rem Média (SM) - Código", "avg_pay_band_code", I),
    ("Faixa Rem Dez (SM) - Código", "december_pay_band_code", I), ("Faixa Hora Contrat - Código", "hours_band_code", I),
    ("Faixa Tempo Emprego - Código", "tenure_band_code", I), ("Ind Trabalho Intermitente - Código", "intermittent_flag", I),
    ("Ind Trabalho Parcial - Código", "part_time_flag", I), ("Categoria Trabalhador - Código", "worker_category_code", I),
]
ESTAB = [
    ("UF - Código", "state_code", I), ("Município - Código", "municipality_code", I),
    ("CNAE 2.0 Classe - Código", "cnae_class", T), ("CNAE 2.0 Subclasse - Codigo", "cnae_subclass", T),
    ("IBGE Subsetor - Código", "ibge_subsector_code", I), ("Natureza Jurídica - Código", "legal_form_code", I),
    ("Tamanho Estabelecimento - Código", "establishment_size_code", I),
    ("Tipo Estabelecimento - Código", "establishment_type_code", I), ("Qtd Vínculos Ativos", "active_jobs", I),
    ("Qtd Vínculos CLT", "clt_jobs", I), ("Qtd Vínculos Estatutários", "statutory_jobs", I),
    ("Ind Atividade Ano - Código", "active_in_year_flag", I), ("Ind RAIS Negativa - Código", "negative_rais_flag", I),
    ("Ind Estab Participante SIMPLES - Código", "simples_flag", I), ("Ind Estab Participante PAT - Código", "pat_flag", I),
    ("Ind CEI Vinculado - Código", "cei_linked_flag", I),
]
CAGED = [
    ("competênciamov", "reference_month", I), ("região", "region_code", I), ("uf", "state_code", I),
    ("município", "municipality_code", I), ("seção", "cnae_section", T), ("subclasse", "cnae_subclass", T),
    ("saldomovimentação", "net_change", I), ("cbo2002ocupação", "occupation_code", T), ("categoria", "worker_category_code", I),
    ("graudeinstrução", "education_code", I), ("idade", "age", I), ("horascontratuais", "weekly_hours", "DEC"),
    ("raçacor", "race_code", I), ("sexo", "sex_code", I), ("tipoempregador", "employer_type_code", I),
    ("tipoestabelecimento", "establishment_type_code", I), ("tipomovimentação", "movement_type_code", I),
    ("tipodedeficiência", "disability_type_code", I), ("indtrabintermitente", "intermittent_flag", I),
    ("indtrabparcial", "part_time_flag", I), ("salário", "wage", "DEC"), ("tamestabjan", "establishment_size_jan_code", I),
    ("indicadoraprendiz", "apprentice_flag", I), ("origemdainformação", "source_code", I),
    ("competênciadec", "declaration_month", I), ("indicadordeforadoprazo", "late_flag", I),
    ("unidadesaláriocódigo", "wage_unit_code", I), ("valorsaláriofixo", "fixed_wage", "DEC"),
]
DELETED = CAGED + [("competênciaexc", "deletion_month", I), ("indicadordeexclusão", "deletion_flag", I)]




def expr(src, name, kind):
    c = '"' + src + '"'
    if kind == T:
        return f"NULLIF(TRIM({c}), '') AS {name}"
    if kind == "DEC":   # Novo CAGED writes decimals with a comma
        return f"TRY_CAST(REPLACE(TRIM({c}), ',', '.') AS DOUBLE) AS {name}"
    return f"TRY_CAST(TRIM({c}) AS {kind}) AS {name}"


# table: (columns, derived columns, encoding of the ministry's text file)
TABLES = {
    "rais_jobs": (JOBS, ['TRY_CAST(substr(TRIM("Município - Código"), 1, 2) AS INTEGER) AS state_code'], "latin-1"),
    "rais_establishments": (ESTAB, [], "latin-1"),
    "caged_movements": (CAGED, [], "utf-8"),
    "caged_late": (CAGED, [], "utf-8"),
    "caged_deleted": (DELETED, [], "utf-8"),
}


def source(glob, encoding):
    path = glob.replace("\\", "/").replace("'", "''")
    if path.lower().endswith(".parquet"):
        return f"read_parquet('{path}')"
    # Everything as text: the casts above decide the types, not the sniffer.
    return f"read_csv('{path}', header=true, all_varchar=true, encoding='{encoding}')"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True)
    for table in TABLES:
        parser.add_argument("--" + table.replace("_", "-"), help="file or glob with the source of " + table)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET preserve_insertion_order=false")
    report = {}
    for table, (columns, derived, encoding) in TABLES.items():
        glob = getattr(args, table)
        if not glob:
            continue
        started = time.time()
        src = source(glob, encoding)
        have = {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()}
        missing = [c[0] for c in columns if c[0] not in have]
        if missing:
            raise SystemExit(f"{table}: the source has no column {missing}. Columns found: {sorted(have)}")
        select = ", ".join([expr(*c) for c in columns] + derived)
        files = sorted(globbing.glob(glob))
        if len(files) > 1:   # one parquet per source file, in a folder
            (out / table).mkdir(exist_ok=True)
            for file in files:
                part = (out / table / (Path(file).stem + ".parquet")).as_posix()
                con.execute(f"COPY (SELECT {select} FROM {source(file, encoding)}) TO '{part}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            target = (out / table).as_posix() + "/*.parquet"
        else:
            target = (out / (table + ".parquet")).as_posix()
            con.execute(f"COPY (SELECT {select} FROM {src}) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        rows = con.execute(f"SELECT COUNT(*) FROM read_parquet('{target}')").fetchone()[0]
        expected = con.execute(f"SELECT COUNT(*) FROM {src}").fetchone()[0]
        assert rows == expected, (table, rows, expected)
        report[table] = {"rows": rows, "columns": len(columns) + len(derived), "source_columns": {c[1]: c[0] for c in columns}}
        print(table, rows, "rows", round(time.time() - started), "s", flush=True)
    (out / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("DONE")


if __name__ == "__main__":
    main()
