# prosapia

`prosapia` is **a shared dynamic workbench for protein-design tools on HPC**. It's built with a single concept in mind: maximize *flexibility* while keeping *implementation* as simple as possible.

Tools share one bench: a **data interface** (a collection of tables) they read from and write back to, and a **two-phase driver** that runs them on SLURM, on Modal or locally, and collects their outputs to a table. Each tool sets its results on the bench and picks up what earlier tools left.

To define how tools interact with the data interface, `prosapia` establishes the following **principles**:

1. A design is a row, a generation of designs is a table.

2. When a protein diverges in sequence or structure, it is no longer the same protein but a child of a parent — therefore it needs a new table.


See **[docs](docs/index.md)** for the full documentation.

## How it works in one picture

This is **not a pipeline framework.** There is no fixed order of steps. Instead there is a *consensus data format* — the table — and tools that consume and produce it. You compose a workflow dynamically by pointing the next tool at a table, exploring, forking, and back-tracking as the science demands. The table is the interface; the tools are interchangeable.

Every tool is ran in two CLI phases against a `run_dir`. The table is the durable record; the manifest is transient scaffolding for the tasks:

![architecture](docs/images/architecture.png)

See **[docs/architecture.md](docs/architecture.md)** for the full flow.

## Tools

A **tool** is anything that **creates or updates a table**. RFdiffusion creating backbones, ProteinMPNN designing sequences, an AlphaFold3 prediction annotating rows in place: each is just a tool that writes to the bench.

`prosapia` implements many popular tools for you (RFdiffusion, ProteinMPNN, AlphaFold3, Boltz, etc.) as thin wrappers that plug into the driver. It does **not install the underlying software**. You install each binary or environment yourself and **bind** it to prosapia with a small activation script (see [Configuration](docs/configuration.md)).

Bundled tools:

| Tool | Action | What it does |
| --- | --- | --- |
| [`rfdiffusion`](docs/tools/rfdiffusion.md) | create | Backbone diffusion with RFdiffusion |
| [`rfdiffusion3`](docs/tools/rfdiffusion3.md) | create | All-atom diffusion with RFdiffusion3 |
| [`rfd4proteina`](docs/tools/rfd4proteina.md) | create | Sequence and structure co-design with RFD4-Proteina |
| [`proteinmpnn`](docs/tools/proteinmpnn.md) | create | Sequence design with ProteinMPNN |
| [`alphafold3`](docs/tools/alphafold3.md) | update | Structure prediction with AlphaFold3 |
| [`boltz`](docs/tools/boltz.md) | update | Structure prediction with Boltz |
| `colabfold` | update | Structure prediction with ColabFold |
| `openfold3` | update | Structure prediction with OpenFold3 |
| `usalign` | update | Structure comparison with USalign |
| `pyrosetta` | update | PyRosetta scoring, optionally after FastRelax |
| `make_symmdef` | update | Rosetta symmetry definition files |
| `align_symm_axis` | update | Align symmetric assemblies onto the +Z axis |
| `chainsel` | update | Keep, rename, merge or cut chains of a structure |
| `seqjoin` | update | Assemble a multi-chain complex sequence around each design |

`sapia run <tool> --help` lists each tool's flags. Need a tool that isn't bundled? **[Write your own](docs/writing-a-tool.md).**

## Installation

`prosapia` is a `pip`-installable library. Install it into a dedicated environment and build your pipeline there.

```bash
mkdir my-project && cd my-project
python -m venv .venv
source .venv/bin/activate

pip install git+https://github.com/jlmoraleshellin/prosapia.git

# with Modal support
pip install "prosapia[modal] @ git+https://github.com/jlmoraleshellin/prosapia.git"
```

> [!NOTE]
prosapia will be published to PyPI — `pip install prosapia` will work in the future.

Verify the CLI is available, then scaffold the config and enable shell tab-completion:

```bash
sapia --help
sapia init          # one-time: prosapia.toml + activation/ templates, and shell completion
```

## Configuration

prosapia ships the tool *implementations* but not the software behind them: you install each binary or environment yourself (RFdiffusion, ProteinMPNN, Rosetta, …) and **bind** it to prosapia. Each tool needs a minimal **activation** shell snippet, sourced by its `.sh` task script to make the binary, environment, or input paths available to the job. Settings live in a **`prosapia.toml`** at the top level of your workspace; run `sapia` from there, since it only reads `./prosapia.toml`.

### Quick guide to bind a tool:


1. **Scaffold the starter config.** `sapia init --config` writes a `prosapia.toml` and an `activation/` dir of runnable per-tool templates into the current directory (a bare `sapia init` also does this).

   ```bash
   sapia init --config
   ```

2. **Edit the tool's activation script** (`activation/<name>.sh`) to point at your install.

   ```bash
   # activation/rfdiffusion.sh
   source "$CONDA_PREFIX/etc/profile.d/conda.sh"
   conda activate SE3nv   # puts run_inference.py on PATH
   ```

3. **Point the tool's `[activation]` entry at it in `prosapia.toml`**

   ```toml
   [activation]
   rfdiffusion = "activation/rfdiffusion.sh"   # relative to prosapia.toml
   ```

`prosapia.toml` itself holds only global settings (default executor, tools dir, Modal settings) and those `[activation]` pointers.

See **[the complete guide](docs/configuration.md)** for the configuration and full activation-script model.

### Sharing custom tools across environments

`sapia` discovers built-in tools first, then any directory in **`[core] tools_dir`** (default `./tools`) — point it at a shared location to reuse custom tools across environments.

 Learn how [discovery and shadowing work.](docs/configuration.md#tool-discovery-and-sharing) 

## Quick start

New to `prosapia`? **[The tutorial](docs/tutorial.md)** walks through one complete campaign — binders against a target — from an empty folder to a ranked list of designs, explaining every term as it comes up.

```bash
sapia init                                 # one-time: config + shell tab-completion
RUN_DIR=$(sapia new-run --label demo)      # mint a run_dir (prints its path)

# de-novo backbones → a root table
sapia run     rfdiffusion "$RUN_DIR" ...
sapia collect rfdiffusion "$RUN_DIR" -t table0

# design sequences for those backbones → a child table
sapia run     proteinmpnn   "$RUN_DIR" -t table0 ...
sapia collect proteinmpnn   "$RUN_DIR" -t table1

# predict structures and score them *in place* on the sequence table
sapia run     alphafold3  "$RUN_DIR" -t table1 ...
sapia collect alphafold3  "$RUN_DIR" -t table1

# browse the tree, tables and structures
sapia serve "$RUN_DIR"
```

`run_dir` is a positional argument to every tool; `-t/--table` names the
table to consume. Omit `-t` on a `create` tool to start a fresh root lineage.
Only `sapia new-run` mints a `run_dir`; tools always operate inside an existing
one.

Every tool shares base `sapia run` flags — concurrency, GPUs, filtering, resume — and runs on SLURM, on Modal, or locally. See **[docs/running-a-tool.md](docs/running-a-tool.md)** for the full reference, and [running on SLURM](docs/running-on-slurm.md) / [running on Modal](docs/running-on-modal.md) / [running locally](docs/running-locally.md) for each executor.

`sapia serve` opens the run_dir in the browser: the lineage tree, every table joined with its ancestors, plots, and a Mol* viewer. See **[docs/browsing-a-run.md](docs/browsing-a-run.md)**.

## Two kinds of tools: `create` vs. `update`

Following prosapia's second principle: a tool's `action` decides how its output relates to its input.

- **`create`** mints a **new child table** (a new generation, `gen+1`) and links each new row to its parent. Its used when the tool *produces new entities*: RFdiffusion emits new backbones (and swaps side chains for glycines — a new  sequence); each diffusion is a distinct structure; ProteinMPNN turns one backbone into many new sequences. 
- **`update`** annotates the **same table in place**, adding columns to existing rows. Its used when the tool *derives a property* of designs that already exist: an AlphaFold3 / ColabFold / Boltz prediction is a property of *that* protein — not a new one — and a USalign score just annotates it.

Nothing about the resulting lineage tree is declared up front — each edge is just another `sapia run` / `sapia collect`. Read more, and see the tree diagram, in **[docs/lineage-and-tables.md](docs/lineage-and-tables.md)**.

## Customizing and writing tools

A tool carries **no orchestration logic** — the driver supplies that. It is just metadata plus two hooks and a task script. You can override a single hook on a bundled tool, fork a whole tool, or write one from scratch. See:

- **[docs/writing-a-tool.md](docs/writing-a-tool.md)** — the four pieces, the
  three ways to customize, and the `.sh` task script contract.
- **[docs/writing-a-collect-function.md](docs/writing-a-collect-function.md)** —
  the `collect_fn` contract with worked `create` and `update` examples.


## Documentation

More detailed docs live under [`docs/`](docs/index.md):

- [Tutorial](docs/tutorial.md) — a first campaign end to end, for new users.
- [Architecture](docs/architecture.md) — the shared table and the two-phase driver.
- [Running a tool](docs/running-a-tool.md) — the `sapia run` flags and the executors; see [running on SLURM](docs/running-on-slurm.md), [running on Modal](docs/running-on-modal.md) and [running locally](docs/running-locally.md).
- [Collecting a tool](docs/collecting-a-tool.md) — the `sapia collect` phase and its flags.
- [Importing structures and sequences](docs/importing-structures.md) — `sapia import-table`: start a lineage from your own files.
- [Browsing a run](docs/browsing-a-run.md) — `sapia serve`: the run in the browser.
- [Cleaning a run](docs/cleaning-a-run.md) — `sapia clean`: retire the rows you no longer need and free their files.
- [Deleting a tool run](docs/deleting-a-tool.md) — `sapia delete`: a leaf's outputs and columns, or a created table, removed as a unit.
- [Using labels](docs/using-labels.md) — `--table-label` for forks (`create` tools), `--dir-label` for variants (`update` tools).
- [Using RFdiffusion](docs/tools/rfdiffusion.md), [using RFdiffusion3](docs/tools/rfdiffusion3.md), [using RFD4-Proteina](docs/tools/rfd4proteina.md), [using ProteinMPNN](docs/tools/proteinmpnn.md), [using AlphaFold3](docs/tools/alphafold3.md), and [using Boltz](docs/tools/boltz.md) — bundled tools with their own expression languages.
- [Chains and positions](docs/chains-and-positions.md) — the shared mini-languages for naming chains and residues.
- [Lineage & tables](docs/lineage-and-tables.md) — `create` vs. `update`, roots, and `lookup`.
- [Configuration](docs/configuration.md) — `prosapia.toml`, activation scripts and the per-tool reference.
- [Writing a tool](docs/writing-a-tool.md), [writing a build-manifest function](docs/writing-a-build-manifest-function.md), [writing a collect function](docs/writing-a-collect-function.md), and [writing a filter function](docs/writing-a-filter-function.md).


## Contributing




## License

[MIT](LICENSE) © Jose
