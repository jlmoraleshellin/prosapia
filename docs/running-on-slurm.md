# Running on SLURM

`--executor slurm` (the default) submits a run as `sbatch` array jobs, one array task per manifest line. This page covers how `sapia run` maps to, and departs from, plain SLURM. For what every run shares (selecting designs, the task contract, logs), see [Running a tool](running-a-tool.md).

Each task activates its tool through the activation script your `prosapia.toml` names under `[activation]` (`sapia_activate` in the task script). See [Configuration](configuration.md).

## Scheduling flags → `sbatch`

The driver emits only the flags below. Everything else about the job comes from the tool's own `.sh` task script (see [CLI flags vs. `#SBATCH` directives](#cli-flags-vs-sbatch-directives)).

| Flag | Default | Emitted as |
| --- | --- | --- |
| `-a`, `--account` | `[slurm] account`, else unset | `--account=<value>` (omitted when unset). |
| `-C`, `--max-concurrent` | `40` | The throttle in `--array=1-N%<value>`. It caps the whole run, across chunks (see below). |
| `-g`, `--gpus-per-task` | `1` | `--gres=gpu:<value>`. Set `0` for CPU-only tasks (no `--gres` emitted). |
| `-c`, `--cpus-per-task` | unset | `--cpus-per-task=<value>` (omitted when unset). |
| `-T`, `--time` | unset | `--time=<value>`, e.g. `04:00:00` (omitted when unset). |
| `--mem` | unset | `--mem=<value>`, e.g. `32G` (omitted when unset). |
| `-p`, `--partition` | `[slurm] partitions` for GPU tasks, else unset | `--partition=<value>`, passed through as is: one partition or a comma-separated list SLURM may place each task in, e.g. `ampere_gpu,hopper_gpu`. |

`--account` and `--partition` are site-wide, so they can be set once in the `[slurm]` table of `prosapia.toml` instead of on every command; a flag still wins. A CPU-only task (`-g 0`) ignores `[slurm] partitions`, which usually names GPU partitions, and goes to the cluster's default partition unless you pass `-p`. The per-task resources (`-g`, `-c`, `-T`, `--mem`) have no config default: they come from the tool or the command line (see [Configuration](configuration.md#the-config-file)).

The generated command looks like this (empty flags are dropped):

```bash
sbatch \
  --account=<account> \
  --array=1-<N>%<max_concurrent> \
  --partition=<partition> \
  --dependency=afterany:<previous array> \
  --gres=gpu:<gpus_per_task> \
  --cpus-per-task=<cpus_per_task> \
  --time=<time> \
  --mem=<mem> \
  --output=<out_dir>/logs/<script>_%A_%a.out \
  --error=<out_dir>/logs/<script>_%A_%a.err \
  <script> <manifest> <out_dir>
```

## What the driver decides for you

Several things are **not** 1:1 SLURM passthroughs. The driver computes them:

- **Array size is derived, never passed.** `N` in `--array=1-N` is the number of ready designs. You size a run by choosing its inputs, not by writing an array range.
- **Concurrency throttle.** `--max-concurrent` becomes the `%N` in the array spec, capping how many tasks run at once.
- **Auto-chunking.** If the ready count exceeds `SLURM_MAX_ARRAY_SIZE` (env, default `1000`), the driver splits the run into several arrays over the same manifest, each offset into it and waiting on the previous one (`--dependency=afterany`). Only one chunk runs at a time, so `--max-concurrent` caps the whole run.
- **Task hand-off.** Each array task receives the `manifest` and the `out_dir` as positional args. The driver exports `SAPIA_SCHEDULER=slurm` and the rest of the [task contract](running-a-tool.md#the-task-contract), and the prelude takes the task's line from `SLURM_ARRAY_TASK_ID`.

## Logs

SLURM's `--output`/`--error` point at the submission's log folder. Each array task writes two files:

```
run_dir/<table>/<leaf>/submissions/<NN>/logs/
├── <script>_<jobid>_<taskid>.out   # stdout  (%A = array job id, %a = task index)
└── <script>_<jobid>_<taskid>.err   # stderr
```

Track progress with `squeue` / `sacct` using the job IDs `sbatch` prints.

## CLI flags vs. `#SBATCH` directives

Every tool's `.sh` task script sets its own **baseline resources** as `#SBATCH` lines: wall time, memory, `cpus-per-task` and job name. The [resource flags](running-a-tool.md#resource-flags) `-T/--time`, `--mem` and `-c/--cpus-per-task` **override** three of them per run, because a flag passed on the `sbatch` command line wins over the matching `#SBATCH` directive in the script.

Only the **job name** stays script-only. It is not a CLI flag, so it is always whatever the tool's `.sh` task script declares.

To change a tool's *baseline* resources permanently, edit (or [fork](writing-a-tool.md#customizing-bundled-tools)) its `.sh` task script. See [Writing a task script](writing-a-tool.md#writing-a-task-script).

## Environment knobs

| Variable | Default | Effect |
| --- | --- | --- |
| `SLURM_MAX_ARRAY_SIZE` | `1000` | Max tasks per array job before the driver chunks a run into multiple submissions. |
