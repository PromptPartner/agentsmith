# Data checks

The data-crunching profile says an analysis is done when row counts reconcile, totals match a known
control, keys join, and one real record can be followed from the raw source to the final output.
`agentsmith check` turns each of these gates into a command that a verify phase can run. A wrong
number then fails `agentsmith verify` the same way a failing unit test does.

`agentsmith check` is experimental. The five kinds, their options and the `--json` report may
still change between releases, for example new options or new fields in a report. `check xlsx` exists but is not public
yet; this page does not cover it.

The command uses the Python standard library only. It reads `.csv`, `.tsv` and `.tab` files,
`.json` files that hold an array of objects, and `.jsonl` or `.ndjson` files with one object per
line. It does not read Parquet or spreadsheets.

Exit codes: `0` passed, `1` failed, `2` could not run (a missing or undecodable file, an
unsupported file type, a bad option). Every kind takes `--json` for a report with
`schema_version: 1`, `--encoding` (default UTF-8, a byte-order mark is allowed) and `--delimiter`
for `.csv` files that use another separator, such as `;`.

## The five kinds

| Kind | Passes when |
|---|---|
| `check reconcile SOURCE OUTPUT [--drops N] [--sum COLUMN[=OUTPUT_COLUMN]] [--tolerance T]` | The source has as many rows as the output plus `N` explained drops, and each `--sum` column has the same total in both files, within the tolerance. |
| `check schema FILE_OR_FOLDER... [--column NAME[:TYPE]] [--required NAME] [--unique NAME] [--exact]` | Every file parses, column names are unique and not empty, every CSV row has as many fields as the header, and every JSON row is an object. Then each declared column exists and has the declared type, `--required` columns have no empty value, `--unique` columns repeat no value, and with `--exact` no other column exists. |
| `check totals FILE --expect COLUMN=FIGURE [--rows N] [--tolerance T]` | Each column totals the stated figure within the tolerance, and the file has `N` data rows when `--rows` is given. |
| `check keys FILE [--key COLUMN]... [--references COLUMN=FILE:COLUMN]...` | The `--key` columns together are filled and unique in every row (repeat `--key` for a composite key), and every filled value of a referencing column exists in the other file's column. |
| `check traced-record FILE... --key COLUMN --value V [--expect COLUMN=VALUE] [--allow-fanout]` | The record whose key equals `V` is found in every file, in order; it never has more rows than at the previous stage (a join that multiplied it), unless `--allow-fanout`; and each `--expect` holds in the last file. Give one `--key` for all files, or one per file in the same order. |

Types for `--column`: `string`, `integer`, `number`, `boolean` (`true` or `false`), `date`
(`YYYY-MM-DD`) and `datetime` (ISO 8601). An empty cell is never a type error; use `--required`
for that.

A tolerance is absolute (`0.01`) or relative to the expected figure (`0.5%`). The default is `0`.
Sums use exact decimal arithmetic. Empty cells in a summed column are skipped and counted in the
JSON details; text in a summed column is a finding.

A folder given to `check schema` is searched for `.csv`, `.tsv`, `.tab`, `.jsonl` and `.ndjson`
files. Hidden folders, test and fixture folders, and tool folders such as `node_modules` are
skipped. Name `.json` files one by one, because a folder of `.json` files is often configuration.

Values printed in findings pass through the secret redactor, and control and invisible characters
are shown as escapes.

## In a verify phase

A project install generates `.harness/verify.conf`. With the data-crunching profile it holds
commented lines for each kind:

```text
# reconcile :: ./.agentsmith/agentsmith check reconcile data/raw.csv data/final.csv --drops 0 --sum amount --tolerance 0.01
# trace     :: ./.agentsmith/agentsmith check traced-record data/raw.csv data/clean.csv data/final.csv --key id --value 42 --expect amount=19.99
```

Replace the file names, columns and figures with your own, then remove the `#`. The lines call the
project's own launcher. On Windows the install writes `.agentsmith\agentsmith.cmd` instead. When a
project has no launcher (a standalone install), the lines call `agentsmith` on your `PATH`.

## Discovery

`agentsmith verify discover` lists data files (tabular files, Parquet and similar files, notebooks,
SQL files and `dbt_project.yml`) as evidence. It reads no bytes of them. When tabular files exist,
it proposes one phase, `data-structure`, which runs `check schema` on the folders that hold them.
Review it before you apply it. Discovery cannot know which output reconciles to which input, which
column is a key, or what the control total is, so it warns until a `reconcile`, `totals`, `keys` or
`traced-record` phase exists. In the coverage map, `check schema` counts as static analysis,
`reconcile`, `totals` and `keys` count as tests, and `traced-record` counts as the real-path
exercise.
