#!/usr/bin/env bash
# Runs the local agent N times over the test questions, one folder per repetition. Resumable.
#   bash bench/battery.sh <harness dir> <workspace dir> <arm: skill|noskill|skill-pt|noskill-open|noskill-open-pt> [reps=10]
# Close the harness web interface first: one model server per data folder.
# skill:   the labor-data skill is installed; each question is sent with /skill:labor-data.
# skill-pt: only the labor-data-pt skill is installed; the questions are bench/test-pt/questions.json,
#          each sent with /skill:labor-data-pt.
# noskill: the skill must NOT be installed; the question is sent bare, preceded by one sentence
#          saying where the parquet tables are (a copy of dataset/ inside the workspace).
set -u
here="$(cd "$(dirname "$0")/.." && pwd)"
harness="$1"; workspace="$2"; arm="$3"; reps="${4:-10}"
export RUN_TIMEOUT_S="${RUN_TIMEOUT_S:-300}"
questions="$here/bench/test/questions.json"
if [ "$arm" = noskill ]; then
  export QUESTION_PREFIX="The data tables are parquet files in the folder dataset/ of the workspace. "
fi
# noskill-open / noskill-open-pt: no skill, but the question says where the tables, the data
# dictionary and a Python with duckdb are, and the runner allows reads and shell commands that stay
# in the workspace (APPROVE_WORKSPACE, see eval/run_agent.mjs). Watch these runs.
if [ "$arm" = noskill-open ]; then
  export APPROVE_WORKSPACE=1
  export QUESTION_PREFIX="The data are in this workspace. Each table is a parquet file in the folder dataset/ (rais_jobs is a folder of parquet files). The data dictionary, with every table, every column and the meaning of every code, is the file dictionary.json. To compute, run Python with the duckdb package from the shell: py/Scripts/python.exe. Answer in at most three sentences followed by a markdown table. Question: "
fi
if [ "$arm" = noskill-open-pt ]; then
  export APPROVE_WORKSPACE=1
  export QUESTION_PREFIX="Os dados estão nesta área de trabalho. Cada tabela é um arquivo parquet na pasta dataset/ (rais_jobs é uma pasta de arquivos parquet). O dicionário de dados, com todas as tabelas, todas as colunas e o significado de todos os códigos, é o arquivo dicionario.json. Para calcular, rode pelo terminal o Python que tem o pacote duckdb: py/Scripts/python.exe. Responda em português, com no máximo três frases seguidas de uma tabela markdown. Pergunta: "
  questions="$here/bench/test-pt/questions.json"
fi
if [ "$arm" = skill-pt ]; then
  export QUESTION_PREFIX="/skill:labor-data-pt "
  questions="$here/bench/test-pt/questions.json"
fi
for rep in $(seq 1 "$reps"); do
  out="$here/out/battery/$arm/rep-$(printf %02d "$rep")"
  echo "== $arm rep $rep $(date +%H:%M:%S)"
  node "$here/eval/run_agent.mjs" "$harness" "$workspace" "$questions" "$out/events" || echo "runner exited with an error; continuing"
done
echo "== $arm finished $(date +%H:%M:%S)"
