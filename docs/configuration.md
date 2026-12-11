# Configuration

`prosapia` bundles the tool *implementations* but not the software behind them. You install your own external binaries and environments (RFdiffusion, ProteinMPNN, Rosetta, etc.) and *bind* them to prosapia in a **`prosapia.toml`** file. Put `prosapia.toml` at the top level of your workspace and run `sapia` from there: it reads only `./prosapia.toml` and does not search subdirectories or parent directories. Without the file, `sapia` warns and uses the defaults. You only need to configure the tools you actually run.

## How binding works

Every tool needs **activation**: making its binary available to the job, by activating a conda env, loading a module, or sourcing an activate script. Most tools also need their own **input paths** — a script path like `RUN_INFERENCE`, a checkout root like `PROTEIN_MPNN`, the AF3 container/params/database. Both live together in a per-tool **activation script**.

You name each tool's script in the **`[activation]`** table of `prosapia.toml`, keyed by the tool's name. At submit time the executor hands the task its tool's entry as `$SAPIA_ACTIVATE`, and the tool's `.sh` task script sources it through the prelude's `sapia_activate` helper before it runs the tool; if the tool has no entry the task fails fast with a clear message. That is the whole contract, open any tool's `.sh` task script and you will see the exact line:

```bash
sapia_activate
```

Workspace tools (`align_symm_axis`) need no activation script: they call `sapia_activate_workspace` instead, which runs them in the environment `sapia` itself was submitted from. See [Workspace tools](#workspace-tools-align_symm_axis).

Under the Modal executor (`--executor modal`) activation is skipped: the tool's Modal image already provides its environment, so the tool needs no `[activation]` entry there. The `local` executor activates exactly like SLURM does.

So `prosapia.toml` holds only global settings (see [The config file](#the-config-file)) and the pointer to each tool's activation script. Everything else a tool needs lives in its activation script.

## Binding a tool

Follow these instructions to bind a tool installation to prosapia (RFdiffusion is shown as an example).

**1. Scaffold the starter config.** `sapia init --config` writes a `prosapia.toml` and an `activation/` dir of runnable per-tool templates into the current directory (pass `--dir` for elsewhere, `--force` to overwrite). A bare `sapia init` does this and also installs shell completion:

```bash
sapia init --config
```

**2. Edit the tool's activation script.** The scaffolded `activation/<name>.sh` is a template; edit in place or copy it for sharing across prosapia environments:

```bash
cp activation/rfdiffusion.sh /shared/lab/activation/rfdiffusion.sh
$EDITOR /shared/lab/activation/rfdiffusion.sh
```

The goal of the activation script is to make the tool available to the SLURM job's shell. There are two ways to do it:

1. **Activate an environment** — the common option: activate a conda env / load a module / source a script, then export the tool's input paths.
2. **Point straight at an interpreter/binary.** — the raw option. Some tools take an optional path variable that pins the interpreter/binary so the job runs without conda/module activation: `RFDIFFUSION_PYTHON`, `PROTEIN_MPNN_PYTHON`, `USALIGN_BIN`, `PYROSETTA_PYTHON`. Left unset, each falls back to the tool's command on `PATH` (which activating an environment supplies). Export it from the activation script when the binary isn't already on `PATH`.


```bash
# /shared/lab/activation/rfdiffusion.sh

# RFdiffusion accepts both activation ways — pick one.
## Option 1: activate an environment (puts run_inference.py on PATH; RUN_INFERENCE not needed)
source "$CONDA_PREFIX/etc/profile.d/conda.sh" # or any command that puts conda on PATH
conda activate SE3nv # or module load RFdiffusion, or whatever your system accepts

## Option 2: pin the interpreter (activation-agnostic) — then RUN_INFERENCE is required
# export RFDIFFUSION_PYTHON="/path/to/SE3nv/python"
# export RUN_INFERENCE="/path/to/RFdiffusion/scripts/run_inference.py"
```

An activation script is also the natural place for any per-tool runtime setup the job needs — pointing framework caches at node-local scratch, exporting extra env vars, etc.

**3. Point the tool's `[activation]` entry at your script.** The tool's `.sh` task script will source it before running the tool. A relative path resolves against `prosapia.toml`, not your shell's cwd:

```toml
# prosapia.toml
[activation]
rfdiffusion = "/shared/lab/activation/rfdiffusion.sh"   # or "activation/rfdiffusion.sh"
```

> [!NOTE]
> **Fork the tool** (`sapia fork-tool <name>`) and edit its `.sh` task script directly for changes deeper than activation and inputs.

## The config file

```toml
[core]
executor = "slurm"        # default --executor: slurm | modal | local
tools_dir = "./tools"     # extra tool dirs, os.pathsep-separated

[slurm]                   # site-wide sbatch defaults, see Running on SLURM
account = "my-account"
partitions = "ampere_gpu,hopper_gpu"

[modal]                   # only for --executor modal, see Running on Modal
runs_volume = "sapia-runs"
shell_cpu = 0.25
shell_memory = 1024

[modal.volumes]           # rename a tool's default Volume
# sapia-af3-params = "my-af3-params"

[activation]              # tool name -> activation script
rfdiffusion = "activation/rfdiffusion.sh"
```

| Key | Default | Meaning |
| --- | --- | --- |
| `core.executor` | `slurm` | Default for `sapia run --executor`. `$SAPIA_EXECUTOR` overrides it, which is handy for one-off or agent-driven sessions. |
| `core.tools_dir` | `./tools` | Extra directories to load custom tools from, `os.pathsep`-separated. See [Tool discovery](#tool-discovery-and-sharing). |
| `slurm.account` | unset | Default for `--account`. |
| `slurm.partitions` | unset | Default for `-p/--partition`, for GPU tasks only. |
| `modal.*` | | See [Running on Modal](running-on-modal.md#configuration). |
| `activation.<tool>` | | The tool's activation script. See [Binding a tool](#binding-a-tool). |

Relative paths (`tools_dir`, activation scripts) resolve against the config file. Unknown keys are an error, so a typo fails loudly instead of being ignored.

When the same setting comes from several places, the most specific wins: **tool code > command line > config**. A tool's manifest builder can fix a value (a CPU-only tool sets `gpus_per_task = 0`), a flag overrides the config for one run, and the config only fills in what neither set. Per-task resources (CPUs, memory, wall time, GPUs) are deliberately not in the config: each tool sets its own baseline (`#SBATCH` lines, Modal `RESOURCES`), and one site-wide value would override them all.

Activation scripts that source `"$CONDA_PREFIX/etc/profile.d/conda.sh"` read `CONDA_PREFIX` from the environment you submit from, which conda sets when it is active.

## Tool reference

Each tool below shows its `[activation]` key, the template to start from, and the variables its activation script exports.

### RFdiffusion — `[activation] rfdiffusion`

Template: `activation/rfdiffusion.sh`.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `RUN_INFERENCE` | activation script | only when pinning | Path to RFdiffusion's `scripts/run_inference.py`. Not needed when activation puts `run_inference.py` on `PATH`; **required** when `RFDIFFUSION_PYTHON` is set. |
| `RFDIFFUSION_PYTHON` | activation script | no | Interpreter with RFdiffusion's deps, to skip activation. Unset by default — `run_inference.py` is run directly from `PATH`. |

### RFdiffusion3 / foundry — `[activation] rfdiffusion3`

Template: `activation/rfdiffusion3.sh`. Do `conda activate <env>` and `export FOUNDRY_CHECKPOINT_DIRS=…` there; the task script then calls `rfd3`.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `RFD3_CKPT` | the activation script (task time) | no | Explicit checkpoint, passed to rfd3 as `ckpt_path` by `rfdiffusion3.sh` after activation. Optional — foundry finds checkpoints through `FOUNDRY_CHECKPOINT_DIRS` after `foundry install rfd3`. |

### RFD4-Proteina — `[activation] rfd4proteina`

Template: `activation/rfd4proteina.sh`. Do `conda activate <env>` there; the task script then calls `rfd4-generate`.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `RFD4PROTEINA_BIN` | activation script | no | The binary to run. Defaults to `rfd4-generate` on `PATH`. |
| `HF_HOME` | activation script | no | HuggingFace cache for the weights. Point it at shared scratch so the bundle is downloaded once, not per task. |

### ProteinMPNN — `[activation] proteinmpnn`

Template: `activation/proteinmpnn.sh`. Activate env and point `PROTEIN_MPNN` to the install path. The task script calls its scripts from there.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `PROTEIN_MPNN` | activation script | yes | Path to the ProteinMPNN install (its scripts are run from here). |
| `PROTEIN_MPNN_PYTHON` | activation script | no | Interpreter able to run ProteinMPNN. Defaults to `python`. |

### AlphaFold3 — `[activation] alphafold3`

Template: `activation/alphafold3.sh`. Put module setup (`ml purge`, `module load singularity`) there; the task script runs `singularity exec … "$AF3_CONTAINER"`.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `AF3_CONTAINER` | activation script | yes | AlphaFold3 container image (`.sif`). |
| `AF3_PARAMETERS` | activation script | yes | Model parameters directory (bound to `/root/models`). |
| `AF3_DATABASE` | activation script | yes | Public databases directory (bound to `/root/public_databases`). |
| `AF3_PYTHON` | image / activation script | no | Interpreter able to run `run_alphafold.py`. Used by the modal branch only; defaults to `python`. The tool's own Modal image points it at its uv venv. |

The run's out_dir is bind-mounted at its own path, so the MSAs and templates that `--msa-file` / `--paired-msa-file` / `--chain-spec` copy into the run resolve inside the container. `run_dir` is made absolute at parse time, so a relative one still binds.

AF3 checks that the databases exist whenever its data pipeline is on, even if every chain carries its own MSA and templates. The task script passes `--norun_data_pipeline` when every chain has a policy, which by default they all do — so **the databases are only needed if you ask for a search**. `--search-msa` is what leaves a chain unpoliced and turns the pipeline back on; `--msa-empty-chains B` keeps B out of that search but still needs the databases for the rest.

### ColabFold — `[activation] colabfold`

Template: `activation/colabfold.sh`. Activation script must put `colabfold_batch` on `PATH`.

### OpenFold3 — `[activation] openfold3`

Template: `activation/openfold3.sh`. Activation script must put `run_openfold` on `PATH`.

### Boltz — `[activation] boltz`

Template `activation/boltz.sh`. Activation script must put `boltz` on `PATH`. The template also shows the optional framework-cache setup in the task script.

The MSAs and templates that `--msa-file` / `--chain-spec` copy into the run are named in each input YAML by absolute path, so the task reads them from the run itself; `run_dir` is made absolute at parse time. boltz searches nothing unless `--use-msa-server` is given, so a run with no network needs every chain to carry its own alignment or be left `msa: empty`.

### USalign — `[activation] usalign`

Template: `activation/usalign.sh`.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `USALIGN_BIN` | activation script | no | Path to the `USalign` binary. Defaults to `USalign` on `PATH`. |

### PyRosetta — `[activation] pyrosetta`

Template: `activation/pyrosetta.sh`. The activation script must make `pyrosetta` importable. Under `--executor modal` the tool's image installs PyRosetta itself (free for non-commercial use; commercial use needs a Rosetta license).

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `PYROSETTA_PYTHON` | activation script | no | Interpreter with `pyrosetta` installed. Defaults to `python` on `PATH`. |

### Rosetta — `[activation] make_symmdef`

Template: `activation/rosetta.sh`. One script can serve every Rosetta tool: point each one's `[activation]` entry at the same copy.
Under `--executor modal`, make_symmdef needs no Rosetta install: its image fetches the standalone `make_symmdef_file.pl` from the public Rosetta repository and sets `ROSETTA` itself.

| Variable | Where | Required | Meaning |
| --- | --- | --- | --- |
| `ROSETTA` | activation script | yes | Rosetta install root (the task script calls `$ROSETTA/bin/rosetta_scripts…` and `$ROSETTA/src/…`). |

### Workspace tools (align_symm_axis)

These tools only need prosapia's own environment, so there is nothing to bind. At submit time the executor records the interpreter `sapia` is running under as `SAPIA_PYTHON`, and the task's `sapia_activate_workspace` puts that environment's `bin/` first on `PATH`. Any Python dependency you add to the environment prosapia is installed in (e.g. `uv add <pkg>` in your workspace) is available to these tools on the next submit.

The environment must be visible from the compute nodes at the same path: a project `.venv` on a shared filesystem works, an environment under node-local disk (e.g. `/tmp`) does not.

## Tool discovery and sharing

`sapia` discovers tools from the **built-in set first**, then from every directory
in `[core] tools_dir`. A tool's name is its folder name (the `name` in its
`spec.py` must match it), and **later directories win**:

- a custom tool whose folder matches a built-in **shadows** it;
- a new folder name registers **alongside** the built-ins.

Point `tools_dir` at a shared location so several prosapia environments
can reuse the same custom tools:

```toml
[core]
tools_dir = "/shared/lab/prosapia-tools:./tools"
```

See [Writing a tool](writing-a-tool.md) for how a tool directory is laid out.
