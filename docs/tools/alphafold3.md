# Using AlphaFold3

`sapia run alphafold3` folds every sequence in a table and `sapia collect alphafold3` reads the results back.

**Nothing is searched unless you ask.** By default each chain is folded from its sequence alone — no alignment, no template, and no genetic databases needed. That suits de-novo work, which is most of what this runs on. Everything below is how to ask for more.

## One row, one complex

A row of the table holds **one sequence, which is the whole complex**. Chains are written in the ProteinMPNN format: one string, segments joined by `/`. So this cell

```
SLEELLKKAEELLKKNPND/SLEELLKKAEELLKKNPND/MKWVTFISLLFLFSSAYS
```

is a three-chain complex, and the letters come from the order the segments appear in:

| Segment | Chain | Sequence |
| --- | --- | --- |
| 1st | **A** | `SLEELLKKAEELLKKNPND` |
| 2nd | **B** | `SLEELLKKAEELLKKNPND` |
| 3rd | **C** | `MKWVTFISLLFLFSSAYS` |

Every `--chains`, `--msa-file A=...` and chain-spec key below refers to those letters. They are positional, not labels carried over from a PDB, so they shift if the sequence does. A single sequence with no `/` is simply chain A on its own.

`--chains A:B` folds only part of the complex, and `--positions 20:95` trims each chain down to the residues you care about. Both take the mini-languages described in **[Chains and positions](../chains-and-positions.md)** — `:` for an inclusive range, `,` for a list, `/` to say something different per chain, and `{...}` to let a table column decide.

## Find your case

| You have | You want | Jump to |
| --- | --- | --- |
| A de-novo design, nothing natural in it | Fold it as is | [Plain de novo](#plain-de-novo) |
| A de-novo binder against a natural target | An MSA for the target only | [Binder and target](#binder-and-target) |
| Designs built on a known structure | That structure as a template | [A template for the design](#a-template-for-the-design) |
| A motif with both a family alignment and a solved structure | Both, on the same chain | [An alignment and a template](#an-alignment-and-a-template) |
| A motif grafted into designs of different lengths | The template to follow each design | [A motif that moves](#a-motif-that-moves) |
| One alignment per design, chosen by a column | Each design to read its own | [An alignment per design](#an-alignment-per-design) |
| Natural or redesigned natural proteins | AF3 to search everything | [Search everything](#search-everything) |

---

## Plain de novo

A 4-chain homo-oligomer you designed from scratch. There is nothing to align it to, so don't.

```bash
sapia run alphafold3 <run_dir> -t table1
```

The four chains share a sequence, so AF3 folds them as one entity:

```json
{"protein": {"id": ["A", "B", "C", "D"],
             "sequence": "SLEELLKKAEELLKK...",
             "unpairedMsa": "", "pairedMsa": "", "templates": []}}
```

No databases are read, so this works on a machine that has none.

## Binder and target

Chain A is a natural target, chain B the binder you designed. The target has real homologs and benefits from an MSA; the binder has none.

```bash
sapia run alphafold3 <run_dir> -t table1 --search-msa --msa-empty-chains B
```

`--search-msa` turns the search on for everything, and `--msa-empty-chains` carves the binder back out. This is the one case that needs the genetic databases, since A is actually searched.

If you already have the target's alignment on disk, use it instead and stay database-free:

```bash
sapia run alphafold3 <run_dir> -t table1 --msa-file A=target.a3m
```

## A template for the design

Your designs were built on a scaffold and you want AF3 to see it. Templates go in a **chain spec** — a small YAML file naming chains on the left and AF3's own fields on the right:

```yaml
# scaffold.yaml
A:D:
  templates:
    - mmcifPath: scaffold.cif
      queryIndices: "0:55"        # which residues OF THE DESIGN
      templateIndices: "0:55"     # which residues OF THE CIF
```

```bash
sapia run alphafold3 <run_dir> -t table1 --chain-spec scaffold.yaml
```

`A:D` means A, B, C and D together — one key is one policy for all its chains, which is what keeps the four-chain entity intact. `scaffold.cif` is resolved relative to `scaffold.yaml` and copied into the run, so the run stays self-contained.

`a:b` is an inclusive range and expands to a full list for you. **These are AF3's own 0-based indices** — a 56-residue chain is `0:55`. That differs from `--positions`, which is 1-based.

## An alignment and a template

Nothing says a chain gets one or the other. A motif with both a family alignment and a solved structure is the case this was built for, and both go in the same entry:

```yaml
# hairpin.yaml
A:
  unpairedMsaPath: hairpin.a3m
  templates:
    - mmcifPath: hairpin.cif
      queryIndices: "0:48"
      templateIndices: "0:48"
```

```bash
sapia run alphafold3 <run_dir> -t table1 --chain-spec hairpin.yaml
```

Or split them — alignment on the command line, template in the file:

```bash
sapia run alphafold3 <run_dir> -t table1 --msa-file A=hairpin.a3m --chain-spec templates.yaml
```

Both produce the identical input. Flags and spec can cover *different* fields of one chain; what you can't do is set the *same* field from both, and saying so is an error that names both sources.

### Flag or spec?

| | Reach for |
| --- | --- |
| One alignment, same for every design, one or two chains | the flag — `--msa-file A=t.a3m` beats writing a YAML file |
| Anything involving templates | the spec — there is no template flag |
| A path that changes per design | the spec — `{...}` only resolves there |
| An alignment and a template on one chain | the spec, so they stay together |

## A motif that moves

The real reason the chain spec exists. Your designs all embed the same 49-residue hairpin, but at a different offset in each, because the chains differ in length. A column on the table (say `prefix_length`) knows that offset, so write it into the indices:

```yaml
# hairpin.yaml
A:D:
  templates:
    - mmcifPath: hairpin.cif
      queryIndices: "{prefix_length}:{prefix_length+48}"
      templateIndices: "0:48"
```

```bash
sapia run alphafold3 <run_dir> -t table1 --chain-spec hairpin.yaml
```

`{...}` is resolved per design against that design's row and its ancestors — integers, column names, `table.column`, and `+ - * //`. The same islands [RFdiffusion3's `--extra-spec`](rfdiffusion3.md#extra-spec-fields---extra-spec) takes.

Get the offset wrong and you hear about it at submit time, not three hours into a task:

```
--chain-spec: a template for chain(s) ABCD names query indices 83..131, but the
chain is 121 residues. queryIndices are AF3's own 0-based positions in the chain
being folded, so they have to fall in 0..120.
```

## An alignment per design

Same idea, applied to a path. If each design belongs to a bundle with its own alignment:

```yaml
# msas.yaml
A:
  unpairedMsaPath: "msas/bundle{bundle_id}.a3m"
```

```bash
sapia run alphafold3 <run_dir> -t table1 --chain-spec msas.yaml
```

Each distinct file is copied into the run once, however many designs point at it.

⚠️ **The alignment's first row must be the chain's own sequence.** AF3 requires it. An alignment of a 49-residue motif cannot be used on a 121-residue design that merely contains that motif — fitting one onto the other isn't implemented. A mismatch stops the submit and tells you both sequences. Use a whole-chain alignment, or leave the chain empty and give it a template instead.

## Search everything

Natural proteins, or redesigned natural ones, where you want AF3 to do what it does out of the box:

```bash
sapia run alphafold3 <run_dir> -t table1 --search-msa
```

Needs the genetic databases. AF3 then searches both alignments and templates for every chain you haven't spoken for.

---

## Entities

Chains are what you write; entities are what AF3 folds. **Chains with an identical sequence become one entity** with a multi-letter id — the three-chain example above is two entities, `[A, B]` and `[C]` — and an entity has exactly one MSA/template policy. So you name all the chains of one or none of them:

```
design 'd0': chains A,B share one sequence and therefore form a SINGLE
AlphaFold3 entity, which can only have one MSA/template policy.
```

Fix it by naming them together — `--msa-file A,B=t.a3m`, or one `A,B:` key in the spec.

## Flags

| Flag | What it does |
| --- | --- |
| `--search-msa` | AF3 searches alignments and templates for every chain that has none of its own. **Needs the databases.** |
| `--msa-empty-chains B` | Keeps the named chains out of that search. Pointless on its own, so it needs one of the others beside it. |
| `--msa-file A:C=t.a3m` | An A3M for the named chains. Repeatable. |
| `--paired-msa-file A:C=p.a3m` | A paired A3M, for chains that already have an unpaired one. Repeatable. |
| `--chain-spec FILE` | A YAML/JSON file of AF3's own fields, per chain: alignments, templates, or both. The only route to templates, and the only one whose values can vary per design. |
| `--chains`, `--positions` | Which chains and residues to fold at all. |
| `--shard-size`, `--model-seeds` | How many designs per task, and the seeds. |

Chain lists use the same mini-language everywhere: `A` one chain, `A,C` a list, `A:D` an inclusive range.

A field comes from exactly one place. Setting a chain's `unpairedMsaPath` with both `--msa-file` and the spec is an error naming both; the flags and the spec covering *different* fields of one chain is fine and common.

## Where things land

Under the submission dir: `af3_inputs/` holds one JSON per design — the record of exactly what each chain was given, worth a look when a result surprises you. Copied files sit in `af3_msas/`, `af3_paired_msas/` and `af3_templates/`, and the sharded inputs in `af3_shards/`. Results land in `results_shard_<i>/<design>/`.
