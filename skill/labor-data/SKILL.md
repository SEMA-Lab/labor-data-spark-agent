---
name: labor-data
display_name: Brazilian Labor Market Data
description: "Answer questions about jobs, workers, pay, establishments, hires and separations in Brazil from public RAIS and CAGED microdata with SQL, and draw a chart with its data file when asked."
version: 0.4.0
metadata:
  sparkaceharness-executor: operations.json
  sparkaceharness-route-words: "rais caged"
  sparkaceharness-route-english-words: "labor labour jobs job employment workers worker wage wages pay salary hires hire separations establishments employers rais caged workforce"
---

# Brazilian Labor Market Data

Answer with numbers computed by the tools. Never answer from memory and never invent a number.

## Tables

| table | one row is | period |
|---|---|---|
| `rais_jobs` | one job of one worker in one establishment | year 2025 |
| `rais_establishments` | one establishment | year 2025 |
| `caged_movements` | one hire or one separation | October 2026 |
| `caged_late` | one movement declared late | declared October 2026 |
| `caged_deleted` | one deleted movement | deleted October 2026 |
| `states` | one state: `state_code`, `state_abbr`, `state_name`, `region_name` | lookup |
| `cnae_sections` | one activity section: `cnae_section`, `section_name` | lookup |

Stock of jobs, worker profile, yearly pay: `rais_jobs`. Count of workplaces: `rais_establishments`. Hires, separations, net balance, hiring wage of the month: `caged_movements`.

## Steps

1. Pick the table. If unsure, call `skills_op_labor_data_tables({})`. The tools are already loaded: call them directly.
2. Read the columns and codes: `skills_op_labor_data_columns({"table":"<table>"})`. Add `"search":"<words>"` to see fewer columns. Do this before the first query on a table. Column names and code numbers must come from this result, not from guessing.
3. Compute with SQL: `skills_op_labor_data_query({"sql":"<one SELECT>"})`. The result is in `table_markdown`, with the meaning of each code beside it. If the result has `notes`, read them: they point to a likely mistake. Fix the SQL and run again unless the question really asks for it.
4. Write the answer. One query that answers the question is enough: do not run it a second time to confirm.
5. Only if the user asks for a chart, graph or plot, follow "Charts" below.

## Answer format

The answer is in English. It has two parts in this order, and nothing else:

1. First, at most three sentences. Say how you got the answer (table and period, filters, calculation), then the answer itself with its key numbers.
2. Last, the result table: copy `table_markdown` from the final query result exactly, every row and every digit.

Stop after the table. No text after it, no headings, no bullet lists, no notes.
Use only numbers that a tool returned. For a total, use `totals` from the result; never add or divide numbers yourself. If you need one more number, run one more query.

Example of the shape (placeholders, not real data):

```
I used <table> (<period>), kept <filter>, and counted rows by <group>. <Group A> has the most with <n>, and <group B> the fewest with <m>, out of <total>.

| <group> | <label> | n |
|---|---|---:|
| <code> | <meaning> | <n> |
```

## Rules that change the number

- Use one data table per query. Never join two data tables (`rais_jobs`, `rais_establishments`, `caged_*`): they share no key. Every data table already has its own `state_code`, `municipality_code` and activity columns, so "by state of the establishment" is just `GROUP BY state_code` on `rais_jobs`.
- State names and code meanings are added to `table_markdown` automatically. A join with `states` is needed only to group by `region_name`.
- Codes are numbers and differ by table. Example: female is `sex_code = 2` in `rais_jobs` but `sex_code = 3` in `caged_movements`. Always check with columns.
- `rais_jobs` holds every job that existed in the year. "Jobs", "employed", "workers at the end of the year" mean `active_dec31 = 1`. Jobs that ended in the year have `active_dec31 = 0`.
- Pay and wage columns use 0 for "no value". For an average or median always add `<pay column> > 0`; the tools refuse the query without it.
- In `caged_movements`, `net_change` is `1` for a hire and `-1` for a separation. Hires: `net_change = 1`. Separations: `net_change = -1`. Net balance: `SUM(net_change)`.
- `-1`, `9`, `99` often mean ignored or not identified. Keep them as their own group and name them.
- A share is part divided by whole, times 100. Say what the whole is.
- A worker with two jobs has two rows. The data count jobs, not people.

## SQL patterns

Replace angle-bracket placeholders with real names from the columns result.

Count with a filter:
```
SELECT COUNT(*) AS n FROM <table> WHERE <column> = <code>
```
Breakdown with share of the total:
```
SELECT <group>, COUNT(*) AS n, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct
FROM <table> WHERE <filter> GROUP BY <group> ORDER BY n DESC
```
Share of one category inside a whole:
```
SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE <column> = <code>) / COUNT(*), 2) AS pct FROM <table> WHERE <filter of the whole>
```
Average and median of a money column:
```
SELECT <group>, ROUND(AVG(<pay>), 2) AS avg_pay, ROUND(MEDIAN(<pay>), 2) AS median_pay, COUNT(*) AS n
FROM <table> WHERE <pay> > 0 GROUP BY <group> ORDER BY <group>
```
Top N, with a tie-breaker so the order is stable:
```
SELECT <group>, COUNT(*) AS n FROM <table> GROUP BY <group> ORDER BY n DESC, <group> LIMIT <N>
```
By region (the only case that needs the `states` lookup):
```
SELECT s.region_name, COUNT(*) AS n FROM <table> t JOIN states s ON s.state_code = t.state_code GROUP BY s.region_name ORDER BY n DESC
```
Bands made from a number:
```
SELECT CASE WHEN <number> < <a> THEN 'under <a>' WHEN <number> < <b> THEN '<a> to <b>' ELSE '<b> or more' END AS band, COUNT(*) AS n
FROM <table> GROUP BY band ORDER BY MIN(<number>)
```
Hires, separations and balance by group:
```
SELECT <group>, COUNT(*) FILTER (WHERE net_change = 1) AS hires, COUNT(*) FILTER (WHERE net_change = -1) AS separations, SUM(net_change) AS balance
FROM caged_movements GROUP BY <group> ORDER BY balance DESC
```
Difference between two groups: compute both in one row with `AVG(<pay>) FILTER (WHERE <column> = <code>)` and subtract.

## Charts

Use this only when the user asks for a chart, graph or plot. Numbers are still computed by SQL; Python only draws.

```
skills_op_labor_data_chart({"sql":"<one SELECT>","image":"work/<name>.png","data":"work/<name>.csv","kind":"bar","title":"<title>"})
```

- The SELECT returns 1 to 40 rows: first the group (it labels each bar or point), then one to three computed numbers.
- `kind` is `bar` to compare groups, or `line` for an ordered sequence such as age or month.
- The call saves two files: the picture and a CSV with exactly the rows that were drawn. Always give both paths.
- Then publish both: `artifact({"paths":["work/<name>.png","work/<name>.csv"]})`.
- Then write at most three sentences: how the numbers were computed, what the chart shows, and that the CSV holds the data behind it. Add the result table only if it has 10 rows or fewer.

## Saving a result

Add `"output":"work/<name>.json"` to query to save the full table in the workspace. The table still comes back in the call.

## Limits to state in the answer

- Data are public microdata without names or identifiers. Results describe formal jobs only.
- RAIS is the year 2025; CAGED is one month, October 2026. Do not mix them as if they were the same period.
