# Using RFdiffusion

`sapia run rfdiffusion` generates backbones with RFdiffusion. The tool injects only three overrides (`inference.input_pdb`, `inference.output_prefix`, `contigmap.contigs`) and defers everything else to RFdiffusion's own Hydra config plus whatever you add. So one interface covers de-novo, motif scaffolding, partial and symmetric diffusion: you pick the behavior with contigs and overrides, not a mode flag.

`sapia run rfdiffusion --help` is the authoritative flag list; this page covers the two things that aren't obvious: the contig language and how the array is distributed.

## Contigs, with `{expr}` placeholders

Contigs are authored in RFdiffusion's native contig syntax. Any `{expr}` island is resolved **per design** against the table lineage. It accepts integers, bare column names, and `+ - * //` arithmetic:

```bash
--contigs '[A1-{prebundle_length}/0 B1-{prebundle_length}/0]'
--contigs '{prepend_len},A1-{motif_end-1}'
```

A `{expr}` needs a lineage to resolve against, so it is only valid **with** `-t/--table`; a root run must use literal contigs.

### High-order symmetry: `--replicate`

Rather than writing every chain out, author one chain's unit by marking its fixed segment with the input chain letter `A` and let `--replicate` stamp it across chains, shifting `A → A, B, C, …` per copy while leaving diffused segments and chain breaks in place:

```bash
--contigs '[20/A1-{prebundle_length}/0]' --replicate auto
# -> [20/A1-.../0 20/B1-.../0 ... 20/K1-.../0]
```

`auto` derives the chain count from the input structure (same source as `--symmetry auto`, which derives `c<n_chains>`); or pass an explicit integer.

### Symmetric diffusion: `--symmetry`

`--symmetry` sets RFdiffusion's `inference.symmetry`, turning on its **symmetric diffusion**. `auto` derives `c<n_chains>` from the input structure's chain count; any other value is passed verbatim (`c2`, `D4`, …). Omitted by default (no symmetry constraint).

This is orthogonal to `--replicate`, and the two are easy to confuse:

- `--symmetry` is a **diffusion constraint**. It changes what RFdiffusion generates (symmetry-enforced backbones).
- `--replicate` is a **contig-authoring convenience**. It only expands your `--contigs` string across chains before submission; it does not by itself make the diffusion symmetric.

They are commonly used together: `--replicate` writes out the per-chain contig, and `--symmetry` tells RFdiffusion to enforce the point group over it.

## Root vs. create

- **Create** (with `-t/--table`): one diffusion per ready row, inputs from `--input-column`. Each input PDB is renumbered per-chain at submit time — RFdiffusion's continuous cross-chain numbering would otherwise break contig/symmetry parsing.
- **Root** (no `-t`): a single design group. Pass `--input-pdb` to diffuse one structure not yet in any table (motif / partial), or omit it for pure de-novo. `--input-pdb` is root-only.

## How the array is distributed

The submitter writes **one sub-manifest per array task**; the `.sh` task script reads its rows and launches them on the task's single GPU. Two levers shape the run, and they load the model differently:

| Lever | Effect | Model load |
| --- | --- | --- |
| `--num-designs N` | One `run_inference.py` process emits N designs from an input. | **Loaded once** for all N. |
| `--per-card N` | Splits the array task into N **lanes** launched **concurrently** on its one GPU (they time-share it). | Each design is its own process → its own load. Scale `--mem`/`-c` and watch VRAM. |
| `--shard-size N` | Each lane runs N designs **in series**, so one array task holds `per-card × shard-size` designs. | Each design is still its own process → its own load. Memory-safe: no extra concurrency. |

The model-reload cost is paid **per process, not per design**: raise `--num-designs` to amortize one load over many designs from the same input, reach for `--per-card` only to saturate a GPU that a single diffusion leaves idle, and use `--shard-size` to cut the number of array tasks (queue churn) without adding VRAM pressure. E.g. `--per-card 2 --shard-size 5` runs 10 designs per task as 2 concurrent lanes of 5. Everything runs within one `--time` budget, so size them so the packed task finishes inside the walltime (override per run with `-t`).

## What to read on the rows

Besides `iteration` and `status`, each row says how much of the design the model
actually invented:

| Column | What it holds |
| --- | --- |
| `length` | residues per chain, in file order, joined with `;` |
| `contig` | the contig this design was built from |
| `motif_length` | residues kept from the input |
| `diffused_length` | the rest of the measured design: what the model invented |
| `n_diffused_segments` | how many separate runs those are |
| `seg<k>_chain` / `seg<k>_start` / `seg<k>_end` | where run *k* sits: 1-based positions along its output chain, in file order, `k = 1..n` with no padding |

All of it is exact, including when the contig sampled a length range: the numbers are
read from what the tool itself recorded about the finished design, not derived from
the contig that was asked for. The `seg<k>_*` columns are integers, so a downstream
`{expr}` can read a start or an end straight out of the table — for example to fix
everything *but* the diffused loops in ProteinMPNN.

`length` joins chains with `;` rather than `/`: `N/A` and `n/a` are pandas NA tokens
and `N` and `A` are ordinary chain ids, so a two-chain length joined with `/` could
read back out of the TSV as `NaN`. Rows collected before this change keep their old
`/` values until the leaf is re-collected.

These come from the `<name>_<i>.trb` RFdiffusion writes beside every PDB. `contig` is
its `sampled_mask`, the contig *after* sampling (a `44` submitted appears as `44-44`),
and the motif comes from its `mask_1d` — one flag per residue over the whole design.

> `.trb` also carries `con_hal_pdb_idx`, which looks like the obvious source but
> numbers residues **globally across the design**: in a 12-chain oligomer chain B's
> motif runs 122-242 while the output PDB restarts every chain at 1. Reading those as
> PDB residue numbers reports every chain but the first as fully diffused.

A design whose `.trb` is absent or unreadable — one `sapia clean` retired, say — just
keeps its other columns.

## Other overrides

`--symmetry` (see [above](#symmetric-diffusion---symmetry)), `--partial-T`, `--num-designs`, `--ckpt`, Hydra `--config-name` / `--config-dir`, and repeatable `--set key=value` (the escape hatch for any option without a dedicated flag). Each is appended to `run_inference.py` only when set.

## Example

```bash
# partial-symmetric diffusion of existing table rows
sapia run rfdiffusion outputs/RUN --table table \
    --contigs '[A1-{prebundle_length}/0 B1-{prebundle_length}/0]' \
    --symmetry auto --partial-T 20 --num-designs 10 \
    --ckpt "$RFDIFFUSION/models/Complex_base_ckpt.pt"
```
