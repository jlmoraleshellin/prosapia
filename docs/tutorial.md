# Your first campaign: binders against a target

This page walks through one complete campaign, from an empty folder to a short list of candidate binders you can order. It assumes you have never used `sapia` before. Everything is a command you type in a terminal; nothing here needs you to read or write code.

The campaign is the usual de-novo binder recipe: shape a backbone against a patch of your target, put a sequence on that backbone, fold the sequence back and keep the ones that come back looking like what you asked for. Three tools do the work — [RFdiffusion](tools/rfdiffusion.md), [ProteinMPNN](tools/proteinmpnn.md) and [AlphaFold3](tools/alphafold3.md) — and `sapia` keeps the bookkeeping.

Swap in your own target and your own numbers as you go. The shape of the campaign stays the same whatever you are designing against.

## What you need before you start

A target structure as a PDB file. Here it is `target.pdb`, a 150-residue ectodomain whose single chain is called `A`. Clean it up first: keep the chain you want to bind and delete waters, ligands and any other chain, so the file holds the target and nothing else.

A few residue numbers on that target — the patch you want the binder to sit on. RFdiffusion calls these **hotspots**. Here they are `A59`, `A83` and `A91`: chain `A`, residues 59, 83 and 91, in the numbering of your file. Pick them from the literature, from a known complex, or from a surface you believe in.

`prosapia` installed, and the three tools installed and bound to it. Installing `prosapia` is in the [README](../README.md#installation); binding means telling `sapia` where your copy of each tool lives, which is one small script per tool and is explained in full in [Configuration](configuration.md). The short version:

```bash
sapia init                 # one-time: shell tab-completion
sapia init --config        # writes a .env file and an activation/ folder here
```

Then open `activation/rfdiffusion.sh`, `activation/proteinmpnn.sh` and `activation/alphafold3.sh`, point each at your own install, and set the matching `SAPIA_ACTIVATE_*` line in `.env`. `prosapia` ships the wrappers, not the software itself, so this step is unavoidable and you only do it once per machine. If something is not bound, the job fails immediately with a message naming the variable it wanted.

## The five words you need

**run_dir** is the folder holding one campaign: its tables, its outputs, its logs. You make one with `sapia new_run` and you pass it to every command afterwards. Campaigns never share a run_dir.

**table** is a spreadsheet of designs, saved as a `.tsv` file you can open in Excel. One **row** is one design. One **column** is one thing known about it: a path to a structure, a sequence, a score.

**generation** is what a new table means. When a tool makes genuinely new proteins — a backbone, a new sequence — those are not the same designs any more, so they go into a new table that remembers which row each one came from. That memory is the **lineage**, and it is what lets you ask, five steps later, which backbone a given sequence came from. More in [Lineage & tables](lineage-and-tables.md).

**create** and **update** are the two things a tool can do. A `create` tool makes new designs and therefore a new table: RFdiffusion, ProteinMPNN. An `update` tool measures something about designs that already exist and writes the answer into columns of the table it read: AlphaFold3, Boltz, USalign. You never choose this; each tool already knows what it is.

**leaf** is the folder a tool's raw output lands in, `run_dir/<table>/<tool>/`, and also the prefix of the columns that tool writes. After AlphaFold3 runs you will see `alphafold3_iptm`; `alphafold3` is the leaf.

Two more ideas worth having in your head: `sapia` is a **workbench, not a pipeline** — there is no fixed order of steps, you point the next tool at a table whenever you decide what to do next; and every tool runs in **two phases**, a `run` that submits the work and a `collect` that reads the results back into the table. [Architecture](architecture.md) explains why.

## Step 1 — make a run_dir

```bash
RUN_DIR=$(sapia new_run --label binders)
echo "$RUN_DIR"        # outputs/20260312_binders
```

`sapia new_run` prints the folder it made, and the `RUN_DIR=$(...)` form stores that path in a variable so you can write `"$RUN_DIR"` instead of retyping it. If you close the terminal, run `echo` again in the new one or just type the path out. `--base` puts it somewhere other than `outputs/`.

One rule that saves grief later: **always run `sapia` from the same directory**, the one you were in when you made the run_dir. Tables store file paths relative to where you ran the command, so running from somewhere else writes paths that later steps cannot find. Never `cd` into the run_dir itself. The reasoning is in [Running a tool](running-a-tool.md#where-to-run-sapia-from).

## Step 2 — shape backbones against the target

RFdiffusion grows a new backbone against your target. You describe what you want with a **contig**, a short string that reads left to right along the chains you are building:

```
[A1-150/0 70-100]
```

`A1-150` means keep residues 1 to 150 of chain A — the target, held fixed. `/0` is a chain break: everything after it is a separate chain. `70-100` means invent a new chain of somewhere between 70 and 100 residues, which is your binder. So the string says: keep my target, and build it a partner of roughly that size. The full contig language, including motif grafting and symmetry, is in [Using RFdiffusion](tools/rfdiffusion.md#contigs-with-expr-placeholders).

```bash
sapia run rfdiffusion "$RUN_DIR" \
    --input-pdb target.pdb \
    --contigs '[A1-150/0 70-100]' \
    --set 'ppi.hotspot_res=[A59,A83,A91]' \
    --num-designs 100
```

`--input-pdb` is the target file. Note there is no `-t/--table` here: this is the first step of the campaign, so there is no table to read from yet. A `create` tool run without `-t` starts a fresh lineage and its results become `table0`.

`--set` hands an option straight to RFdiffusion untouched. Hotspots have no dedicated `sapia` flag, so this is how they are passed; anything else in RFdiffusion's own configuration can ride along the same way, repeating `--set` as often as you need.

`--num-designs 100` asks for 100 backbones. Start much smaller — 5 or 10 — the first time you run this, to find out whether everything is bound correctly before you spend a night of GPU time.

The command prints where the work went:

```
Submitting 1 designs
Output:  outputs/20260312_binders/table0/rfdiffusion/.submissions/00
Logs:    outputs/20260312_binders/table0/rfdiffusion/rfdiffusion_logs
```

"1 designs" is right: one input structure is one job, and that job emits the 100 backbones. On a cluster the command returns as soon as the job is queued — `squeue` tells you how it is doing, and the `.err` files in that Logs folder are the first place to look if something goes wrong. If you are not on a cluster, add `-e local` to run it on this machine instead, or `-e modal` to run it in the cloud; the three are compared in [Running a tool](running-a-tool.md#choosing-an-executor) and detailed in [Running on SLURM](running-on-slurm.md), [Running on Modal](running-on-modal.md) and [Running locally](running-locally.md).

## Step 3 — collect the backbones into a table

Submitting and collecting are deliberately separate. The jobs write files; nothing touches the table until you ask. So when the jobs are done:

```bash
sapia collect rfdiffusion "$RUN_DIR" -t table0
```

```
Collected 100 row(s) into table0.
```

`-t table0` is the table to fill — the one the run reserved, whose name the run printed. Open `outputs/20260312_binders/table0.tsv` and you will find one row per backbone, named `target_0` to `target_99` after your input file, with these columns:

| Column | What it holds |
| --- | --- |
| `name` | the design's name, unique within the table |
| `rfdiffusion_path` | the PDB file this design produced |
| `rfdiffusion_length` | residues per chain, like `150/83` — target and binder |
| `rfdiffusion_iteration` | which of the 100 this was |
| `rfdiffusion_status` | `OK` if it worked |

`rfdiffusion_status` is the column to read when something looks short. A design that produced no file is marked `missing`, and the fix is usually in its `.err` log. Then simply **run the same `sapia run` command again**: designs already marked `OK` are skipped and only the rest are resubmitted. That is automatic, and it is why a half-finished run is never a problem. `--force` overrides it and redoes everything. The rule is written up as [the ready set](running-a-tool.md#the-ready-set), and [Collecting a tool](collecting-a-tool.md) covers the collect phase in full.

## Step 4 — put sequences on the backbones

RFdiffusion gives you a shape, not a protein: the binder chain comes back as a string of glycines. ProteinMPNN reads the shape and proposes sequences that would fold into it.

```bash
sapia run proteinmpnn "$RUN_DIR" -t table0 \
    --chains-to-design B \
    --num-seq-per-target 8 \
    --sampling-temp 0.1
```

`-t table0` is the table to read. You do not say which column holds the structures: ProteinMPNN already expects `rfdiffusion_path`, which is what the previous step wrote. (`-i/--input-column` is there for when you want it to read a different one.)

`--chains-to-design B` is the important flag. Chain A is your target and must keep its real sequence; chain B is the binder RFdiffusion built. Naming only B designs only B. Chain letters here follow the order the chains appear in the file, and the same little language — `:` for a range, `,` for a list — is used by every tool that talks about chains and residues, described once in [Chains and positions](chains-and-positions.md).

`--num-seq-per-target 8` asks for eight sequences per backbone, so 100 backbones become 800 candidate proteins. `--sampling-temp` controls how adventurous those sequences are: low values stay near the most likely residue at each position, higher values explore more.

```bash
sapia collect proteinmpnn "$RUN_DIR" -t table1
```

Note the different table. ProteinMPNN is a `create` tool: eight new sequences on one backbone are eight new proteins, so they go into a new generation, `table1`, where each row records the `table0` row it came from. The run printed that name when it submitted, and `_registry.tsv` in the run_dir lists every table with its parent.

Each row is named after its parent plus a suffix — `target_7_f1`, `target_7_f2` — and carries `proteinmpnn_sequence` (the whole complex, chains joined by `/`), `proteinmpnn_score`, `proteinmpnn_global_score`, `proteinmpnn_seq_recovery` and `proteinmpnn_status`. Lower `proteinmpnn_score` is better: it is how unsurprised the model is by its own sequence.

You never have to copy information forward between generations. A tool working on `table1` can still read `rfdiffusion_length` from `table0`, because the lineage links the rows; that is the `lookup` described in [Lineage & tables](lineage-and-tables.md#inheriting-values-across-generations-lookup).

## Step 5 — fold the sequences back

The test of a designed binder is whether a structure predictor, shown only the sequences, puts the binder back on the target where you wanted it.

```bash
sapia run alphafold3 "$RUN_DIR" -t table1 \
    --search-msa --msa-empty-chains B
```

AlphaFold3 is an `update` tool: a predicted structure is a property of a protein that already exists, not a new protein, so nothing here makes a new table. The results land in new columns of `table1`.

`--search-msa` lets AlphaFold3 look for relatives of each chain, which makes its prediction of the target much better. `--msa-empty-chains B` exempts the binder, which has no relatives — it has never existed — and searching for them only wastes time. This pairing is the standard binder recipe and is written up as [Binder and target](tools/alphafold3.md#binder-and-target).

One thing to check before you launch 800 predictions: open `proteinmpnn_sequence` for a row or two and confirm the target is the first segment and the binder the second. Chain letters come from the order of the segments in that cell, so if they are the other way round, exempt `A` rather than `B`. The rule is spelled out in [One row, one complex](tools/alphafold3.md#one-row-one-complex).

```bash
sapia collect alphafold3 "$RUN_DIR" -t table1
```

Same table on both lines, because an update tool reads and writes the same place. New columns appear beside the sequences:

| Column | What it holds |
| --- | --- |
| `alphafold3_iptm` | how confident the model is about the *interface* between the chains — the number that matters for a binder |
| `alphafold3_ptm` | confidence in the overall fold |
| `alphafold3_ranking_score` | AlphaFold3's own overall ranking number |
| `alphafold3_has_clash` | whether the model has chains crashing into each other |
| `alphafold3_path` | the predicted structure file |

If you have no AlphaFold3 container or databases, [Boltz](tools/boltz.md) does the same job with the same flags and is often easier to install. Swapping `alphafold3` for `boltz` in both commands is the whole change.

## Step 6 — look at what you got

```bash
sapia serve "$RUN_DIR"
```

This opens the campaign in your web browser: the tree of tables, every table with its parents joined in, plots of any two columns against each other, and a 3D viewer for the structures. It only reads the run, so nothing you click can damage it. On a cluster it needs an SSH tunnel, which is two commands and is explained step by step in [Browsing a run](browsing-a-run.md#on-a-cluster).

Plot `alphafold3_iptm` against `proteinmpnn_score` and you have the usual picture of a binder campaign: a cloud of failures and a thin tail of designs worth ordering. The widely used cutoff is `alphafold3_iptm` above 0.8.

To act on that cutoff rather than just look at it, hand the next command a one-line rule:

```bash
sapia run <next-tool> "$RUN_DIR" -t table1 -w alphafold3_has_clash=False
```

`-w/--where` keeps the rows whose column equals a value. For anything more involved — a threshold, a ranking, one sequence per backbone — you write a few lines of Python in a file and pass it with `-f/--filter`; copy-paste examples are in [Writing a filter function](writing-a-filter-function.md). Filters also see the ancestors' columns, so you can select sequences by the properties of the backbone they came from.

## Step 7 — try a second idea

Campaigns are not straight lines. Suppose you want to compare two ProteinMPNN temperatures on the same 100 backbones. Run it twice from `table0`, giving each a name:

```bash
sapia run     proteinmpnn "$RUN_DIR" -t table0 --table-label cold --sampling-temp 0.1 ...
sapia collect proteinmpnn "$RUN_DIR" -t table1_cold

sapia run     proteinmpnn "$RUN_DIR" -t table0 --table-label warm --sampling-temp 0.3 ...
sapia collect proteinmpnn "$RUN_DIR" -t table1_warm
```

`--table-label` names the child table, so the two settings become two tables that share a parent — a fork. Both remember `table0`, so nothing about the lineage is lost, and you can carry on down either branch or [merge](using-labels.md#merging-sibling-tables-sapia-merge) them back into one table and run the rest of the campaign once.

There is a second label, `-l/--dir-label`, which does the same job for `update` tools: it keeps two runs of, say, AlphaFold3 under different seeds in the same table but in separate columns. Which label belongs to which kind of tool, and when to reach for each, is the whole of [Using labels](using-labels.md).

## Step 8 — tidy up

A finished campaign leaves a lot of disk behind. Two verbs remove things, and they are not the same.

[`sapia clean`](cleaning-a-run.md) retires the designs you no longer want and deletes their files, keeping the rows and their numbers so the table stays a record of what you tried. Use it at the end of a campaign to keep only the winners on disk. It is final — cleaned designs can never be rerun — so look first with `--dry-run`.

[`sapia delete`](deleting-a-tool.md) removes a whole step: one tool's outputs and its columns, or a table it created. Use it when a step was misconfigured and you want it gone before trying again.

## The whole campaign

```bash
sapia init --config        # once per machine: bind your tools, edit .env
RUN_DIR=$(sapia new_run --label binders)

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

Eight commands, three tools, one folder. Every later step reads a table an earlier one wrote, which is the whole idea: the table is the interface, and the tools are interchangeable.

## Where to go next

| If you want to | Read |
| --- | --- |
| Know every flag a tool takes | `sapia run <tool> --help`, always the authoritative list |
| Understand why it is built this way | [Architecture](architecture.md) |
| Design around a motif, or a symmetric oligomer | [Using RFdiffusion](tools/rfdiffusion.md), or [Using RFdiffusion3](tools/rfdiffusion3.md) |
| Hold some residues fixed while redesigning the rest | [Using ProteinMPNN](tools/proteinmpnn.md) and [Chains and positions](chains-and-positions.md) |
| Give a prediction a template or your own alignment | [Using AlphaFold3](tools/alphafold3.md), [Using Boltz](tools/boltz.md) |
| Run on the cloud instead of a cluster | [Running on Modal](running-on-modal.md) |
| Select designs with something cleverer than a threshold | [Writing a filter function](writing-a-filter-function.md) |
| Add a tool that `prosapia` does not bundle | [Writing a tool](writing-a-tool.md), then [its manifest hook](writing-a-build-manifest-function.md) and [its collect hook](writing-a-collect-function.md) |
| See the whole documentation | [the index](index.md) |
