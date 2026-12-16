# Your first campaign: binders against a target

This page walks through one complete campaign, from an empty folder to a short list of candidate binders. It assumes you have never used `sapia` before; everything here is a command you type, not code you write.

The recipe is the usual one for de-novo binders: shape a backbone against a patch of your target, put a sequence on that backbone, fold the sequence back, keep what comes back right. [RFdiffusion](tools/rfdiffusion.md), [ProteinMPNN](tools/proteinmpnn.md) and [AlphaFold3](tools/alphafold3.md) do the work; `sapia` does the bookkeeping. Swap in your own target and numbers as you go.

## The words you need

| Word | What it means |
| --- | --- |
| **run_dir** | The folder holding one campaign: its tables, outputs and logs. `sapia new-run` makes one; every command afterwards takes it. |
| **table** | A spreadsheet of designs, saved as `.tsv`. One **row** is one design; one **column** is one thing known about it. |
| **generation** | A new table. New proteins — a backbone, a new sequence — are not the old designs annotated, so they get their own table that remembers which row each came from. That memory is the **lineage**. |
| **create** / **update** | What a tool does. `create` makes new designs and a new table (RFdiffusion, ProteinMPNN); `update` measures existing ones and adds columns in place (AlphaFold3, Boltz). Each tool already knows which it is. |
| **leaf** | A tool's output folder, `run_dir/<table>/<tool>/`, and the prefix of the columns it writes — `alphafold3_iptm` comes from the `alphafold3` leaf. |

Two habits to carry through: `sapia` is a **workbench, not a pipeline**, so you decide each next step rather than declaring one up front; and every tool runs in **two phases**, a `run` that submits the work and a `collect` that reads results into the table. [Architecture](architecture.md) and [Lineage & tables](lineage-and-tables.md) explain why.

## Step 0 — bind your tools

`prosapia` ships the wrappers, not the software. Install [prosapia](../README.md#set-it-up-for-real-work) and your tools, then tell `sapia` where each one lives. Once per machine:

```bash
sapia init        # shell completion + a prosapia.toml and activation/ templates here
```

Work from this directory from now on: `sapia` reads `./prosapia.toml` and looks nowhere else. The file holds your defaults and one line per tool, pointing at a small script that makes that tool available to the job:

```toml
# prosapia.toml
[core]
executor = "slurm"            # slurm | modal | local — the default for every run

[slurm]
account = "my-account"        # site defaults, so you never retype them

[activation]
rfdiffusion = "activation/rfdiffusion.sh"
proteinmpnn = "activation/proteinmpnn.sh"
alphafold3  = "activation/alphafold3.sh"
```

Those three scripts are scaffolded for you as templates. Editing them means replacing the placeholder paths with yours — activate an environment, export what the tool needs:

```bash
# activation/rfdiffusion.sh
source "$CONDA_PREFIX/etc/profile.d/conda.sh"
conda activate SE3nv                                   # puts run_inference.py on PATH
```

```bash
# activation/proteinmpnn.sh
source "$CONDA_PREFIX/etc/profile.d/conda.sh"
conda activate proteinmpnn
export PROTEIN_MPNN="/path/to/ProteinMPNN"             # the checkout, required
```

```bash
# activation/alphafold3.sh
ml purge
module load singularity
export AF3_CONTAINER="/path/to/alphafold3.sif"
export AF3_PARAMETERS="/path/to/af3/models"
export AF3_DATABASE="/path/to/af3/public_databases"
```

A tool with no `[activation]` entry, or a script that doesn't deliver, fails on its first job with a message naming what was missing. Every tool's required variables are listed in [Configuration](configuration.md#tool-reference), which is also where [the full `prosapia.toml` reference](configuration.md#the-config-file) lives.

You also need a target: here `target.pdb`, one 150-residue chain called `A`, waters and other chains deleted. And a few residues on it to aim at — RFdiffusion calls them **hotspots** — here `A59`, `A83`, `A91`.

## Step 1 — make a run_dir

```bash
RUN_DIR=$(sapia new-run --label binders)
echo "$RUN_DIR"        # outputs/20260312_binders
```

`new-run` prints the folder it made; `RUN_DIR=$(...)` keeps that path in a variable so you can write `"$RUN_DIR"` from here on. Run every `sapia` command from this same directory: tables store paths relative to where you ran, so moving around writes paths later steps cannot find. Never `cd` into the run_dir ([why](running-a-tool.md#where-to-run-sapia-from)).

## Step 2 — shape backbones against the target

RFdiffusion grows a backbone against your target. You say what you want with a **contig**, read left to right along the chains:

```
[A1-150/0 70-100]
```

`A1-150` keeps residues 1–150 of chain A, your target, fixed. `/0` is a chain break. `70-100` invents a new chain of 70 to 100 residues — the binder. The rest of the contig language, for motifs and symmetry, is in [Using RFdiffusion](tools/rfdiffusion.md#contigs-with-expr-placeholders).

```bash
sapia run rfdiffusion "$RUN_DIR" \
    --input-pdb target.pdb \
    --contigs '[A1-150/0 70-100]' \
    --set 'ppi.hotspot_res=[A59,A83,A91]' \
    --num-designs 100
```

There is no `-t/--table` because there is no table yet: a `create` tool run without one starts a fresh lineage, and its results become `table0`. `--set` passes anything straight to RFdiffusion's own configuration, which is how hotspots get there. Ask for 5 designs rather than 100 on your first run, to check the binding works before spending a night of GPU time.

> Starting from structures or sequences you already have, instead of designing them? [`sapia import-table`](importing-structures.md) turns a folder of PDBs, a FASTA or a spreadsheet into a root table you can point tools at.

The run prints where the work went, where its logs are, and what to run next:

```
Submitted 1 task to slurm (job 81234)
  logs: outputs/20260312_binders/table0/rfdiffusion/submissions/00/logs
  next: sapia collect rfdiffusion outputs/20260312_binders -t table0
```

"1 task" is right: one input is one task, and that task emits the 100 backbones. On a cluster the command returns as soon as the job is queued, `squeue` shows its progress, and the `.err` files in that logs folder are where to look when something breaks. Without a cluster, set `executor = "local"` in `prosapia.toml` or pass `-e local` once; the three are compared in [Running a tool](running-a-tool.md#choosing-an-executor) and covered in [SLURM](running-on-slurm.md), [Modal](running-on-modal.md) and [locally](running-locally.md).

## Step 3 — collect the backbones into a table

Jobs only write files. Nothing reaches the table until you ask:

```bash
sapia collect rfdiffusion "$RUN_DIR" -t table0     # Collected rfdiffusion into table0: 100 OK
```

`-t table0` is the table to fill, the one the run reserved and printed. Open `table0.tsv` and you have one row per backbone, named `target_0` … `target_99`:

| Column | What it holds |
| --- | --- |
| `name` | the design's name, unique in the table |
| `rfdiffusion_path` | the PDB this design produced |
| `rfdiffusion_length` | residues per chain, `150;83` — target and binder |
| `rfdiffusion_diffused_length` | how many of those residues the model invented; `rfdiffusion_motif_length` is the rest |
| `rfdiffusion_status` | `OK` when it worked, `missing` when no file appeared |

When something is `missing`, read its `.err` log, then **run the same `sapia run` command again**: `OK` designs are skipped and only the rest resubmitted. That is [the ready set](running-a-tool.md#the-ready-set), and it is why a half-finished run is never a problem. `--force` redoes everything instead. [Collecting a tool](collecting-a-tool.md) has the rest.

## Step 4 — put sequences on the backbones

RFdiffusion returns a shape, not a protein: the binder chain comes back as glycines. ProteinMPNN proposes sequences that would fold into that shape.

```bash
sapia run proteinmpnn "$RUN_DIR" -t table0 \
    --chains-to-design B \
    --num-seq-per-target 8 \
    --sampling-temp 0.1
```

You never name the input column: ProteinMPNN already reads `rfdiffusion_path` (`-i` changes that when you want something else). `--chains-to-design B` is the flag that matters — chain A is the target and keeps its real sequence, chain B is the binder. Chain letters follow the order chains appear in the file, in the little language every tool shares ([Chains and positions](chains-and-positions.md)). `--sampling-temp` sets how adventurous the sequences are; eight per backbone makes 800 candidates.

```bash
sapia collect proteinmpnn "$RUN_DIR" -t table1
```

A different table, because eight sequences on one backbone are eight new proteins: ProteinMPNN is a `create` tool, so they land in a new generation, `table1`, each row remembering its `table0` parent. Rows are named `target_7_f1`, `target_7_f2`, and carry `proteinmpnn_sequence` (the whole complex, chains joined by `/`), `proteinmpnn_score` (lower is better) and `proteinmpnn_status`.

Nothing needs copying forward between generations: a tool on `table1` still reads `rfdiffusion_length` from `table0` through the lineage ([lookup](lineage-and-tables.md#inheriting-values-across-generations-lookup)).

## Step 5 — fold the sequences back

The test of a designed binder is whether a predictor, shown only the sequence, puts it back on the target where you asked.

```bash
sapia run     alphafold3 "$RUN_DIR" -t table1 --search-msa --msa-empty-chains B
sapia collect alphafold3 "$RUN_DIR" -t table1
```

Same table twice: AlphaFold3 is an `update` tool, so the results become new columns of `table1` rather than a generation. `--search-msa` lets it find relatives, which sharpens the target's prediction; `--msa-empty-chains B` exempts the binder, which has none — it has never existed. That pairing is the standard binder recipe ([Binder and target](tools/alphafold3.md#binder-and-target)).

Before launching 800 predictions, open `proteinmpnn_sequence` on a row and check the target is the first segment: chain letters come from segment order, so if they are reversed, exempt `A` instead ([One row, one complex](tools/alphafold3.md#one-row-one-complex)).

| Column | What it holds |
| --- | --- |
| `alphafold3_iptm` | confidence in the *interface* between chains — the number that matters for a binder |
| `alphafold3_ptm` | confidence in the overall fold |
| `alphafold3_has_clash` | whether chains crash into each other |
| `alphafold3_path` | the predicted structure |

No AlphaFold3 container or databases? [Boltz](tools/boltz.md) does the same job with the same flags and installs more easily — swap the tool name in both commands.

## Step 6 — look at what you got

```bash
sapia serve "$RUN_DIR"
```

This opens the campaign in your browser: the tree of tables, each table joined with its ancestors, plots of any two columns, and a 3D viewer. It only reads the run. On a cluster it needs an SSH tunnel, two commands, in [Browsing a run](browsing-a-run.md#on-a-cluster).

Plot `alphafold3_iptm` against `proteinmpnn_score` and you get the usual picture: a cloud of failures, a thin tail worth ordering. The common cutoff is `alphafold3_iptm` above 0.8.

To act on a cutoff instead of only looking at it, hand the next command a rule — `-w alphafold3_has_clash=False` keeps rows whose column equals a value. For thresholds, rankings or one sequence per backbone, write a few lines of Python and pass them with `-f/--filter`; there are copy-paste examples in [Writing a filter function](writing-a-filter-function.md). Filters see ancestor columns too, so sequences can be chosen by their backbone's properties.

## Step 7 — try a second idea

Campaigns are not straight lines. To compare two ProteinMPNN temperatures on the same backbones, run it twice from `table0` and name each child:

```bash
sapia run proteinmpnn "$RUN_DIR" -t table0 --table-label cold --sampling-temp 0.1 ...
sapia run proteinmpnn "$RUN_DIR" -t table0 --table-label warm --sampling-temp 0.3 ...
```

You now have `table1_cold` and `table1_warm`, two forks sharing a parent. Collect each by its own name, then carry on down one branch or [merge](using-labels.md#merging-sibling-tables-sapia-merge) them and run the rest once. The matching flag for `update` tools is `-l/--dir-label`, which keeps two runs of one tool in separate columns of the same table — which label belongs to which is all of [Using labels](using-labels.md).

## Step 8 — tidy up

[`sapia clean`](cleaning-a-run.md) retires designs you no longer want and deletes their files, keeping the rows and their numbers as a record. It is final, so look first with `--dry-run`. [`sapia delete`](deleting-a-tool.md) removes a whole step instead — one tool's outputs and columns, or a table it created — for when a step was misconfigured and you want it gone.

## The whole campaign

```bash
sapia init                                 # once: prosapia.toml + activation scripts
RUN_DIR=$(sapia new-run --label binders)

sapia run     rfdiffusion "$RUN_DIR" --input-pdb target.pdb \
              --contigs '[A1-150/0 70-100]' \
              --set 'ppi.hotspot_res=[A59,A83,A91]' --num-designs 100
sapia collect rfdiffusion "$RUN_DIR" -t table0

sapia run     proteinmpnn "$RUN_DIR" -t table0 --chains-to-design B \
              --num-seq-per-target 8 --sampling-temp 0.1
sapia collect proteinmpnn "$RUN_DIR" -t table1

sapia run     alphafold3 "$RUN_DIR" -t table1 --search-msa --msa-empty-chains B
sapia collect alphafold3 "$RUN_DIR" -t table1

sapia serve   "$RUN_DIR"
```

Three tools, one folder, each step reading a table the last one wrote. That is the whole idea: the table is the interface, and the tools are interchangeable.

## Where to go next

| If you want to | Read |
| --- | --- |
| Know every flag a tool takes | `sapia run <tool> --help`, always authoritative |
| Start from structures or sequences you already have | [Importing structures](importing-structures.md) |
| Design around a motif, or a symmetric oligomer | [RFdiffusion](tools/rfdiffusion.md), [RFdiffusion3](tools/rfdiffusion3.md) |
| Hold some residues fixed while redesigning the rest | [ProteinMPNN](tools/proteinmpnn.md), [Chains and positions](chains-and-positions.md) |
| Give a prediction a template or your own alignment | [AlphaFold3](tools/alphafold3.md), [Boltz](tools/boltz.md) |
| Run in the cloud instead of a cluster | [Running on Modal](running-on-modal.md) |
| Add a tool `prosapia` does not bundle | [Writing a tool](writing-a-tool.md), then its [manifest](writing-a-build-manifest-function.md) and [collect](writing-a-collect-function.md) hooks |
| See everything | [the documentation index](index.md) |
