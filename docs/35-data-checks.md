# Data checks

The data-crunching profile says an analysis is done when row counts reconcile, totals match a known
control, keys join, and one real record can be followed from the raw source to the final output.
`agentsmith check` turns each of these gates into a command that a verify phase can run. A wrong
number then fails `agentsmith verify` the same way a failing unit test does.

`agentsmith check` is experimental. The kinds, their options and the `--json` report may
still change between releases, for example new options or new fields in a report.

Five kinds read data files. Three more, `xlsx`, `docx` and `pptx`, check a finished office file; they have
[their own section](#finished-office-files).

The command uses the Python standard library only. The five data kinds read `.csv`, `.tsv` and `.tab` files,
`.json` files that hold an array of objects, and `.jsonl` or `.ndjson` files with one object per
line. They do not read Parquet or spreadsheets.

Exit codes of the data kinds: `0` passed, `1` failed, `2` could not run (a missing or undecodable file, an
unsupported file type, a bad option). Every data kind takes `--json` for a report with
`schema_version: 1`, `--encoding` (default UTF-8, a byte-order mark is allowed) and `--delimiter`
for `.csv` files that use another separator, such as `;`.

## The five data kinds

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

## Finished office files

```text
agentsmith check xlsx report.xlsx
agentsmith check docx proposal.docx --allow comment
agentsmith check pptx deck.pptx --json
```

Each command takes one or more files. A gating finding fails the check; advice is printed and does not.
`--allow CODE` accepts one kind of gating finding: it is still listed, marked `(allowed)`, and no longer
fails the check. Repeat it for more codes. Exit codes: `0` passed, `1` failed, `2` could not run (not
an office file, damaged, password-protected, or refused as unsafe), `3` incomplete: something was not checked, so it is no pass.

The files are treated as untrusted. They are read in memory under size limits, entity declarations are
refused, and no link is followed. `docx` and `pptx` files are never opened in an office program. For `xlsx`,
LibreOffice opens a temporary copy with macros switched off, and only when the workbook holds nothing that
could make it contact another machine: a linked picture or object, a data connection, or a function such as
`WEBSERVICE`. Such a workbook is not recalculated, so its formulas stay unverified and the result is at best
incomplete. Plain hyperlinks are fine.

### Workbooks: `check xlsx`

| Fails the check | Code |
|---|---|
| A cell holds an error such as `#REF!` or `#DIV/0!` | `error-value` |
| A formula has no stored result | `no-cached-value` |
| A formula refers to a sheet that does not exist, or to `#REF!` | `missing-sheet`, `broken-reference` |
| A defined name is broken | `broken-name` |
| The workbook links to another workbook | `external-link` |
| An amount is stored as text inside a range that a formula totals, so the total skips it | `text-number` |
| LibreOffice gives an error, or another value than the stored one | `error-after-recalc`, `stale-value` |

Advice: a total whose range ends right above another number (`range-stops-early`), hidden sheets
(`hidden-sheet`), functions that change on every recalculation (`volatile-function`), cells that could
not be verified (`not-recalculated`), totals that could not be read (`totals-not-read`), and cells whose text is missing from
the workbook (`part-not-read`). The last three make the result incomplete. A year such as `2026` stored as text is
advice when it is the first filled cell of a totalled range, because it is then usually a heading. So is any number at the top of a total over a whole column.

A workbook with formulas needs LibreOffice. Without it, the result is incomplete (exit `3`), never a pass.
The result is also incomplete when the workbook links outside itself, or stores a newer function without
the prefix the format asks for, as some Google Sheets exports do. Opening and saving it in Excel fixes that.

Limits: amounts stored as text are looked for in ranges such as `B2:B9` or `B:B` inside `SUM`, `AVERAGE`, `MIN`, `MAX`,
`MEDIAN`, `PRODUCT` and `SUBTOTAL`. Single cells (`SUM(A1,A2)`), other functions such as `SUMIF` and
`SUMPRODUCT`, and ranges given by a name, a table, whole rows or several sheets are not followed. LibreOffice
counts `TRUE` as 1 in some totals where Excel skips it, so confirm such a `stale-value` in Excel.

### Documents and presentations: `check docx`, `check pptx`

| Fails the check | Code | Files |
|---|---|---|
| A tracked change was not accepted or rejected | `tracked-change` | docx |
| A comment was left in | `comment` | both |
| A reference shows "Error! Reference source not found" or similar, or points to a bookmark that does not exist | `broken-reference` | docx |
| Lorem ipsum, a prompt such as "Click to add title", or a content control that still shows its prompt | `placeholder-text` | both |
| `TODO`, `TBD`, `TBC`, `FIXME` or `TKTK` in capitals | `todo-marker` | both |
| A picture, sound or video is linked, not stored in the file | `linked-media` | both |
| An embedded object or chart reads another file, or a field starts another program | `linked-content` | both |
| A link opens a local file, a network share or `localhost`, or lacks `https://` | `local-link` | both |
| The document loads its template from another machine | `attached-template` | docx |

Advice: empty layout placeholders (`empty-placeholder`; their prompt shows only while the file is edited, not in
a slideshow, a print or a PDF), resolved comments (`resolved-comment`), hidden slides (`hidden-slide`), fields that read another file
when they update (`linked-field`), a template path on the author's machine, a linked picture that is also
stored in the file, and a video that plays from the web. Ordinary web and mail links are not reported.

`docx` covers the body, headers, footers, footnotes, endnotes and text boxes. `pptx` covers the slides, hidden
ones included, and the speaker notes. Empty placeholders in the notes are not reported.
When the file names a header, footer, note, comment or diagram part that is not in it, the result is incomplete
(`part-not-read`).

Text inside charts (in both kinds of file) and on slide layouts and masters is not read, so a `TODO` there is not found.

Limits: the common stored field errors are recognised in English, German, French, Spanish and Italian. A missing
bookmark is found in any language. Prompts are matched word for word, in English only, as Word, PowerPoint and
LibreOffice write them. Tracked changes to a table's column grid are ignored: they name no author, and
files exported from Google Docs carry them without anyone having tracked a change. An out-of-date table of contents and text that overflows its
box are not found; look at the rendered pages for those.

## In a verify phase

A project install generates `.harness/verify.conf`. With the data-crunching profile it holds
commented lines for each kind:

```text
# reconcile :: ./.agentsmith/agentsmith check reconcile data/raw.csv data/final.csv --drops 0 --sum amount --tolerance 0.01
# trace     :: ./.agentsmith/agentsmith check traced-record data/raw.csv data/clean.csv data/final.csv --key id --value 42 --expect amount=19.99
```

An office file takes the same form, for example `deck :: ./.agentsmith/agentsmith check pptx out/deck.pptx`.

Replace the file names, columns and figures with your own, then remove the `#`. The lines call the
project's own launcher. On Windows the install writes `.agentsmith\agentsmith.cmd` instead. When a
project has no launcher (a standalone install), the lines call `agentsmith` on your `PATH`.

## Discovery

`agentsmith verify discover` lists data files (tabular files, Parquet and similar files, notebooks,
SQL files and `dbt_project.yml`) as evidence. It reads no bytes of them. When tabular files exist,
it proposes one phase, `data-structure`, which runs `check schema` on the folders that hold them.
Review it before you apply it. Discovery cannot know which output reconciles to which input, which
column is a key, or what the control total is, so it warns until a `reconcile`, `totals`, `keys` or
`traced-record` phase exists. In the coverage map, `check schema`, `xlsx`, `docx` and `pptx` count as static analysis,
`reconcile`, `totals` and `keys` count as tests, and `traced-record` counts as the real-path
exercise.
