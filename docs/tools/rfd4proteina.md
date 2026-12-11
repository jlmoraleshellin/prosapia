# Using RFD4-Proteina

`sapia run rfd4proteina` generates designs with RFD4-Proteina, spawning a new child table. Two things set it apart from RFdiffusion3. It **co-designs sequence and all-atom structure in one pass** — the output CIF carries side chains and residue identities, not a poly-glycine backbone. And the design problem lives in a *condition spec*: a YAML/JSON file whose top-level keys are design names and whose values say which structure to read (`input`), which of its residues to keep (`contig`, which `--contig` can overwrite for every key) and what to tell the model about them (`conditions`). You pick binder, motif scaffold or refinement with the spec, not with a mode flag.

Input is **CIF only**. A PDB column is never converted and the tool does not check it (upstream rejects PDB).

`sapia run rfd4proteina --help` is the authoritative flag list; this page covers what isn't obvious: the spec and its numbering trap, root vs child runs, how the array is distributed, and which columns to read first.

> **Status: no verification run is recorded on this page.** The tool has run on real data, but nothing below has been confirmed against a real output under a verification label. The open items are: whether output chain ids come back as `auth_asym_id` (so whether `designed_chain` really names the letter in the PDB); whether the `SA_SRC` token is the input residue number or the slot in the assembled design (`src_map`, `renumber_offset`); `chain_types` on a non-protein chain; whether the Modal image builds at all; and whether a generated design feeds back in cleanly as a child input. Upstream publishes no runtime and no cost; on VRAM it claims only "recommended >= 40 GB, smallest tested A100-40GB". Verify before relying on it.

## The spec

Three fields per design key: `input` (a path to `.cif`/`.bcif`/`.mmjson`, bare or `.gz`/`.gzip`/`.zst`, resolved **against the spec file's own directory**), `contig`, and `conditions`. A contig is one comma-separated string: `/0` breaks a chain, a bare number or range is an expandable (designed) segment whose length is drawn per design, and an alpha-leading token like `A17-131` preserves that range of the input.

`--contig STRING` overwrites the contig of every design key that runs, silently and unchecked (a key without one gains it, a YAML list is replaced); it is this same rfd4 syntax, not rfd3's. In a root run it is written into the staged copy of the spec (`<leaf>/submissions/<NN>/spec/spec.yaml`; your spec file is not modified) and `{expr}` is not resolved. In a child run it is set on the template *before* `{expr}` resolution, so islands are resolved per row. It may contain `@TARGET_SEGMENTS@`, still substituted by `--target-segments`.

The reliable per-submission record is that submission's staged `spec.yaml`: in a child run `template.<ext>` beside it is the unflagged template, and the submission's `meta.json` records the flags that run was submitted with.

Upstream's own PD-L1 binder example, which is the right first run:

```yaml
# a de-novo binder chain, a chain break, then the whole target chain A
pdl1_binder:
  input: 5o45_cropped.cif.zst
  contig: "50-120, /0, A17-131"
  conditions:
    C_CRDGRP:                                  # target backbone as one rigid group
      1:
        - select: "sel('A/*/*/[N,CA,C,O]') and not has_nan_coord()"
    C_SEQ:                                     # the target's sequence is known
      true:
        - select: "sel('A')"
    C_HOT:                                     # hotspots are ATOM-level, not a residue list
      true:
        - select: "sel('A/*/56/[CG,OH]')"
        - select: "sel('A/*/115/[CG,SD]')"
        - select: "sel('A/*/123/[CD2,OH]')"
```

A reserved top-level `global_args` key is merged into every design key, as upstream does.

**Residue ids in a spec are mmCIF `label_seq_id`, not `auth_seq_id`** — the numbering PyMOL hides unless you `set cif_use_auth, off`. Nothing here checks the frame: a contig in the wrong frame preserves other residues than the ones named, or upstream raises in the task `.err` when the span runs outside the chain, and a wrong-frame span that happens to sit inside the chain's label range is accepted silently.

**Every output chain is renumbered from 1, the target included.** A spec written against `A17-131` comes back as residues 1-115 of chain A, and every downstream residue index inherits that offset. `rfd4proteina_src_map` and `rfd4proteina_renumber_offset` carry the `SA_SRC` labels, the only route back to the input's numbers *if* those labels are input numbers; the collector's docstring says that was never confirmed on a real output.

## Root vs child

- **Root** (no `-t`): the spec carries its own `input` and every top-level key is a design problem. `--designs` selects a subset of keys, `--num-replicates` is the **total** per key, and `--num-jobs` splits those replicates over tasks. `{expr}` islands are not resolved — there is no lineage — so the braces reach upstream literally. Row names are `<prefix><design_key>_t<task>_<replicate>`.
- **Child** (`-t <table> -i <CIF column>`): the spec is a one-key **template** with **no** `input` (the row's `-i` column supplies it), instantiated once per ready row and named after it. `contig` and `conditions` may carry `{expr}` islands resolved on that row, `--num-replicates` is per row, and `--num-jobs` is ignored (the rows are the fan-out). Use `rfd4proteina_cif_path` as `-i`, never `rfd4proteina_path`, which is the converted PDB. Child rows are `<parent_row>_<replicate>`, so two child runs from one parent table into the same child table collide on row names — fork with `--table-label`.

```yaml
# child template: keep the parent design's preserved chain, build a new chain against it
rescaffold:
  contig: "60-80, /0, A1-{rfd4proteina_n_preserved_found}"
  conditions:
    C_CRDGRP:
      1:
        - select: "sel('A/*/*/[N,CA,C,O]') and not has_nan_coord()"
    C_SEQ:
      true:
        - select: "sel('A')"
```

That contig sizes the preserved range from the parent row's own file rather than from the crystal structure the parent was built from, which is the point — but it rests on two preconditions you must check on the parent generation first. One: the parent preserved exactly **one** chain, because `rfd4proteina_n_preserved_found` is the total over all of them; check that `rfd4proteina_src_map` names a single output chain. Two: that preserved chain is lettered `A` — **this is not verified against upstream**, it is simply the input's own chain id, so confirm `rfd4proteina_designed_chain` is *not* `A` on the parent before copying the template.

## How the array is distributed

One task is one `rfd4-generate` process, with its own fresh output directory and an explicit seed of `base + task_index`. An unset `--seed` draws a base once; it is recorded in the submission's `meta.json`, in manifest field 5 and in each task's log, but never in the table. Several design keys and several replicates inside one task share that one process, so the weights are loaded once for all of them.

| Lever | Mode | Effect | Model load |
| --- | --- | --- | --- |
| `--designs K1,K2` | root | Selects which spec keys run; each selected key gets its own tasks. | — |
| `--num-replicates N` | both | Root: the **total** per key, divided by `--num-jobs`. Child: N designs **per row**, so the run is rows x N. | — |
| `--num-jobs N` | root | Splits one key's replicates over N tasks (not clamped). Ignored in child mode. | **Once per task**, for that task's share. |
| `--shard-size N` | child | Packs N rows (design keys) into one task, run **in series** in one process. | **Once per task**, shared by its N rows. |

A child task therefore holds `--shard-size x --num-replicates` designs in series. Upstream publishes no per-design runtime, so size the shard from a measured run and raise `-T` to match.

## What to read on the rows

Read `rfd4proteina_status` first: `OK` is the only proof of success, and an error row carries every column as `NA` except `rfd4proteina_cif_path` where a file exists. A design whose task produced nothing at all becomes a single `<design>_failed` row. Nothing here checks numbering or preserved residues: `rfd4proteina_n_preserved_found` counts the residues carrying a preserved source label and is not compared with anything.

Then the design itself:

- `rfd4proteina_designed_chain` is the chain the model invented residues in, derived from the structure rather than assumed.
- `rfd4proteina_designed_sequence` and `rfd4proteina_designed_length` describe that whole chain (what a predictor folds), and `rfd4proteina_designed_generated` is just the invented part, smaller when a motif sits in the same chain. All three are `NA` unless exactly one chain was designed: with zero or several there is no single binder to hand downstream.
- `rfd4proteina_n_generated_segments` and `rfd4proteina_seg<k>_start` / `_end` (one pair per generated run, k = 1..n, no padding) say where along the designed chain the invented residues sit, as integers (1-based positions in file order) that a downstream `{expr}` can use — for example to build a ProteinMPNN `--fixed-positions` for the loops only.
- `rfd4proteina_src_map` and `rfd4proteina_renumber_offset` report the `SA_SRC` labels of the preserved residues.
- The whole-output columns `rfd4proteina_chains` / `_n_chains` / `_length` / `_chain_types` / `_n_atoms` join per-chain values with `;`, not `/`: `/` occurs inside pandas' default NA tokens (`N/A`, `n/a`), and `N` and `A` are ordinary chain ids, so a two-chain design joined with `/` would read back from the TSV as `NaN`.
- `rfd4proteina_sequence` is the exception: it joins chains with `/`, the separator ProteinMPNN writes and `seqjoin` parses, so it reads like `proteinmpnn_sequence`. That is safe here because a whole cell would have to *be* an NA token for the collision to bite -- two chains of a single residue each. Use `rfd4proteina_designed_sequence` to fold the designed chain alone; it is one chain and carries no separator.

**No column here says a design is good.** Metrics are forced off — they would need an AF2/AF3/OpenFold3 runtime this tool does not carry — so there is no confidence, designability or interface score, and the co-designed sequence is not independent validation of its own backbone. Confidence comes from a predictor step afterwards.

## Other overrides

`--seed` (base seed; task k runs with base + k), `--design-prefix` (prefixes root row names and child shard directories only), `--compile-model` (re-enables torch.compile, off by default because the warm-up cache dies with the container), `--no-prevalidate` (prevalidation is on by default and fails a bad spec before the first sample), `--quiet-model` (drops `verbose=true`, which is on so the per-design condition summary reaches the log — a condition matching zero atoms is not an error upstream), and repeatable `--set key=value` for any Hydra option without a flag.

`--set` values must contain no space (write `[a,b]`, never `[a, b]`). A key you name that is one of the tool's own overrides (`inference_experiment`, `metrics_tags`, `skip_existing`, `compress_outputs`, `save_chain_of_interest`, `verbose`, `prevalidate_inputs`, `compile_lengths`) replaces it, since Hydra refuses the same key twice; manifest field 8 of the submission is the record of what actually ran. `inputs`, `out_dir`, `subset_to_examples`, `num_replicates` and `seed` are fixed arguments of the task script and are not deduplicated (what Hydra does with a duplicate key is not established here). `skip_existing` is forced to `false` so prosapia's `--force` and label rules own the rerun contract.

**`partial_t` is a corruption level in (0,1), not Angstroms** — near 1 stays close to the input, the opposite direction and unit from rfd3's `--partial-t`. Partial diffusion is reachable only through `--set` (`generation.args.partial_t_backbone` / `partial_t_latent`, or `generation.args.partial_trajectory_fraction_steps`) and the tool checks none of its settings; a designed segment written as a length range is generated from scratch whatever `partial_t` is, so preserve the chain to be diffused with a contig range such as `A1-<n>` (a source reading, not confirmed on real output). **Symmetry is not supported** (upstream marks it planned).

## Backends

On Modal the weights live on a Volume mounted at `HF_HOME` (`sapia-rfd4proteina-hf`, renamable under `[modal.volumes]`). **Have a worker populate it once before the first run**: many containers racing to download the same 1.74 GB bundle at first use is the failure mode to avoid.

On SLURM, point `[activation] rfd4proteina` in `prosapia.toml` at a script that puts `rfd4-generate` on `PATH` — see [Configuration](../configuration.md). `RFD4PROTEINA_BIN` overrides the binary name if yours is installed under a different one.

## Examples

```bash
# first run: the PD-L1 binder spec, 4 designs over 2 tasks
sapia run rfd4proteina outputs/RUN --spec specs/pdl1.yaml \
    --num-replicates 4 --num-jobs 2 -e modal
```

```bash
# child run: one template per row of a previous rfd4proteina table, 4 rows per task
sapia run rfd4proteina outputs/RUN -t table1 -i rfd4proteina_cif_path \
    --spec specs/rescaffold_template.yaml \
    --num-replicates 4 --shard-size 4 -e modal -T 06:00:00
```

```bash
# the contig from the flag instead of the spec, forked into its own child table;
# in a child run its {expr} islands are resolved per row
sapia run rfd4proteina outputs/RUN -t table1 -i rfd4proteina_cif_path \
    --spec specs/rescaffold_template.yaml \
    --contig '60-80, /0, A1-{rfd4proteina_n_preserved_found}' \
    --table-label c1 -e modal
```
