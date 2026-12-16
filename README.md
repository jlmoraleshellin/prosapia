<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/logo-header-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/logo-header.png">
    <img alt="prosapia" src="https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/logo-header.png" height="84">
  </picture>
</h1>

[![PyPI](https://img.shields.io/pypi/v/prosapia)](https://pypi.org/project/prosapia/)
![Python](https://img.shields.io/badge/python-%E2%89%A53.11-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/jlmoraleshellin/prosapia/blob/main/LICENSE)

**A workbench for protein-design campaigns.** Run RFdiffusion, ProteinMPNN, AlphaFold3, Boltz and more from one command line, on a SLURM cluster, in the cloud on Modal, or on your own machine. Every result lands in one folder that records the whole campaign, and you can browse it.

![sapia serve on a design campaign](https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/sapia-serve.png)
<sub>`sapia serve` on a real 13-generation campaign: the branching lineage tree, AlphaFold3 metrics plotted and coloured by a design score, and one design's predicted assembly in Mol* with its lineage traced back to the first table.</sub>

## Why prosapia

- **No pipeline to write.** Each step is one command. Look at the results, then decide what's next: fork a generation, go back two steps, or add a scoring tool you didn't plan for.
- **One table per generation.** A design is a row. Tools either **create** new designs (a child table that remembers each row's parent) or **update** existing ones (new columns). The lineage tree builds itself.
- **Bring your own tools.** A tool is a short metadata block, two Python functions and a shell script. Put it in `tools/` and it runs over whole tables like the bundled ones, with the same filtering, resubmission and lineage. Share one tools folder across workspaces.
- **Your installs, where they already are.** prosapia doesn't install RFdiffusion and the rest: a few-line activation script per tool points it at your installs. Tasks run where prosapia is installed: as SLURM array jobs from a cluster, on the machine itself (a workstation or an interactive GPU job), or in Modal cloud containers.
- **The folder is the record.** Plain TSV tables, every submission's logs and parameters, and a read-only web viewer. Hand it to a collaborator and they can read the whole campaign.

![How prosapia organizes a campaign](https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/how-it-works.png)

## A campaign in a few commands

```bash
RUN_DIR=$(sapia new-run --label binders)                       # one folder per campaign

sapia run     rfdiffusion "$RUN_DIR" --input-pdb target.pdb ...  # backbones → table0
sapia collect rfdiffusion "$RUN_DIR" -t table0

sapia run     proteinmpnn "$RUN_DIR" -t table0 ...               # sequences → table1 (a child)
sapia collect proteinmpnn "$RUN_DIR" -t table1

sapia run     alphafold3  "$RUN_DIR" -t table1 ...               # predictions → new columns on table1
sapia collect alphafold3  "$RUN_DIR" -t table1

sapia serve "$RUN_DIR"                                           # browse it
```

Every tool runs in two phases: **`run`** submits the tasks and **`collect`** reads their outputs into the table ([why](#how-it-works)). If some tasks fail, rerun the same `sapia run`: only unfinished designs are resubmitted.

## Try it in five minutes, no GPU needed

This needs only Python and an internet connection. It imports two complexes from the PDB, keeps chain A of each with `chainsel` (nothing else to install), and opens the result in your browser.

```bash
mkdir prosapia-try && cd prosapia-try
python -m venv .venv && source .venv/bin/activate
pip install prosapia

sapia init --config                       # writes prosapia.toml + activation/ templates
mkdir pdbs
curl -sL https://files.rcsb.org/download/1BRS.pdb -o pdbs/1BRS.pdb
curl -sL https://files.rcsb.org/download/1EMV.pdb -o pdbs/1EMV.pdb

RUN_DIR=$(sapia new-run --label try)
sapia import-table "$RUN_DIR" pdbs --table-label complexes            # → table0_complexes

sapia run     chainsel "$RUN_DIR" -t table0_complexes -i pdb_path --chains A --executor local
sapia collect chainsel "$RUN_DIR" -t table0_complexes                 # 2 OK

sapia serve "$RUN_DIR"
```

`table0_complexes.tsv` now holds both structures plus `chainsel_*` columns. On a cluster, `sapia serve` needs an SSH tunnel: see [Browsing a run](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/browsing-a-run.md#on-a-cluster).

## Set it up for real work

prosapia is a Python package with a command line, `sapia`. You don't install it once per computer but into a **workspace**: a project folder with its own Python environment, settings and tools. Run `sapia` from that folder.

```text
my-designs/          a workspace
├── .venv/           its Python environment, with prosapia installed
├── prosapia.toml    settings: where tasks run, which install each tool uses
├── activation/      one short script per tool: how to load your RFdiffusion, AlphaFold3, …
├── tools/           your own tools (optional)
└── outputs/         one folder per run, made by `sapia new-run`
```

Keep as many workspaces as you need (one per project, one per cluster), each with its own prosapia version, settings and tools. Create each one on the machine where its tasks will run (step 3).

1. **Create the workspace:**

   ```bash
   mkdir my-designs && cd my-designs
   python -m venv .venv && source .venv/bin/activate   # or a conda env: any environment you own
   pip install prosapia            # or: pip install "prosapia[modal]" to run on Modal
   sapia init                      # prosapia.toml, activation/ templates, shell tab-completion
   ```

   Later, `cd my-designs && source .venv/bin/activate` before using `sapia`.

2. **Bind each tool you use.** Edit its template in `activation/` so it loads your install, then uncomment its line in `prosapia.toml`:

   ```bash
   # activation/rfdiffusion.sh
   source "$CONDA_PREFIX/etc/profile.d/conda.sh"
   conda activate SE3nv            # puts run_inference.py on PATH
   ```

   ```toml
   # prosapia.toml
   [activation]
   rfdiffusion = "activation/rfdiffusion.sh"
   ```

3. **Set where tasks run** with `executor` under `[core]` in `prosapia.toml`, matching where the workspace lives:

   | `executor` | The workspace lives… | Tasks run… |
   | --- | --- | --- |
   | `slurm` | on the cluster (login node), next to its shared filesystem | as SLURM array jobs (also set your account) |
   | `local` | on a workstation or inside an interactive GPU job | on that same machine |
   | `modal` | anywhere | in Modal cloud containers. Run folders live on a Modal Volume, and you work in them through `sapia modal-shell` |

   Run folders live where their tasks run, so prosapia goes where the compute is: a laptop workspace can't submit to a cluster.

4. **Run your first campaign** with **[the tutorial](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tutorial.md)**: from an empty folder to a ranked list of binders, explaining every term on the way.

[Configuration](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/configuration.md) has the full reference and per-tool activation notes.

## Set it up with a coding agent

`sapia` is built for agents as much as for people: every command prints its next step, and errors come with a hint. Start Claude Code, Codex or a similar agent **where the workspace should live** (the cluster for SLURM, the GPU machine for local runs, anywhere for Modal); an agent on your laptop can reach a cluster over SSH. Open it in an empty folder and paste:

```text
Set up a prosapia workspace (https://github.com/jlmoraleshellin/prosapia).
Before you start, read README.md, docs/tutorial.md and docs/configuration.md in that repo.
The workspace must live on the machine where jobs run.

1. Check where we are: is `sbatch` available (a SLURM cluster)? Is there a GPU
   (`nvidia-smi`)? Ask me where jobs should run (SLURM, this machine, or Modal).
   If I want SLURM and this machine can't submit to it, ask me for the cluster's
   SSH host and a folder there for the workspace. From then on run every command
   on the cluster as `ssh <host> 'cd <folder> && source .venv/bin/activate && <command>'`
   and edit files there over SSH too. If SSH asks for a password or a 2FA code,
   stop and ask me to set up an SSH key or a shared connection (ControlMaster).
2. Install prosapia into a virtual environment in the workspace folder and run `sapia init`.
3. Ask me which design tools I use and how each one is installed (conda env,
   module, container, path), then fill in activation/<tool>.sh and the matching
   [activation] lines in prosapia.toml.
4. Set the executor in prosapia.toml, plus my SLURM account and partitions if I use SLURM.
5. Check the setup with the "Try it in five minutes" commands from the README,
   then show me the exact commands for my first real run without submitting them.

Use `sapia <verb> --help` and `sapia run <tool> --help` as the source of truth for flags.
```

## Bundled tools

| Tool | Action | What it does |
| --- | --- | --- |
| [`rfdiffusion`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfdiffusion.md) | create | Backbone diffusion with RFdiffusion |
| [`rfdiffusion3`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfdiffusion3.md) | create | All-atom diffusion with RFdiffusion3 |
| [`rfd4proteina`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfd4proteina.md) | create | Sequence and structure co-design with RFD4-Proteina |
| [`proteinmpnn`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/proteinmpnn.md) | create | Sequence design with ProteinMPNN |
| [`alphafold3`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/alphafold3.md) | update | Structure prediction with AlphaFold3 |
| [`boltz`](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/boltz.md) | update | Structure prediction with Boltz |
| `colabfold` | update | Structure prediction with ColabFold |
| `openfold3` | update | Structure prediction with OpenFold3 |
| `usalign` | update | Structure comparison with USalign |
| `pyrosetta` | update | PyRosetta scoring, optionally after FastRelax |
| `make_symmdef` | update | Rosetta symmetry definition files |
| `align_symm_axis` | update | Align symmetric assemblies onto the +Z axis |
| `chainsel` | update | Keep, rename, merge or cut chains of a structure |
| `seqjoin` | update | Assemble a multi-chain complex sequence around each design |

`sapia run <tool> --help` lists a tool's flags. `chainsel`, `seqjoin` and `align_symm_axis` are **workspace tools**: they run in the workspace's own Python environment, so there is nothing to bind, and your own analysis scripts can work the same way. Missing a tool? [Write your own](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/writing-a-tool.md).

## How it works

There is no workflow file. Each `run` / `collect` reads one table and writes one, so the run folder is the record and the order of steps is whatever you did:

![architecture](https://raw.githubusercontent.com/jlmoraleshellin/prosapia/main/docs/images/architecture.png)

- **create vs. update.** Tools that make new proteins (RFdiffusion, ProteinMPNN) mint a child table. Tools that measure them (AlphaFold3, USalign) add columns in place, since a prediction is a property of the same protein. See [Lineage & tables](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/lineage-and-tables.md).
- **Why run and collect are separate.** Parallel tasks can't safely write one table at the same time. File locks or a database would fix that, but locks are unreliable on many cluster filesystems, and a database is one more service to run. prosapia avoids shared writes instead: tasks write only to their own submission folder, and `collect` alone builds the table from the files it finds. The files are the source of truth and the table is derived from them, so collecting twice gives the same table. See [Architecture](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/architecture.md).
- **Forks.** `--table-label` gives a second `create` run its own branch, so two ideas live side by side. See [Using labels](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/using-labels.md).

## Documentation

| I want to… | Read |
| --- | --- |
| Run a first real campaign | [Tutorial](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tutorial.md) |
| Bind my installs and set defaults | [Configuration](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/configuration.md) |
| Start from my own PDBs, FASTA or spreadsheet | [Importing structures](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/importing-structures.md) |
| Know the flags every run shares (filters, resume, resources) | [Running a tool](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/running-a-tool.md) |
| Run on SLURM, on Modal or locally | [SLURM](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/running-on-slurm.md) · [Modal](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/running-on-modal.md) · [Local](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/running-locally.md) |
| Look at my results | [Browsing a run](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/browsing-a-run.md) |
| Try two parameter sets side by side | [Using labels](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/using-labels.md) |
| Pick designs to carry forward | [Writing a filter function](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/writing-a-filter-function.md) |
| Free disk space or undo a step | [Cleaning a run](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/cleaning-a-run.md) · [Deleting a tool run](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/deleting-a-tool.md) |
| Name chains and residues in flags | [Chains and positions](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/chains-and-positions.md) |
| Use a specific tool well | [RFdiffusion](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfdiffusion.md) · [RFdiffusion3](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfdiffusion3.md) · [RFD4-Proteina](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/rfd4proteina.md) · [ProteinMPNN](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/proteinmpnn.md) · [AlphaFold3](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/alphafold3.md) · [Boltz](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/tools/boltz.md) |
| Add or customize a tool | [Writing a tool](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/writing-a-tool.md) |
| See everything | [Documentation index](https://github.com/jlmoraleshellin/prosapia/blob/main/docs/index.md) |

## License

[MIT](https://github.com/jlmoraleshellin/prosapia/blob/main/LICENSE) © Jose
