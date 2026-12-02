# Using Boltz

`sapia run boltz` folds every sequence in a table and `sapia collect boltz` reads the results back.

**Nothing is searched unless you ask.** By default each chain is folded from its sequence alone — `msa: empty`, no template, no network. That suits de-novo work, which is most of what this runs on. Everything below is how to ask for more.

It works the same way as [AlphaFold3](alphafold3.md), so the two are easy to swap. Where they differ is noted as it comes up.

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
| One alignment per design, chosen by a column | Each design to read its own | [An alignment per design](#an-alignment-per-design) |
| Natural or redesigned natural proteins | Boltz to search everything | [Search everything](#search-everything) |

---

## Plain de novo

A 4-chain homo-oligomer you designed from scratch. There is nothing to align it to, so don't.

```bash
sapia run boltz <run_dir> -t table1
```

The four chains share a sequence, so boltz folds them as one entity:

```yaml
version: 1
sequences:
- protein:
    id: [A, B, C, D]
    sequence: SLEELLKKAEELLKK...
    msa: empty
```

No network is used, so this works offline.

## Binder and target

Chain A is a natural target, chain B the binder you designed. The target has real homologs and benefits from an MSA; the binder has none.

```bash
sapia run boltz <run_dir> -t table1 --use-msa-server --msa-empty-chains B
```

`--use-msa-server` turns the search on for everything, and `--msa-empty-chains` carves the binder back out.

If you already have the target's alignment on disk, use it instead and stay offline:

```bash
sapia run boltz <run_dir> -t table1 --msa-file A=target.a3m
```

## A template for the design

Your designs were built on a scaffold and you want boltz to see it. Templates go in a **chain spec** — a small YAML file naming chains on the left and boltz's own fields on the right:

```yaml
# scaffold.yaml
A:D:
  templates:
    - cif: scaffold.cif
```

```bash
sapia run boltz <run_dir> -t table1 --chain-spec scaffold.yaml
```

```yaml
# what comes out
version: 1
sequences:
- protein:
    id: [A, B, C, D]
    sequence: SLEELLKKAEELLKK...
    msa: empty
templates:
- cif: <submission>/boltz_templates/ABCD_scaffold.cif
  chain_id: [A, B, C, D]
```

`A:D` means A, B, C and D together — one key is one policy for all its chains, which is what keeps the four-chain entity intact. `scaffold.cif` is resolved relative to `scaffold.yaml` and copied into the run, so the run stays self-contained.

Two things to notice. Boltz takes `templates:` at the **top level** rather than inside the entity, so your entry is written out there with `chain_id` filled in from the key you put it under — which is why you don't write `chain_id` yourself. And unlike AF3, **boltz needs no index map**: it aligns the template to the chain itself. A motif grafted into designs of different lengths just works here, where AF3 needs the offset spelled out per design.

Add `template_id: A` to pick a chain out of a multi-chain cif. Anything else boltz accepts in a template entry passes through untouched.

## An alignment and a template

Nothing says a chain gets one or the other. A motif with both a family alignment and a solved structure is the case this was built for, and both go in the same entry:

```yaml
# hairpin.yaml
A:
  msa: hairpin.a3m
  templates:
    - cif: hairpin.cif
```

```bash
sapia run boltz <run_dir> -t table1 --chain-spec hairpin.yaml
```

Or split them — alignment on the command line, template in the file:

```bash
sapia run boltz <run_dir> -t table1 --msa-file A=hairpin.a3m --chain-spec templates.yaml
```

Both produce the identical input. Flags and spec can cover *different* fields of one chain; what you can't do is set the *same* field from both, and saying so is an error that names both sources.

### Flag or spec?

| | Reach for |
| --- | --- |
| One alignment, same for every design, one or two chains | the flag — `--msa-file A=t.a3m` beats writing a YAML file |
| Anything involving templates | the spec — there is no template flag |
| A path that changes per design | the spec — `{...}` only resolves there |
| An alignment and a template on one chain | the spec, so they stay together |

## An alignment per design

If each design belongs to a bundle with its own alignment, put the column in the path:

```yaml
# msas.yaml
A:
  msa: "msas/bundle{bundle_id}.a3m"
```

```bash
sapia run boltz <run_dir> -t table1 --chain-spec msas.yaml
```

`{...}` is resolved per design against that design's row and its ancestors — integers, column names, `table.column`, and `+ - * //`. The same islands [RFdiffusion3's `--extra-spec`](rfdiffusion3.md#extra-spec-fields---extra-spec) takes. Each distinct file is copied into the run once, however many designs point at it.

You can also write `msa: empty` in the spec, which is boltz's own way of saying "fold this one without an alignment" — the same thing `--msa-empty-chains` does, in the file rather than on the command line.

⚠️ **The alignment's first row must be the chain's own sequence.** An alignment of a 49-residue motif cannot be used on a 121-residue design that merely contains that motif — fitting one onto the other isn't implemented. A mismatch stops the submit and tells you both sequences. Use a whole-chain alignment, or leave the chain empty and give it a template instead, which boltz handles well.

## Search everything

Natural proteins, or redesigned natural ones, where you want boltz to do what it does out of the box:

```bash
sapia run boltz <run_dir> -t table1 --use-msa-server
```

Every chain that has no alignment of its own gets searched against the MSA server.

---

## Entities

Chains are what you write; entities are what boltz folds. **Chains with an identical sequence become one `- protein:`** with a multi-letter id — the three-chain example above is two entities, `[A, B]` and `[C]` — and an entity has exactly one MSA/template policy. So you name all the chains of one or none of them:

```
design 'd0': chains A,B share one sequence and therefore form a SINGLE boltz
entity, which can only have one MSA/template policy.
```

Fix it by naming them together — `--msa-file A,B=t.a3m`, or one `A,B:` key in the spec.

## Flags

| Flag | What it does |
| --- | --- |
| `--use-msa-server` | Boltz searches an alignment for every chain that has none of its own. |
| `--msa-empty-chains B` | Keeps the named chains out of that search. Pointless on its own, so it needs one of the other three beside it. |
| `--msa-file A:C=t.a3m` | An A3M for the named chains. Repeatable. |
| `--chain-spec FILE` | A YAML/JSON file of boltz's own fields, per chain: alignments, templates, or both. The only route to templates, and the only one whose values can vary per design. |
| `--chains`, `--positions` | Which chains and residues to fold at all. |
| `--shard-size`, `--devices` | How many designs per task, and how many GPUs each task spreads over. |

Chain lists use the same mini-language everywhere: `A` one chain, `A,C` a list, `A:D` an inclusive range.

A field comes from exactly one place. Setting a chain's `msa` with both `--msa-file` and the spec is an error naming both; the flags and the spec covering *different* fields of one chain is fine and common.

## Where things land

Under the submission dir: `boltz_inputs/` holds one YAML per design — the record of exactly what each chain was given, worth a look when a result surprises you. Copied files sit in `boltz_msas/` and `boltz_templates/`, and the sharded inputs in `boltz_shards/`.
