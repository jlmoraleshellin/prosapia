# Running a tool

`sapia run` is the submit phase: it turns a table into one task per ready design and hands those tasks to a scheduler. Every tool inherits the **same base flags** from the shared driver (`base_run`) and may add its **own flags** for tool-specific parameters on top.

This page covers what every run shares: selecting what runs, the executors and the task contract. The scheduler-specific details live in their own pages:

- **[Running on SLURM](running-on-slurm.md)**: `sbatch` arrays on an HPC cluster, the default.
- **[Running on Modal](running-on-modal.md)**: Modal containers, with runs stored on a Modal Volume.
- **[Running locally](running-locally.md)**: subprocesses on this machine, with no scheduler in between.

## The shape of a run

```bash
# submit the tasks
sapia run     <tool> <run_dir> [-t <table>] [flags]
# read results into the output table
sapia collect <tool> <run_dir> -t <table>
```

A run does three things:
1. It **resolves the output table**: the source table for an `update` tool, or a freshly reserved child/root for a `create` tool.
2. It builds a **manifest**, with one line per *ready* design.
3. It hands the manifest to an **executor**, which runs the tool's `.sh` task script once per manifest line.

[`sapia collect`](collecting-a-tool.md) then closes the cycle. See [the two-phase execution model](architecture.md#the-two-phase-execution-model) for the full flow.

`--help` on any tool lists its exact flags:

```bash
sapia run <tool> --help
```

## Selecting what runs

These flags decide *which* designs are submitted and where their output lands. They behave the same under every executor.

| Flag | Default | Meaning |
| --- | --- | --- |
| `run_dir` (positional) | — | The workflow directory, minted by `sapia new-run`. |
| `-t`, `--table` | — | Source table in `run_dir` (name, no extension). **Required** for `update` tools; optional for `create`, where omitting it starts a fresh root lineage. |
| `-i`, `--input-column` | tool's `default_input_column` | Which table column feeds the tool (e.g. `pdb_path`). |
| `-l`, `--dir-label` | `""` | **`update` tools only.** Suffix for the output dir, to run same-tool variants side by side on one table (e.g. different seeds). Produces the leaf `<tool>_<dir_label>` and the dir `run_dir/<table>/<leaf>/`; each submission writes into its own `<leaf>/submissions/<NN>/`. See [Using labels](using-labels.md). |
| `--table-label` | `""` | **`create` tools only.** Labels the child table this run reserves (append rule: `table<gen>_<parent_label>_<table_label>`). Use it to fork the lineage: a second run of a create tool from the same parent needs a different label. See [Using labels](using-labels.md). |
| `-f`, `--filter` | none | Path to a Python module exposing `apply_filter(df) -> df`, applied to the source frame *before* the manifest is built. It also sees every ancestor table's columns (a taken name appears as `<table>.<column>`). See [Writing a filter function](writing-a-filter-function.md). |
| `-w`, `--where` | none | `COL=VALUE`: keep only rows whose column equals the value (string compare). Repeatable, applied after `--filter`, on the same frame (ancestor columns included). Typical use: `-w merge_source=table1_a` to run a tool with fork-specific arguments on a merged table (see [Using labels](using-labels.md#merging-sibling-tables-sapia-merge)). |
| `--force` | off | Re-submit designs this tool already finished (skips the resume filter). On a `create` tool this re-mints the children under their old names, so anything collected from the old ones downstream is stale; to start clean, [`sapia delete`](deleting-a-tool.md) the leaf and rerun. |

### The ready set

You never filter or resume by hand. The driver submits the **ready** designs: rows with a present `--input-column`, minus those this tool already completed (`<leaf>_status == "OK"`), unless you pass `--force`. Rows [`sapia clean`](cleaning-a-run.md) retired (any `*_status` is `cleaned`) are never ready, `--force` included.

The already-OK skip is the framework's resume-on-rerun: rerun the same command after a partial failure and only the unfinished designs go back out. For an `update` tool a row is done when its own `<leaf>_status` is `OK`. For a `create` tool the status lives on the child table, so a source row is done once any child row naming it as `parent_name` is `OK` or `cleaned`; a source row whose children all failed, or that never produced one, goes back out. A `create` tool never reads `<leaf>_status` from the source table itself: there it marks rows the tool produced (a proteinmpnn child table re-run through proteinmpnn), not rows it already ran on. The skip reads the table, not the disk, so `run` collects first: on a resubmit (the leaf already has submission dirs) it runs the tool's collect before building the manifest, and a collect failure aborts the submit. Root runs are never auto-collected.

## Choosing an executor

The manifest and the task script are the same for every scheduler. An executor only decides how the manifest lines are scheduled and launched.

| Flag | Default | Meaning |
| --- | --- | --- |
| `-e`, `--executor` | `$SAPIA_EXECUTOR`, else `[core] executor` (default `slurm`) | Who runs the tasks: `slurm`, `modal` or `local`. |
| `-s`, `--script` | tool's `default_script` | The `.sh` task script each task runs (`<script> <manifest> <out_dir>`). Override to point at a customized script. |

How the two compare:

| | SLURM | Modal | Local |
| --- | --- | --- | --- |
| Where `sapia` runs | a login node | the `sapia modal-shell` workstation | the machine doing the work |
| Where runs are stored | the cluster filesystem | the runs Volume, at `/runs` | this machine's filesystem |
| Tool environment | your activation script (`sapia_activate`) | the tool's `modal_image.py` | your activation script (`sapia_activate`) |
| One task is | an array task | a container | a subprocess |
| Baseline resources | `#SBATCH` lines in the `.sh` | `RESOURCES` in `modal_image.py` | none; limits are not enforced |
| Concurrency is | the array throttle | the container cap | the number of GPU/CPU slots |
| `sapia run` returns | once queued | once queued | once every task has finished |
| Task status | `squeue` / `sacct` | `.exit` files and the Modal app | the exit codes printed by the run |

### Resource flags

These flags exist under both executors. Each executor translates them into its own terms:

| Flag | Default | Meaning |
| --- | --- | --- |
| `-C`, `--max-concurrent` | `40` | Maximum number of tasks running at once (a cap only: `local` cannot exceed its slot count). |
| `-g`, `--gpus-per-task` | `1` | GPUs per task; `0` for CPU-only tasks. |
| `-c`, `--cpus-per-task` | unset | CPUs per task. Overrides the tool's baseline. |
| `-T`, `--time` | unset | Wall time per task, e.g. `04:00:00`. Overrides the tool's baseline. |
| `--mem` | unset | Memory per task, e.g. `32G`. Overrides the tool's baseline. |

Flags that belong to one scheduler (`--account` and `--partition` for SLURM, `--modal-gpu` for Modal) are documented on its page and ignored by the others. The `local` executor enforces no limits at all, so it uses only `-g` and `-c`, to size its slots.

## The task contract

Every task runs `<script> <manifest> <out_dir>` with these variables set:

| Variable | Meaning |
| --- | --- |
| `SAPIA_TASK_ID` | This task's 1-based manifest line. |
| `SAPIA_SCHEDULER` | `slurm`, `modal` or `local`. |
| `SAPIA_PRELUDE` | The shared prelude the `.sh` sources; it resolves `SAPIA_LINE` and provides `sapia_activate` and `sapia_activate_workspace`. |
| `SAPIA_PYTHON` | The interpreter `sapia run` was submitted with; `sapia_activate_workspace` activates its environment. |
| `SAPIA_TOOL_DIR`, `SAPIA_TOOL` | The tool's directory and name. |

So the same script runs unchanged under every executor. See [Writing a task script](writing-a-tool.md#writing-a-task-script).

## Where to run `sapia` from

Stored paths are relative to where `sapia` ran, and tasks start in that same directory: the submit directory on SLURM and `local`, `/runs` on Modal. Always run `sapia` from that root and pass the run_dir path that `new-run` prints. Don't `cd` into a run_dir: a table collected from inside one points at files no downstream task can find.

## Logs

Every submission gets its own dir, `<leaf>/submissions/<NN>/`, holding its outputs, its manifest (`manifest.txt`) and its logs (`logs/`), so a resubmit never overwrites or mixes with a previous run's scratch and outputs; collect reads them newest first. The submit summary names the logs and the collect to run next:

```
Submitted 128 designs to slurm (job 81240)
  logs: run_dir/table1_seqs/proteinmpnn/submissions/01/logs
  next: sapia collect proteinmpnn run_dir -t table1_seqs
```

Log files are named after `<script>`, the `.sh` task script stem; the rest of each name depends on the executor. When a task fails, its `.err` file is the first place to look.

Two sidecars record the run:

- **`<leaf>/meta.json`** holds what every submission to the leaf shares: the tool, the input column and the dir label. The first submit writes it. A resubmit with a different `--input-column` is refused; pass `--dir-label` to run a variant. Collect reads the input column from it.
- **`<leaf>/submissions/<NN>/meta.json`** holds what may differ between submissions: `--filter` / `--where`, a timestamp, and the tool's own flags under `args` (e.g. `contigs`, `num_designs`).

## What `sapia` prints

Messages (progress spinners, summaries, warnings, errors) go to **stderr**; only a command's result goes to **stdout**: the path `new-run` creates, the table `merge` or `import-table` makes. So `RUN_DIR=$(sapia new-run --label x)` captures just the path. Colours and spinners appear only on a terminal; in a pipe, a job log or an agent's shell the output is plain text.

A submit summarises what it selected and why the rest didn't run:

```
Filtered table1: 120 → 40 designs (--filter top_plddt.py)
warning: 1 design skipped: pdb file missing (d17)
Submitted 3 of 40 designs to slurm (job 81240) · 36 already OK · 1 skipped
```

Errors you can fix print as `error:` with a `hint:` and exit 1, without a traceback. An error prosapia did not anticipate is a bug: it prints its traceback, then the `error:` line. `-v` (before or after the subcommand) adds internal detail, such as the exact `sbatch` command, and the traceback for every error.

## When a submit fails

A submit writes in steps (the leaf on its first run, then the submission dir, then the table's registry row for a `create` tool), and each step is undone if a later one fails. So a submit that fails before the executor accepts the work leaves nothing behind, and says so (`note: nothing was kept: submission 03 was rolled back`): no submission dir, no leaf or table dir it created, no registry row it added. That covers bad input (a `--where` column that doesn't exist) and the executor refusing the job (`sbatch` erroring, an invalid Modal resource). An empty selection isn't an error: the run reports `Nothing to submit` with the reason, undoes its writes, and exits 0.

Once the executor has accepted the work, everything stays, even if a later step fails: a refused second SLURM array keeps the arrays already queued, and failed `local` tasks keep their outputs and logs.

## Tool-specific flags

The flags above are the **base set** shared by every tool. A tool can also declare its own flags for its parameters, such as a diffusion count, a sampling temperature or a number of sequences per backbone. They appear alongside the base ones on that tool's `sapia run` and are authored via the tool's optional `add_run_args_fn` (see [Writing a tool](writing-a-tool.md)). Because the set varies per tool, the authoritative list for any given tool is always:

```bash
sapia run <tool> --help
```
