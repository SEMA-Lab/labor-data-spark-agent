# labor-sql-bench (pilot): how it was built and how to run it again

A small benchmark that asks one thing: given a question in plain English about the public
Brazilian labor tables in `dataset/`, does a system run SQL that returns the right table?

It measures whether the system executes **the definition written in the question**. It does not
say whether that definition is the best one a labor economist would choose: nobody from the field
reviewed the questions. With 18 questions it supports counts and paired comparisons, not a ranking.

## Why it exists

The 41 questions in `eval/` have two problems as a test:

1. The skill was tuned while looking at them, so they are a development set.
2. Their reference answers were written by the same assistant that wrote the skill.

So the test questions and their reference here come from two hosted models that had no part in the
skill, and the skill is not changed after the questions exist.

| Role | Model | What it does |
|---|---|---|
| Question author, reference author | `kimi-k3` | Writes half of the questions; its most frequent result over 10 solutions is the reference of every question |
| Question author | `agnes-3.0-pro` | Writes the other half; solves every candidate once, for the selection in step 3 |
| Second annotator | `glm-5.4` | Solves every selected question 10 times without seeing the reference |
| Systems under test | Spark-X2.6-1.7B in SparkACEHarness, with and without the skill, and with the skill and the questions in Portuguese; any other system through `bench/tool.py` | Answer the questions |

Why three hosted models and not two: quotas. A first pilot (kept in `bench/test-v1-pilot/`) used
`glm-5.4` as the second model until its quota ran out; `agnes-3.0-pro` replaced it, wrote its
questions and solved each candidate once, and then ran out of quota itself at the start of the
ten-solution round (its file is `bench/test/authoring/solve-agnes-3.0-pro.json`). By then `glm-5.4`
answered again and did the ten solutions. With enough quota, one second model can do both jobs.
The pilot also taught five things that this version fixes; see "What the pilot taught".
We do not know which base model is behind `agnes-3.0-pro`, so we cannot claim it is independent of
the other models used here.

## The steps

Everything below runs from the repository root. `PY` is a Python with `duckdb` (the harness
runtime works: `~/.sparkaceharness/runtime/python/Scripts/python.exe`). Keys are read from the
environment: `DASHSCOPE_INTL_API_KEY` for `kimi-k3` and `glm-5.4`, `AGNES_API_KEY` for `agnes-3.0-pro`
(`PROVIDERS` at the top of `bench/reference.py` maps each model to its endpoint and key name).
Only the public column dictionary, question texts and aggregated results are sent to a provider.

### 1. Profile the data

```
$PY bench/reference.py profile
```

Writes `bench/profile.json`: for every coded column, the codes that really occur, the codes the
dictionary lists but the release never uses, and the columns that hold a single value. The
question authors receive it. Without it they wrote questions whose answer was zero in every row.

### 2. Write candidate questions, as three kinds of asker

```
$PY bench/reference.py questions --model kimi-k3 --prefix K
$PY bench/reference.py questions --model agnes-3.0-pro --prefix A
```

Each model is called three times, each time with a different system prompt from `bench/personas/`:
an **economist**, a **sociologist** and a **journalist**. Each call returns 4 candidates, so 24
candidates in all. The instructions (in `RULES` in the script) require:

- plain language, with no table, column or SQL names;
- the question text alone fixes one answer: which records count, that zero pay is left out of
  averages, what happens to "not identified" categories, the columns, the order, the tie-break and
  the number of rows. There is no separate note;
- a result of 2 to 30 rows, and no repetition of the 41 development questions.

Question ids say who asked: `K` or `A` for the author, then `E`, `S` or `J` for the persona.

### 3. Solve once and select

```
$PY bench/reference.py solve --model kimi-k3 --role author --reps 1
$PY bench/reference.py solve --model agnes-3.0-pro --role annotator --reps 1
$PY bench/reference.py select
```

Both models solve every candidate with the same three tools (list tables, read columns, run one
read-only `SELECT`) and must submit a final `SELECT`. They use the skill's guarded reader but none
of its hints or its guide. `select` keeps, for each author and persona, the first 3 candidates
where:

- the two models reached the same result;
- no measure is the same in every row;
- the result has 2 to 30 rows.

This gives `bench/test/questions.json`: 18 questions, id and text. It is the only thing a system
under test receives. `bench/test/authoring/selection.json` says why each candidate was kept or not.

### 4. Solve ten times and build the reference

```
$PY bench/reference.py solve --model kimi-k3 --role author --reps 10 --selected
$PY bench/reference.py solve --model glm-5.4 --role annotator --reps 10 --selected
$PY bench/reference.py build
```

`build` writes `bench/test/questions.jsonl`. For each question the reference is the result that
`kimi-k3` reached most often in its 10 solutions. The file also records how many of the 10
solutions of each model gave that result and how many distinct results each model produced: a
question on which a strong model does not agree with itself is a weak test item, and that is
visible in the file. Every solution (SQL, result, short answer, steps) is in
`bench/test/authoring/solve-author.json` and `solve-annotator.json`. Add `--retry` to a `solve`
command to run again only the solutions that ended in an error.

What this round gave (2026-12-22):

| | `kimi-k3` | `glm-5.4` |
|---|---|---|
| Solutions completed | 180 of 180 | 178 of 180 |
| Questions where all completed solutions gave the reference result | 17 of 18 | 15 of 18 |
| Questions where the most frequent result is the reference result | 18 of 18 | 17 of 18 |

The one disagreement is `KS2`. Its text asks to keep "not identified (code 9)" as its own row, and
no hire in this release has that code. `kimi-k3` returned six rows in 9 of 10 solutions; `glm-5.4`
returned a seventh, empty row in 7 of 8. The six rows with numbers are identical. The question is
kept and flagged (`modal_agreement: different`), and `bench/report.py` gives every total twice:
over the 18 questions and over the 17 where the two models agree.

"Same result" means: same number of rows and the same numbers, where a value may be a rounded
version of the other (up to 4 decimals), a share may be written as a fraction or as a percentage
(the questions do not fix the unit, and the skill's guide teaches percentages), and one side may
carry extra columns such as a label beside a code. Text columns are not compared. The rule is `verdict` in `bench/reference.py`.

### 5. Run the local agent, ten times per question, with and without the skill

Close the harness web interface first: there is one model server per harness data folder.

```
bash bench/battery.sh <harness dir> <clean workspace> skill 10
# remove the skill from ~/.sparkaceharness/skills, copy dataset/ into a second workspace, then:
bash bench/battery.sh <harness dir> <workspace with dataset/> noskill 10
```

- `skill`: the `labor-data` skill is installed and each question is sent as `/skill:labor-data <question>`.
- `noskill`: the skill is not installed. The question is sent with one sentence in front of it,
  "The data tables are parquet files in the folder dataset/ of the workspace." The bare harness
  reads CSV and Excel, not parquet, so this arm shows what the model does without the tools.
- One new conversation per question and repetition, 300 seconds each, every engine event logged
  under `out/battery/<arm>/rep-NN/events/`. The battery can be interrupted and started again.
- The `noskill` arm was stopped after 115 of the 180 runs (6 or 7 per question). All 115 ended at
  the 300-second limit without one query: the model asks for the shell and for file reads, each
  request is denied, and the harness's own table reader does not open parquet. What the harness
  lets through without asking still ran: `ls`, `pwd`, `cat` and `wc` (211 calls) and its own
  `write` tool (44 small scripts and notes), all inside the workspace. The arm
  is recorded as timed out. It measures "the bare harness with approvals denied", not what the
  model knows about SQL.
- The runner denies every approval the harness asks for (shell commands, file writes). The skill's
  reading tools need none. In earlier runs the runner approved everything and the 1.7B model used
  the shell to look around the machine when it was stuck; do not run it unattended that way.

### 6. Run another system

`bench/tool.py` gives the skill's three reading tools on the command line and logs each call:

```
$PY bench/tool.py out/<system>/<ID>.calls.jsonl tables
$PY bench/tool.py out/<system>/<ID>.calls.jsonl columns <table>
$PY bench/tool.py out/<system>/<ID>.calls.jsonl query "<one SELECT>"
```

The system reads `skill/labor-data/SKILL.md` and the question, calls the tools, and writes its
answer to `out/<system>/<ID>.answer.md`. This is how the hosted comparison system was run.

### 7. Score

```
$PY bench/score.py bench/test/questions.jsonl harness out/battery/skill/rep-01/events out/battery/skill/rep-01/score.json
$PY bench/score.py bench/test/questions.jsonl calls   out/<system> out/<system>/score.json
$PY bench/report.py                                  # all repetitions of the arms, per question
$PY bench/pack_runs.py out/battery runs/<date>-battery out/<system>   # archives for runs/, user name removed
```

The scorer does not read numbers out of prose. It takes every `SELECT` the system ran, runs it
again, and compares the result with the reference by the same rule as step 4.

| Measure | Meaning |
|---|---|
| `final_match` | The last successful query of the run returns the reference result |
| `any_match` | Some query of the run returns it |
| `reported` | Share of the reference numbers (first 3 rows) that appear in the written answer |
| `in_format` | At most three sentences outside the table, a markdown table, no lists or headings |

### 8. The same battery in Portuguese

The questions are about Brazilian data and the people who would ask them write Portuguese. This
step compares the local model with itself: same model, same tables, same tools, same reference
numbers, and only the language of everything the model reads and writes changes.

| | English arm (`skill`) | Portuguese arm (`skill-pt`) |
|---|---|---|
| Skill | `skill/labor-data/` | `skill/labor-data-pt/` |
| Questions | `bench/test/questions.json` | `bench/test-pt/questions.json` |
| Reference | `bench/test/questions.jsonl` | `bench/test-pt/questions.jsonl` (same SQL and result) |

What was translated, by the assistant that wrote the skill (Claude) and not by the question
authors:

- the skill guide (`SKILL.md`), the tool descriptions and parameter descriptions
  (`operations.json`), every message, note and refusal the script returns (`scripts/labor.py`),
  and the dictionary: table notes, column meanings and code labels
  (`reference/dictionary.json`; the 414 pairs are in `reference/en-pt.json`);
- the 18 questions and their reference answers (`bench/test-pt/translation.json`).

What was not translated, on purpose: table and column names (the data files are the same), the
tool names apart from the `_pt` in the skill id, the SQL patterns, and the number format of the
result table. The hosted models were not called again: the reference result of a question is a
table of numbers and does not depend on the language.

```
# only labor-data-pt in ~/.sparkaceharness/skills, with its data_dir.txt, then:
bash bench/battery.sh <harness dir> <clean workspace> skill-pt 10
$PY bench/report.py
```

Each question is sent as `/skill:labor-data-pt <question>`. Only one of the two skills is installed
during an arm, so the model never sees both sets of tools. There is no Portuguese arm without the
skill. The scorer is the same: it runs again the `SELECT`s the model ran and compares numbers, so
translated labels in a result do not matter (text columns are not compared).

### 9. Without the skill, a fairer try

The `noskill` arm of step 5 gives the model no way to open the tables. This arm gives it what a
careful user would: the question says where the parquet files are, where the data dictionary is,
and which Python has `duckdb`, and the runner lets the model use the shell inside the workspace.

```
# no labor skill installed; a workspace holding dataset/, dictionary.json and py/ (a venv with duckdb)
bash bench/battery.sh <harness dir> <workspace> noskill-open 1
# a second workspace with dicionario.json instead (the Portuguese dictionary)
bash bench/battery.sh <harness dir> <workspace pt> noskill-open-pt 1
$PY bench/score_open.py bench/test/questions.jsonl out/battery/noskill-open/rep-02/events out/battery/score-noskill-open.json
```

- The dictionary is the skill's `reference/dictionary.json`: tables, columns, meaning of each code.
  The model gets none of the skill's guide, rules, SQL patterns or guards.
- `APPROVE_WORKSPACE` in `eval/run_agent.mjs` allows a file read inside the workspace and a shell
  command that names no place outside it, no network or install program, and nothing that writes
  or deletes; a Python script the model wrote is read and held to the same rules. Everything else
  is denied, and each decision is logged with its reason in the run file (`approvals`). It is a
  filter on the text of a command, not a sandbox: we watched these runs and read the decisions.
- To run the two languages side by side we gave the second one its own harness data folder
  (`SPARKACEHARNESS_HOME`), so two model servers shared the GPU. Each run is somewhat slower that
  way, which counts against the model at the 300-second limit.
- There is no tool call holding one `SELECT` here, so `bench/score_open.py` looks for the numbers
  of the reference result in the written answer and in the output of each shell command.
- The archives of these two arms in `runs/` are reduced (see `bench/pack_runs.py`): they keep each
  request and its decision, the outcome and the answer, not the output of the commands, because
  those outputs list folders of the machine.
- The first pass (`rep-01`) is kept but does not count: the filter refused 69 commands per language
  that were inside the workspace, written the Git Bash way (`/d/folder`). `rep-02` is the run
  with that corrected.

## Results (runs of 2026-12-22 and 2026-12-23)

Spark-X2.6-1.7B (Q4_K_M) in SparkACEHarness on one RTX 3090, skill 0.4.0, 300 seconds per run.
"Correct" is `final_match`: the last query of the run returns the reference result.

### One question rewritten by hand (`KS1`, 2026-12-23)

`KS1` is the one question whose text no longer comes from a model. `kimi-k3` wrote it with the
filter, the date and the codes spelled out ("active on December 31, 2025", "contract type 55",
"code 99"). The human author of this entry replaced it with a shorter text that leaves those to the
reader: "For jobs active on the reference date, report the total number of active job records, the
number under apprenticeship contracts, and the percentage that apprenticeships represent in each
age group. Include records with an unknown age group as a separate row. ..." Everything was then
run again for this question: 10 solutions by `kimi-k3` and 10 by `glm-5.4` (all 20 gave one result,
the same nine rows as before, with the share as a percentage), the local model 10 times in English
and 4 in Portuguese, the two tries without the skill, and Fable once.

| `KS1` | Original text | Simplified text |
|---|---|---|
| Local model, skill, English, correct runs of 10 | 10 | 5 |
| Local model, skill, Portuguese, correct runs of 4 | 4 | 3 |
| Local model, no skill, English and Portuguese | timed out | timed out |
| `glm-5.4`, solutions with the reference result, of 10 | 9 | 10 |
| `kimi-k3`, the same | 10 | 10 |
| Claude Fable 5.2, one run | correct | correct |

The hosted models were not affected; the local model lost half of its correct runs in English when
the text left more to work out. It found the date flag and the contract code in every run; the
five wrong runs went astray after that: two took the percentage over the wrong total (the share
of each band among all apprentices, or among all jobs), one counted every job as an apprentice,
and two ended on a query of overall totals instead of the table by age group. All tables below use
the simplified text. The original text is kept in `bench/test/questions.jsonl`
(`question_original`), its solutions in `bench/test/authoring/solve-KS1-original-question.json`
(`agnes-3.0-pro` was not run on the new text), and its runs in `runs/2026-12-23-battery/ks1-original-question.tar.gz`. It is one question
and one rewrite: it shows a direction, not a size.

### All systems side by side

| System | How it was run | Runs | Result equal to the reference | Questions always right / never right |
|---|---|---|---|---|
| Spark-X2.6-1.7B, local, skill, English | SparkACEHarness, 10 runs per question | 180 | 76 (42%) | 0 / 3 of 18 |
| Spark-X2.6-1.7B, local, skill, Portuguese | SparkACEHarness, 4 runs per question | 72 | 20 (28%) | 0 / 7 of 18 |
| Spark-X2.6-1.7B, local, no skill | paths and a filtered shell, 1 run per question and language | 36 | 0 | 0 / 18 of 18 |
| Claude Fable 5.2, hosted | the skill's guide and tools through `bench/tool.py`, 1 run per question | 18 | 17 (94%) | |
| `glm-5.4`, hosted | the skill's reader without its guide, 10 runs per question | 180 | 167 (93%; 2 runs gave no answer) | 15 / 0 of 18 |
| `kimi-k3`, hosted | the same, 10 runs per question | 180 | 179 | 17 / 0 of 18 |

The rows are not one ranking. `kimi-k3` wrote the reference (its most frequent result), so its
row only says that it agrees with itself in 179 of 180 solutions. `glm-5.4` and `kimi-k3` solved
without the skill's guide and were not asked for the answer format; Fable had the guide; the local
model ran through the harness under a 300-second limit. The hosted models are also many times
larger than a 1.7B model that runs on one consumer GPU. What the table supports: on these
questions the hosted models reach the reference result in nine runs out of ten or more, the local
model with the skill in fewer than half, and without the skill in none.

### With the skill, English and Portuguese

| | English, 10 repetitions | English, first 4 | Portuguese, 4 repetitions |
|---|---|---|---|
| Runs | 180 | 72 | 72 |
| Correct | 76 (42%) | 27 (38%) | 20 (28%) |
| Some query of the run correct | 84 | 29 | 27 |
| Answer in the asked format | 22 (12%) | 10 (14%) | 27 (38%) |
| Timed out | 1 | 0 | 3 |
| Median seconds per run | 46 | | 78 |
| Queries per run (mean), of which failed | 4.0, 1.2 | | 7.1, 2.2 |

Over the 17 questions where the two reference models agree: 72 of 170 in English, 20 of 68 in
Portuguese.

Per question, runs with the correct final query:

| Question | English (of 10) | English, first 4 | Portuguese (of 4) |
|---|---|---|---|
| AE1 | 3 | 0 | 0 |
| AE2 | 6 | 1 | 0 |
| AE3 | 9 | 3 | 3 |
| AS1 | 7 | 3 | 2 |
| AS2 | 4 | 1 | 0 |
| AS3 | 0 | 0 | 0 |
| AJ1 | 0 | 0 | 0 |
| AJ2 | 3 | 1 | 2 |
| AJ3 | 5 | 1 | 0 |
| KE1 | 3 | 3 | 1 |
| KE2 | 6 | 1 | 2 |
| KE3 | 2 | 1 | 2 |
| KS1 (simplified text) | 5 | 2 | 3 |
| KS2 | 4 | 3 | 0 |
| KS3 | 8 | 3 | 2 |
| KJ1 | 0 | 0 | 1 |
| KJ2 | 5 | 1 | 1 |
| KJ3 | 6 | 3 | 1 |

By persona, English: economist 29 of 60, sociologist 28 of 60, journalist 19 of 60. By question
author, English: `kimi-k3` 39 of 90, `agnes-3.0-pro` 37 of 90.

How to read it:

- The same model on the same question goes from 0 to 9 correct runs out of 10. One run per
  question would have told little; three questions were never answered correctly in English and
  none was answered correctly every time.
- In Portuguese the model was correct less often (20 against 27 in the same number of runs), took
  longer, and ran almost twice as many queries, with twice as many failing. Question by question,
  with 4 runs each, Portuguese is ahead in 5, behind in 8 and level in 5: the direction is
  consistent with the totals, the size of the gap is not established by 72 runs.
- In Portuguese the answer followed the asked format three times as often. We did not look for
  the cause.
- The format is the weak point in both languages: the model computes the right table more often
  than it writes the answer as asked.

The hosted comparison system (Claude Fable 5.2, one run per question through `bench/tool.py`,
English): correct in 17 of 18, format in 15 of 18. Its one miss is `KS3`, where it kept a 28th row
for establishments with no identified state.

### Without the skill

| | Every approval denied (step 5) | Paths given, filtered shell, English (step 9) | Same, Portuguese |
|---|---|---|---|
| Runs | 115 (stopped early) | 18 | 18 |
| Correct | 0 | 0 | 0 |
| Timed out at 300 s | 115 | 17 | 18 |
| Wrote an answer | 0 | 1 (wrong) | 0 |
| Shell and read requests allowed | none asked were allowed | 385 | 325 |
| Requests refused | all | 104 | 92 |

With the paths, the dictionary and a shell, the model does work on the data: it reads the
dictionary, opens the parquet files with `duckdb` and runs 5 to 37 commands per question. It does
not reach the aggregate query in five minutes. In 8 of the 36 runs at least a quarter of the
numbers of the reference result showed up in the output of some command (the best was 44%), and no
run turned that into an answer. What was refused: reads and commands
pointing outside the workspace (the user's home folder, the other workspace), output redirected
to a file, `pip`, and scripts that wrote or deleted files.

The filter had a hole, found when we read the 687 requests allowed in this pass before `KS1` was run again: it knew
`C:/...` and `/c/...` as places outside the workspace, but not a path that starts at the root
with another name. About 20 allowed commands named `/tmp`, `/d` or `/`: most only changed
directory to `/tmp` before running Python, and a few listed the temporary folder and the root of
the drive or searched the machine for a Python (`ls /tmp`, `ls /d`, `find / -name "python*"`).
All were read-only, nothing was written or deleted outside the workspace, and the model is local,
so nothing left the machine. The filter now refuses any path that starts at the root and any look
at the environment variables (`eval/run_agent.mjs`); the runs were not repeated, because a filter
that was too loose does not make the model's result worse. The lesson stands in "Limits": a text
filter is not a sandbox.

So on these 18 questions the skill is the difference between 0 and 42% for this model. The claim
is narrow: one model size, a 300-second limit, two servers sharing the GPU in the open arm, and
one run per question there.

## What the pilot taught

| What went wrong in the pilot | What changed |
|---|---|
| Two questions asked about codes that never occur in this release; every answer was zero and one model returned the zeros without noticing | Step 1 profiles the data, the authors receive it, and `select` drops results that are the same in every row |
| Part of the definition sat in a separate note. The reference models read it; the systems under test first did not | There is no note: the question text is the only text, for everyone |
| One model wrote column names into its questions, which gives the answer away | The instructions forbid table, column and SQL names |
| One question said two categories were "treated as ignored" without saying whether to drop them; both reference models dropped them, a tested system kept them | Each question must say what happens to ignored and not-identified categories |
| A model obtained the local data folder path from a tool result and used it in a query | Tool results and errors are passed through `hide` before they are sent |

## Limits

- No labor economist, sociologist or journalist wrote or reviewed the questions. The personas are
  system prompts; they shape the topic and the voice of a question, not its validity.
- Two models agreeing shows that a question has one natural reading for them, not that the reading
  is right. Both solved with the same engine over the same tables.
- 18 questions, one month of CAGED, one year of RAIS.
- Giving a 1.7B model a shell needs a real sandbox (a container or a throwaway machine). Our text
  filter refused 190 requests in the counted pass and still let about 20 read-only commands look
  outside the workspace. With every approval denied the harness itself still runs `ls`, `cat` and
  its `write` tool inside the workspace without asking.
- The Portuguese questions, skill and reference answers are translations by one assistant, not
  reviewed by a second reader. A difference between the two arms may come from the translation
  (a term chosen, a longer sentence) and not only from the language. Column names stay in English
  in both arms, so the Portuguese arm mixes two languages.
- The assistant that wrote the skill and its guide is one of the systems compared. It did not write
  the test questions or their reference.
- The tested systems get the skill's guide and guarded tool; the reference models get the same
  reader without the guide or hints. A question that the guide's rules push toward a different
  answer than its text asks for would count against the tested system.
