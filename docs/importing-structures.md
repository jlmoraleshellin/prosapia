# Importing structures and sequences

Not every campaign starts de novo. To start from structures or sequences you already have, `sapia import-table` turns them into a **root table** (`gen 0`) that every tool can take as `--table`, like a root made by a `create` tool. For roots and lineage in general, see [Lineage & tables](lineage-and-tables.md#roots-and-the-lineage-tree).

```bash
sapia import-table "$RUN_DIR" designs.tsv --table-label scaffolds   # prints: table0_scaffolds
sapia run rfdiffusion "$RUN_DIR" -t table0_scaffolds ...
```

## What it accepts

| Source | Rows |
| --- | --- |
| `.tsv` / `.csv` | One per line. A `name` column is required; every other column passes through unchanged. |
| A directory of `.pdb` / `.cif` files | One per file (not recursive): `name` = the file stem, `pdb_path` = the file. |
| `.fa` / `.fasta` | One per record: `name` = the header up to the first space, `sequence` = the sequence. |

Spreadsheets aren't read directly: export them to CSV first.

The new table is `table0_<label>`, or `table0` without `--table-label`. The command prints only the table name, so a script can capture it.

## Paths: the `_path` convention

A column whose name ends in `_path` holds files. For each one, `sapia import-table`:

- resolves relative paths against the directory of the `.tsv`/`.csv`, not the current directory;
- copies the file to `run_dir/<table>/import/<name>/<file name>`;
- stores the copy's absolute path in the table, the same form `sapia collect` writes.

The run_dir is self-contained afterwards: moving or editing the originals doesn't affect the campaign, and tasks only read paths inside the run_dir. Empty cells stay empty.

Name the column after what the first tool expects, and no `--input-column` is needed. Structure tools (`rfdiffusion`, `rfdiffusion3`, `usalign`, `make_symmdef`) default to `pdb_path`. Sequence tools default to `proteinmpnn_sequence`, so an imported FASTA takes `--input-column sequence`.

## What it refuses

The import stops before writing anything when:

- a `name` is duplicated, or is not made of `A-Z a-z 0-9 . _ -` (names become directories);
- the source has a column prosapia manages itself: `parent_name`, `parent_table`, `gen`, `merge_source`, or any `*_status`;
- a `*_path` file doesn't exist, or two `*_path` files in one row share a file name;
- the table already exists. Pick another `--table-label`, or remove the old one with `sapia delete "$RUN_DIR" -t table0_scaffolds --leaf import` and import again.

## Afterwards

The imported table is an ordinary root. Tools, [`lookup`](lineage-and-tables.md#inheriting-values-across-generations-lookup), [`sapia merge`](using-labels.md) and [`sapia serve`](browsing-a-run.md) treat it like any other root; in the workflow tree it shows an `import` leaf. Several imports give several roots.

## On Modal

`sapia import-table` runs in the [workstation](running-on-modal.md#the-workstation), which can't see your machine's files. Upload the sources to the runs Volume first, then import from there:

```bash
modal volume put sapia-runs scaffolds/ /inputs/scaffolds
sapia modal-shell --cmd "sapia import-table my_run /runs/inputs/scaffolds --table-label scaffolds"
```
