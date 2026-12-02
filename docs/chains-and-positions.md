# Chains and positions

Two small mini-languages run through the whole workbench: one names **chains**, the other names **residues within a chain**. They are the same grammar everywhere — one parser, shared by every tool that takes them — so learning them once covers ProteinMPNN, AlphaFold3, Boltz, ColabFold and OpenFold3.

This page is the reference. The per-tool pages show them in use.

## Where chain letters come from

A row of the table holds **one sequence, which is the whole complex**. Chains are written in the ProteinMPNN format: one string, segments joined by `/`.

```
SLEELLKKAEELLKKNPND/SLEELLKKAEELLKKNPND/MKWVTFISLLFLFSSAYS
```

| Segment | Chain | Sequence |
| --- | --- | --- |
| 1st | **A** | `SLEELLKKAEELLKKNPND` |
| 2nd | **B** | `SLEELLKKAEELLKKNPND` |
| 3rd | **C** | `MKWVTFISLLFLFSSAYS` |

Letters are **positional, not labels carried over from a PDB**, so they shift if the sequence does. A sequence with no `/` is chain A on its own.

## Naming chains

`:` is an inclusive range, `,` separates. That is the whole language.

| Spec | Chains |
| --- | --- |
| `A` | A |
| `A,C` | A, C |
| `A:D` | A, B, C, D |
| `A:C,E` | A, B, C, E |
| *(empty)* | all of them |

It is used by every flag that names chains — `--chains`, `--chains-to-design`, `--msa-empty-chains`, the `CHAINS=PATH` half of `--msa-file`, and the keys of a `--chain-spec` file. Asking for more chains than a design has is not an error on the predictors' `--chains`: letters past the end are simply dropped, so `A:Z` on a 3-chain design gives A, B, C.

## Naming positions

Two separators, and they are not interchangeable:

- **`/` breaks chains.** Each group lines up with one chain, in order.
- **`,` breaks fragments** within a chain. Kept fragments are concatenated.
- **`start:end`** is inclusive. A bare number is one position.

Positions are **1-indexed within each chain**, not original PDB numbering.

Worked on a two-chain design, `A=ABCDEFGHIJ` and `B=KLMNOPQRST`:

| Spec | Result |
| --- | --- |
| `2:4` | `A: BCD`, `B: LMN` — one group applies to every chain |
| `2:4/6:8` | `A: BCD`, `B: PQR` — one group per chain |
| `1:3,8:10` | `A: ABCHIJ` — two fragments, concatenated |
| `5:` | `A: EFGHIJ` — open end, against the chain length |
| `:3` | `A: ABC` |
| `:` | the whole chain |
| `3,2,1` | `A: CBA` — see the warning below |

⚠️ **Order is preserved and duplicates are kept.** `3,2,1` really does reverse the chain. That exists for ProteinMPNN's tied-position lists, where the order carries meaning; on a predictor it is almost always a typo that silently scrambles the sequence.

An out-of-range endpoint, or a group count that fits neither rule, is refused when you submit rather than inside a task:

```
design 'd0': position '2:40' is out of bounds for a chain of length 10
             (positions are 1..10)
design 'd0': --positions has 2 chain groups but 1 chains are selected
             (use '/' per chain, or one group to apply to all)
```

## `{...}` islands

Both languages take `{...}` islands, resolved **per design** against that design's row and its ancestors: integers, bare column names, `<table>.<column>` to pin one table of the lineage, and `+ - * //`. So a position can follow a column:

```bash
--positions "{motif_start}:{motif_end}"
# a design with motif_start=3, motif_end=6 -> residues 3..6
# a design with motif_start=5, motif_end=8 -> residues 5..8
```

This is the same mechanism as RFdiffusion3's `--extra-spec` and the predictors' `--chain-spec`. See [Lineage and tables](lineage-and-tables.md) for how a column is found.

## Which tool uses which

| Tool | Chains | Positions |
| --- | --- | --- |
| AlphaFold3, Boltz, ColabFold, OpenFold3 | `--chains` | `--positions` — slices each chain down to the residues to fold |
| ProteinMPNN | `--chains-to-design` | `--fixed-positions`, `--tied-positions` — which residues to hold or tie |

⚠️ **One difference worth knowing.** A *single* position group means something different on each side:

- **Predictors** broadcast it to every selected chain, always. `--positions 2:4` slices all of them.
- **ProteinMPNN** replicates it only under `--symmetry`, where one group describes one asymmetric unit. Without `--symmetry` it wants one group per designed chain, and fewer is an error on ProteinMPNN's own side.

So `--positions 2:4` and `--fixed-positions 2:4` do not mean the same thing on a 4-chain design. That is deliberate — `--symmetry` is where "one asymmetric unit" gets declared — but it is easy to forget.

## Two bases in play

`--positions` is **1-based**. AlphaFold3's `queryIndices` and `templateIndices`, in a `--chain-spec` file, are AF3's own **0-based** indices. `a:b` is inclusive at both ends in either case; only the base differs.

And if you slice with `--positions`, **the sliced sequence is what gets folded** — so a chain spec's `queryIndices` index into the slice, not the original chain. Combining the two means counting on the post-slice sequence.
