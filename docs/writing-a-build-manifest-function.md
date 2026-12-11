# Writing a build-manifest function

A **build-manifest function** is the submit-phase hook of a tool: it reads the designs a run should process and returns one **manifest row** per array task. The driver writes those rows tab-separated to a manifest `.txt`, then submits a SLURM array whose per-task `.sh` task script consumes one line each. It is the tool's answer to a single question — *"what are the per-task inputs for this run?"* — and it carries no orchestration itself: filtering, resume, submission, and lineage are the [driver](architecture.md#the-drivers)'s job.

## The contract

The function takes a `ManifestCtx` and returns a sequence of rows, where each row is itself a sequence of string fields (`ManifestRow = Sequence[str]`) with one row per array task:

```python
from prosapia.core import ManifestCtx, ManifestRow


def build_mytool_manifest(ctx: ManifestCtx) -> list[ManifestRow]:
    rows: list[ManifestRow] = []
    for name in ctx.ready.index:  # only the ready designs
        src = ctx.ready.at[name, ctx.args.input_column]
        rows.append((name, str(src)))  # fields your .sh will cut
    return rows
```

Every field is written as a string, so cast paths and numbers yourself. Return an empty list and the run reports `Nothing to submit` with the reason, undoes what it wrote, and exits without error.

## The context

`ctx` is a `ManifestCtx` that exposes everything the hook may read. The most important field is **`ctx.ready`**: the designs this run should submit — rows with a present `--input-column`, minus those the tool already finished (`<leaf>_status == "OK"`) unless `--force`. Iterate `ctx.ready` and you get resume-on-rerun and input filtering for free; you never filter or resume by hand (see [the ready set](running-a-tool.md#the-ready-set)). The rest: **`ctx.source_df`** is the full source frame (use it only when you deliberately select rows a different way than `--input-column`), **`ctx.target_df`** is the unfiltered frame of the table this run writes to (the same table for an `update` tool, the child table for a `create` tool; `ctx.ready` reads its status column for the resume skip), **`ctx.args`** is the parsed CLI namespace (the base flags plus any your `add_run_args_fn` added), **`ctx.submission_dir`** is this submission's own output dir under the leaf (write any staged inputs under it; the task script receives the same dir as its `out_dir` argument), **`ctx.leaf`** is the leaf name (`<tool>` or `<tool>_<dir-label>`) that prefixes this run's columns, **`ctx.lookup`** walks the lineage to inherit an ancestor's value — `ctx.lookup(name, "n_subunits")` reads that column from the row or its nearest ancestor — and **`ctx.write_meta(**fields)`** records extra run params into this submission's sidecar, `submissions/<NN>/meta.json` (used by root runs, see below). The driver already records every flag your `add_run_args_fn` declares under that sidecar's `args` key, so `write_meta` is for derived values, not for echoing flags.

## Skipping a design, rejecting bad input

Don't `print` from the hook; the run reports for you.

- **`ctx.skip(name, reason)`** leaves one ready design out (its input file is missing, say). The run groups skips by reason into one warning, `warning: 3 designs skipped: pdb file missing (d1, d7, d9)`, and counts them in its summary, so keep the design name out of `reason`.
- **`raise SapiaError(message, hint=...)`** (from `prosapia.errors`) rejects input the run can't use, such as a malformed flag. It prints as `error:` and `hint:` lines with no traceback, and nothing is left behind. Any other exception is reported as a bug, with its traceback.

## Rows and the `.sh` task script

A row's fields become one tab-separated manifest line, and the tool's `.sh` task script cuts them back out in the order you emitted them — `name=$(echo "$SAPIA_LINE" | cut -f1)`, `src=$(… | cut -f2)`, and so on. So the **field order is the contract between the manifest builder and the `.sh` task script**: whatever you append here, the script must cut in the same positions (see [Writing a task script](writing-a-tool.md#writing-a-task-script)). Keep the fields to what a task needs to run — a name, one or two input paths, an output prefix — and derive the rest inside the script.

## Common patterns

The one-row-per-design loop above is the base case; tools can layer three variations on it. **Per-design staging** does deterministic, input-derived prep *here* at submit time and puts only the staged path in the row, so the `.sh` task script just launches the binary — RFdiffusion renumbers each input PDB into `ctx.submission_dir`, ColabFold writes a FASTA per design, and the row carries the staged file's path. **Sub-manifests** let one array task cover several designs: pack N designs into a per-task file and emit that file's path as the row's single field (RFdiffusion's `--per-card` / `--shard-size` group diffusions onto one GPU this way). For a CPU tool whose per-design work is short, `prosapia.utils.write_task_files(tasks_dir, members, per_task)` writes those files and `add_designs_per_task_arg` adds the matching `--designs-per-task` flag; the `.sh` then loops over its file in series (see usalign, pyrosetta, chainsel). **Custom selection** bypasses `ctx.ready` when a tool keys off its own columns rather than `--input-column`, but if you do this, replicate the resume skip yourself (drop rows whose `<leaf>_status == "OK"` unless `--force`), since you're no longer getting it from `ctx.ready`.

## Side files

Anything you write at submit time that a **task** then reads — a sub-manifest, a shard input, a staged structure — reaches the task for you, with no call on your part and no rule about where you put it. On `modal` the executor commits the Volume once before fanning out, which flushes everything the submitting process wrote; on `slurm` the tasks already share your filesystem.

## Root runs (no `--table`)

A `create` tool may start a **fresh lineage** with no `--table` — a *root run*. There
is no source table to iterate, so `ctx.source_df`/`ctx.ready` are empty and the hook
synthesizes its own design group(s) from CLI args instead (RFdiffusion's root run
diffuses `--input-pdb`, or generates de-novo, as a single group named after the PDB
stem or `denovo_diff`).

A root run has a catch on the collect side: the collect phase normally iterates the
**parent table** to know which designs to rebuild, but a root run has no parent
table. So a root run **must record the top-level group names it creates** in its
submission's sidecar, or collect will have nothing to iterate:

```python
if ctx.args.table is None:  # root run
    name = ctx.args.input_pdb.stem if ctx.args.input_pdb else "denovo"
    ctx.write_meta(root_designs=[name])  # <-- collect reads this back
    ...
```

`ctx.write_meta` merges into the sidecar (it never clobbers the base run params or the
tool flags the driver records under `args`), and
the collect phase gathers `root_designs` from every submission to drive its per-design loop. The key name
`root_designs` is the contract (it matches `ROOT_DESIGNS_KEY` in `prosapia.core`).
This keeps the submit→collect flow one-directional: the tool writes straight to the
sidecar rather than handing state back to the driver.

## Where it lives

The build-manifest function is one of a tool's two hooks, wired into its `spec.py` as `build_manifest_fn` (with any extra CLI flags supplied by `add_run_args_fn`). See [Writing a tool](writing-a-tool.md) for the full anatomy and [Writing a collect function](writing-a-collect-function.md) for its collect-phase counterpart.
