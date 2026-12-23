# Labor questions on a local 1.7B agent

A SparkACEHarness skill that lets the local **Spark-X2.6-1.7B** model answer questions about the
Brazilian formal labor market from public microdata, plus the questions, reference answers, scripts
and run logs used to measure how well it does.

Everything runs on one machine. The model writes SQL; code runs it, checks it and formats the table.

Prepared as an entry for **HER Hack-Astron #10 | Spark × SparkACEHarness Local Agent Challenge**
([XHToken/spark-ace-harness#7](https://github.com/XHToken/spark-ace-harness/issues/7)).

- **Model**: `XHToken/Spark-X2.6-1.7B-GGUF`, file `Spark-X2.6-1.7B-Q4_K_M.gguf`, run by SparkACEHarness itself.
- **Harness**: [XHToken/spark-ace-harness](https://github.com/XHToken/spark-ace-harness), commit `45b8d5fa06f744e035667becd115bef1b1b212e1`.
- **Data**: public microdata of the Brazilian Ministry of Labor (MTE): RAIS 2025 and Novo CAGED October 2026, included in `dataset/` as parquet (Git LFS). No names, no identifiers.

## What you ask and what you get

```
/skill:labor-data What was the average hiring wage in the month, by sex?
```

The agent reads the column dictionary, writes one SQL query, and answers in at most three sentences
followed by the result table in markdown:

> I used `caged_movements` (October 2026), kept hires (`net_change = 1`) with `wage > 0`, and averaged
> the wage by sex. Men were hired at 2,667.11 reais on
> average and women at 2,343.46.
>
> | sex_code | sex | n | avg_wage |
> |---|---|---:|---:|
> | 1 | male | 1,184,287 | 2,667.11 |
> | 3 | female | 903,797 | 2,343.46 |

(The sentences above show the intended shape; the table is real tool output.)

Every answer comes from SQL. Python is used for one thing only: when you ask for a chart, the
`chart` tool runs the query, draws the picture and saves beside it a CSV with exactly the rows
that were drawn, and the agent publishes both files for download.

```
/skill:labor-data Draw a bar chart of the ten states with the most active jobs.
```

## Result of the first full measurement (2026-12-22)

41 questions, one new conversation per question, one run each, only the question text given to the agent.

| Measure | Result |
|---|---:|
| Reference numbers computed by a tool call and reported in the answer | 25 of 41 |
| At least one whole reference column computed | 34 of 41 |
| Used both paths (SQL and a Python cross-check, removed in skill 0.4.0) | 37 of 41 |
| Answer contains a markdown table | 40 of 41 |
| Answer has at most three sentences outside the table | 19 of 41 |
| Answer fully in the requested format | 17 of 41 |
| Numbers right and in the requested format | 10 of 41 |
| Median time per question | 33 s |
| Total time | 36 min |

Machine: Windows 11, NVIDIA RTX 3090 (Vulkan), all 29 layers on the GPU, about 100 to 120 tokens per
second. The server log reports `dspark=off`: DSpark acceleration was **not** active in this run.

Read these numbers with the limits below. They are a development measurement, not a benchmark claim.

### Where it failed

- **Format is the main weakness.** In 24 of 41 answers the model wrote text after the table, added a
  total row to the table, or used more than three sentences.
- **Real mistakes** (wrong filter or grouping): P17, P30, P32, P39. P46 did not finish in 300 seconds.
- **Missing row**: P13, P28, P34 dropped the "unknown state" row (code 99) out of 28.
- **Derived column not computed** (a ratio or a share): P19, P21, P29, P43.
- **Not the agent's fault**: P10 and P42. In that run their reference kept records with zero pay in
  the average, while the skill refuses that unless asked. P38 answered only the balance, which is
  what the question asks; the reference also lists hires and separations.
- **Questions changed after this run (version 2).** Zero pay means "no value recorded", and the first
  version treated it in two ways and said so only in a note the agent never sees. Now the nine pay
  questions (P03, P06, P10, P18, P19, P36, P40, P42, P44) say in their own text that zero pay is
  left out, and the references of P10 and P42 were recomputed that way (counts still keep every
  record). The run above was scored against version 1 and was not rescored.

### Limits of the measurement

- The score compares **numbers only**. It does not check that the label beside a number is right, nor
  that the sentences describe what was executed. Example: P09 counts as correct because every
  reference number is there, yet the answer's table carries a meaningless percentage column that the
  model computed wrongly.
- Questions, reference queries and reference answers were written with AI assistance and **have not
  been validated by a person yet**.
- **Not a blind test.** The skill was adjusted during four earlier partial runs on these same
  questions (see "What the code decides").
- One run per question: no measure of variation between repetitions.

## What the code decides

The model judges what to compute; code keeps it from going wrong in ways that were observed.

| Guard in `skill/labor-data/scripts/labor.py` | Why it exists |
|---|---|
| One `SELECT` only; DuckDB can read only the data folder and write nothing | The agent runs model-written SQL |
| A join between two data tables is refused; any query is stopped at 60 s | A model-written join on `state_code` multiplied rows and hung the agent for 7 minutes |
| Average or median of a pay column without `> 0` is refused (unless `include_zero_pay`) | Zero means "no value"; the model ignored a warning about it |
| Notes on the SQL: missing "active on December 31" filter, sex code of the wrong table, hires mixed with separations | Each is a silent way to get a plausible wrong number |
| The tool returns the table already in markdown, with the meaning of each code and the totals | The model mislabeled codes and invented a total when it had to build these itself |
| `chart` saves the picture together with a CSV of the rows it drew, and draws only 1 to 40 aggregated rows | A chart can always be checked against its numbers |

Up to skill 0.3.1 there was also `tabulate`, a second path in Python that repeated the calculation
to confirm the SQL. It was removed in 0.4.0: both paths run on the same engine over the same
tables, so they always agreed and the repetition only cost time and answer space.

One trap for skill authors: `describe` is a reserved operation name in the harness (it returns the
operation contract). An operation with that name is never called; ours is named `columns`.

The skill contains no reference query. `SKILL.md` teaches general patterns with placeholders.

## Reproduce

### 1. Harness and model

```sh
git clone https://github.com/XHToken/spark-ace-harness.git && cd spark-ace-harness
git checkout 45b8d5fa06f744e035667becd115bef1b1b212e1
pnpm install --frozen-lockfile
pnpm web
```

Needs Node.js 24.11+ and pnpm. In the web UI open **Settings → Models**, download
**Spark-X2.6-1.7B** and select it (pick your discrete GPU as the device if you have one).

The model file is not in this repository. To fetch it by hand instead:
<https://huggingface.co/XHToken/Spark-X2.6-1.7B-GGUF>, file `Spark-X2.6-1.7B-Q4_K_M.gguf`
(revision `547ea7e236a6021ff027eab8e393f1bc38b6de81`, 1,768,720,512 bytes, SHA-256
`7abd9859c10924be3c583945456fa9b25d0569484876105a7b7376f7938fffb7`), then import it in
**Settings → Models**.

### 2. Data

The data are in this repository, in `dataset/`, as parquet files tracked with Git LFS (2.1 GB):

```sh
git lfs install
git lfs pull
pip install duckdb
python eval/check_reference.py eval/questions.jsonl dataset
```

The last command re-runs the 41 reference queries and must end with "all reference results reproduced".

| Table | File | Rows |
|---|---|---:|
| `rais_jobs` | `dataset/rais_jobs/*.parquet` (one file per region) | 91,710,262 |
| `rais_establishments` | `dataset/rais_establishments.parquet` | 13,481,949 |
| `caged_movements` | `dataset/caged_movements.parquet` | 4,212,133 |
| `caged_late` | `dataset/caged_late.parquet` | 175,791 |
| `caged_deleted` | `dataset/caged_deleted.parquet` | 1,998 |

Any parquet reader works, for example polars:

```python
import polars as pl
pl.scan_parquet("dataset/rais_jobs/*.parquet").filter(pl.col("active_dec31") == 1).group_by("sex_code").len().collect()
```

**Where the data come from.** The tables were built on 2026-12-22 from the ministry's public
archives, downloaded that day from `ftp://ftp.mtps.gov.br/pdet/microdados/`:
`RAIS/2025/RAIS_VINC_PUB_<REGION>.7z` (7 files), `RAIS/2025/RAIS_ESTAB_PUB.7z` and
`NOVO CAGED/2026/202610/CAGEDMOV202610.7z`, `CAGEDFOR202610.7z`, `CAGEDEXC202610.7z`.
`provenance/source_archives.sha256` has the checksum of each archive and `dataset/SHA256SUMS` of each
parquet file. The build keeps every row and only selects columns by their official header, renames
them to English and casts them to numbers; `dataset/build_report.json` maps each column to its
original name. Columns of the public files that the skill does not use (neighborhood codes, monthly
pay columns and a few others) are not in the tables.

To rebuild from the source (optional; needs about 40 GB of free disk for the extracted text):

```sh
pip install duckdb py7zr
# download the archives listed above into provenance/raw/, then
python provenance/extract.py provenance/raw provenance/extracted
python provenance/build_dataset.py --out dataset \
  --rais-jobs "provenance/extracted/RAIS_VINC_PUB_*.COMT" --rais-establishments "provenance/extracted/RAIS_ESTAB_PUB.COMT" \
  --caged-movements "provenance/extracted/CAGEDMOV202610.txt" --caged-late "provenance/extracted/CAGEDFOR202610.txt" \
  --caged-deleted "provenance/extracted/CAGEDEXC202610.txt"
```

### 3. Skill

Copy `skill/labor-data` to the harness user skills folder and tell it where the data is:

```sh
cp -r skill/labor-data ~/.sparkaceharness/skills/labor-data
echo "$(pwd)/dataset" > ~/.sparkaceharness/skills/labor-data/data_dir.txt
```

On Windows the folder is `%USERPROFILE%\.sparkaceharness\skills\labor-data`. Instead of
`data_dir.txt` (one line: the absolute path of `dataset`) you can set the environment variable `LABOR_DATA_DIR`. The skill uses the Python
runtime the harness installs (it already has DuckDB).

Now ask in the web UI, starting the message with `/skill:labor-data`.

### 4. Measure

```sh
node eval/run_agent.mjs <path to spark-ace-harness> <empty workspace folder> eval/questions.json out/events
python eval/score_runs.py eval/questions.jsonl out/events out/score.json
```

`run_agent.mjs` drives the harness engine without the UI: one conversation per question, every
engine event saved (tool calls, inputs, outputs, text). Close the web UI first: the harness keeps a
single model server per data folder, and a second engine replaces it.

## What is in this repository

| Path | What |
|---|---|
| `skill/labor-data/SKILL.md` | The guide the model reads: tables, steps, answer format, rules, SQL patterns |
| `skill/labor-data/operations.json` | The four tools: `tables`, `columns`, `query`, `chart` |
| `skill/labor-data/scripts/labor.py` | The tools and their guards |
| `skill/labor-data/reference/dictionary.json` | Tables, columns and code lists in English (made by `scripts/make_dictionary.py`) |
| `skill/labor-data-pt/` | The same skill with every text the model reads in Portuguese (guide, tool descriptions, messages, dictionary); `reference/en-pt.json` holds the translated pairs |
| `dataset/` | The data tables in parquet (Git LFS), checksums and build report |
| `provenance/extract.py`, `provenance/build_dataset.py`, `provenance/source_archives.sha256` | How the tables were built from the ministry's archives, and the archives' checksums |
| `eval/questions.jsonl` | 41 questions with reference SQL, result table, markdown table and reference answer |
| `eval/questions.json` | The same questions, id and text only: the only thing the agent receives |
| `eval/run_agent.mjs`, `eval/score_runs.py`, `eval/check_reference.py` | Run, score, verify the reference |
| `bench/test/questions.jsonl` | 18 out-of-sample questions: reference by `kimi-k3`, agreement with `glm-5.4` (see below) |
| `bench/reference.py`, `bench/test/authoring/` | How those questions and references were made, with the raw model replies |
| `bench/README.md` | The guide to reproduce the out-of-sample benchmark, with its results and limits |
| `bench/test-pt/` | The 18 questions and reference answers in Portuguese (same SQL and result) |
| `bench/battery.sh`, `bench/score.py`, `bench/score_open.py`, `bench/report.py`, `bench/tool.py` | Run the battery, score it, report it; run another system on the same tools |
| `runs/2026-12-23-battery/` | Engine events of every battery run (one archive per arm), `report.json` and the scores |
| `runs/2026-12-22-skill-0.3.0/` | All engine events of the 41 runs and `score.json` |

Question ids keep the numbering of a larger working list, so some numbers are skipped.

## Out-of-sample questions

The skill was tuned while looking at the 41 questions in `eval/`, and their reference was written
by the same assistant that wrote the skill. `bench/` is a small answer to both problems, and
`bench/README.md` is the guide to reproduce it step by step:

- 18 new questions, written by two hosted models that had no part in the skill (`kimi-k3` and
  `agnes-3.0-pro`, 9 each), each asked to write as an economist, a sociologist and a journalist
  (system prompts in `bench/personas/`). The question text is the only text a system receives.
  One of the 18 (`KS1`) was later shortened by hand; the guide shows it before and after.
- The reference of each question is the result `kimi-k3` reached most often in 10 solutions.
  `glm-5.4` solved each question 10 times without seeing it. Their most frequent results are the
  same in 17 of 18; the one difference (`KS2`) is an empty row for a code that does not occur.
- The local agent answers each question 10 times with the skill. It was also run without the
  skill, and with the skill and the questions translated to Portuguese, to compare the model with
  itself.

Spark-X2.6-1.7B, runs with the final query equal to the reference result:

| Arm | Runs | Correct | Answer in the asked format |
|---|---|---|---|
| Skill, English | 180 | 76 (42%) | 22 (12%) |
| Skill, English, first 4 repetitions | 72 | 27 (38%) | 10 (14%) |
| Skill and questions in Portuguese | 72 | 20 (28%) | 27 (38%) |
| No skill, every approval denied (stopped early) | 115 | 0, all timed out | 0 |
| No skill; question gives the paths of the tables, the dictionary and a Python with duckdb; shell allowed inside the workspace | 18 | 0, 17 timed out | 0 |
| The same in Portuguese | 18 | 0, all timed out | 0 |

The same questions on the hosted models, for scale (they are not one ranking: see the notes
under the table in `bench/README.md`):

| System | Runs | Result equal to the reference |
|---|---|---|
| Claude Fable 5.2, with the skill's guide and tools | 18 | 17 (94%) |
| `glm-5.4`, second annotator, without the guide | 180 | 167 (93%) |
| `kimi-k3`, author of the reference | 180 | 179 |

Per question the English arm goes from 0 to 9 correct runs out of 10, so one run per question
would say little. One question (`KS1`) was rewritten by hand in a shorter form that does not spell
out the date and the codes: the hosted models still solved it every time, the local model went
from 10 correct runs of 10 to 5. The hosted comparison system (Claude Fable 5.2, one run, same tools) was correct
in 17 of 18. Tables per question, the steps and the limits are in `bench/README.md`.

What this does not give: no labor economist, sociologist or journalist reviewed the questions; two
models agreeing shows that a question has one reading for them, not that it is the right thing to
ask; 18 questions allow counts and a paired comparison, not a ranking. A first pilot with 20
questions is kept in `bench/test-v1-pilot/`.

## Notes on the data

- The dictionary was written from the ministry's public layouts (RAIS 2023 to 2025, Novo CAGED).
  Every code value present in the data was checked against it; values the layouts do not list are
  shown as "other or unknown code".
- Occupation titles in the reference answers are plain translations; the CBO 2002 has no official
  English titles.
- The run in `runs/2026-12-22-skill-0.3.0/` read an earlier build of the same tables (one file for `rais_jobs`, skill 0.3.0). The tables in `dataset/` were rebuilt afterwards from freshly downloaded archives; the 41 reference queries give identical results on them. Skill 0.3.1 differs from 0.3.0 only in reading `rais_jobs` from a folder of files.
- Results describe formal jobs only. RAIS is a year (2025) and CAGED is one month (October 2026).

## AI assistance

The skill, the scripts, the questions, the reference queries and answers, and this README were
written with the help of Claude (Anthropic), directed and reviewed by the author. The answers in
`runs/` were produced only by the local Spark-X2.6-1.7B model through SparkACEHarness; no hosted
model is called at run time.

The out-of-sample questions in `bench/test/` and their reference were produced on 2026-12-22 by
hosted models that had no part in writing the skill: `kimi-k3` and `agnes-3.0-pro` wrote the
questions, `kimi-k3` wrote the reference and `glm-5.4` solved the questions independently. They
received only the public column dictionary, question texts and aggregated results. The Portuguese
versions of the skill, the questions and the reference answers are translations by Claude.

## License

Code and documentation: Apache License 2.0, the same license as SparkACEHarness (see `LICENSE`).
The tables in `dataset/` are derived from public microdata published by the Brazilian Ministry of
Labor (MTE), which remains the source to cite for the data.
