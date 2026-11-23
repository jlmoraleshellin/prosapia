# Using AlphaFold3

`sapia run alphafold3` folds the sequences in a table. It writes one AF3 JSON input per design, groups them into shard directories and runs one array task per shard, each folding a whole shard through `--input_dir`.

`sapia run alphafold3 --help` is the authoritative flag list; this page covers the part that isn't obvious: how a design's chains become AF3 *entities*, what you can tell AF3 about each one, and why an alignment is checked before anything is submitted.

## Chains and entities

A design's sequence is ProteinMPNN's `/`-chainbreak form, so segment *i* is chain letter `chr(ord('A') + i)` — the first segment is `A`. `--chains` narrows which of them to fold (chain mini-language: `A:D` is a range, `A,C` a list), and `--positions` slices each chain down to the residues you want.

AF3 doesn't take chains, it takes **entities**: chains that share an identical sequence collapse into one entity with a multi-letter `id` (a homo-oligomer), and distinct sequences become separate entities (a hetero-oligomer). This matters for everything below, because **an MSA or template policy belongs to an entity, not a chain**. Naming only some of the chains that share a sequence is an error, not a half-applied policy:

```
design 'd0': chains A,B share one sequence and therefore form a SINGLE
AlphaFold3 entity, which can only have one MSA/template policy.
```

Give them one policy together (`--msa-file A,B=t.a3m`) or name none of them.

## Telling AF3 what to search

By default AF3 searches every chain, which needs the genetic databases. Four flags decide per chain instead; a chain no flag names is still searched.

| Flag | Meaning |
| --- | --- |
| `--no-msa` | Every chain gets an empty MSA and no templates. Rules out all the flags below. |
| `--msa-empty-chains B` | Only the named chains do. For a de-novo binder complex, name the **binder**: the natural target is still searched. |
| `--msa-file A:C=t.a3m` | The named chains read that A3M, copied into the run. Repeatable. |
| `--paired-msa-file A:C=p.a3m` | A paired A3M for chains that already have an unpaired one. Repeatable. |
| `--chain-spec FILE` | Anything the others don't reach, in AF3's own field names — see below. |

AF3 rejects an entity whose unpaired MSA, paired MSA and templates are only *partly* given, so whatever you set, the tool fills the rest in as empty. A chain you say nothing about is left out entirely, which is what leaves it to be searched.

That distinction drives the data pipeline too: the task script passes `--norun_data_pipeline` only when **every** chain in a shard has a policy. AF3 checks that the databases exist whenever the pipeline is on, so a database-free setup needs every chain covered — `--msa-empty-chains B` alone still needs the databases for the rest.

## The chain spec: `--chain-spec`

A flag per AF3 field doesn't scale, and templates in particular want to sit next to the alignment they go with. `--chain-spec` points at a **YAML or JSON** file mapping chains to AF3's own entity fields — `unpairedMsaPath`, `pairedMsaPath`, `templates`, and anything else AF3 accepts there:

```yaml
# keys use the chain mini-language; values are AF3's own field names
A:L:
  unpairedMsaPath: refs/hairpin.a3m        # relative: resolved against this file
  templates:
    - mmcifPath: refs/slyb_59_107.cif
      queryIndices: [58, 59, 60]
      templateIndices: [0, 1, 2]
```

Every file it names is copied into the run, exactly as the flags' files are, so the JSONs reference staged copies and the run stays self-contained.

**A key is one policy for all its chains.** `A:D` stages its files once, under the whole group, and gives the four chains the same policy — which is what lets them collapse into one entity. The corollary is the entity rule again: a key must not split chains that share a sequence.

The spec and the flags can cover different fields of one chain — an `--msa-file` alignment with templates from the spec, say — but **each field comes from exactly one source**. Setting a chain's `unpairedMsaPath` in both is an error naming both, and so is giving a spec entry to a chain that `--msa-empty-chains` already emptied.

A chain given `templates` but no MSA policy is refused rather than quietly folded from an empty alignment: add an `unpairedMsaPath`, or `--msa-empty-chains` for it if that is what you meant.

### `{expr}` placeholders, per design

The spec's **string** values may embed `{expr}` islands, resolved per design up the table lineage, the same ones [RFdiffusion3's `--extra-spec`](rfdiffusion3.md#extra-spec-fields---extra-spec) takes: integers, bare column names, `table.column`, and `+ - * //`. So one file can hand each design its own alignment:

```yaml
A:
  unpairedMsaPath: "msas/bundle{bundle_id}.a3m"
```

Each distinct path is staged once, however many designs resolve to it. A column that doesn't resolve fails the submit rather than that one design.

### Template indices

An island substitutes into a *string*, so a resolved `{expr}` inside `queryIndices` would be `"195"`, not `195` — and AF3 wants integers. So the two index fields take one of three forms, and are normalised to a plain list of ints before the JSON is written:

```yaml
queryIndices: [58, 59, 60]                                 # ints, as AF3 takes them
queryIndices: "50:93"                                      # an inclusive lo:hi range
queryIndices: "50:93,{prefix_length+83}:{prefix_length+126}"   # and per design
templateIndices: "0:43,44:87"
```

**These are AF3's own 0-based indices**, not the 1-based positions `--positions` takes — `a:b` is inclusive at both ends in either case, but the base differs. Two things are checked at submit time: the two lists have to be the same length, since AF3 pairs them one to one, and a `queryIndices` value has to land inside the chain being folded, which catches a register error before it reaches a container.

## The alignment has to match the chain

AF3 requires the first row of an MSA to be the sequence it is folding, and dies otherwise:

```
ValueError: First MSA sequence ... is not the query_sequence
```

That is a run-time failure in a task log, hours after submitting. So every A3M the flags or the spec name is read while the manifest is built and compared against the chain it was given to, and a mismatch stops the submit:

```
design 'd0': the unpairedMsaPath given for chain A has a different query from
the chain itself (alignment 49 residues, chain 121). AF3 requires the first row
of an MSA to be the chain's own sequence.
```

**The limitation this exposes:** an alignment built for a 49-residue motif cannot be used on a 121-residue design that merely *contains* that motif. Fitting one onto the other — rewriting the first row to the full chain and padding the homologs with gaps outside the motif — is not implemented. Until it is, give AF3 an alignment of the whole chain, or `--msa-empty-chains` for it.

A *template* of a motif inside longer designs does work, because its offset is yours to write: put the per-design offset in `queryIndices` as a `{expr}` range, as above.

## How the array is distributed

`--shard-size` (default 10) JSONs go into each `af3_shards/shard_<i>/`, and one array task folds one shard, in series, on its GPU. Results land in `results_shard_<i>/<design>/`, which is what `sapia collect alphafold3` reads back.

Staged inputs sit beside them under the submission dir: `af3_inputs/` (one JSON per design, the audit trail of what each chain was given), `af3_msas/`, `af3_paired_msas/` and `af3_templates/`.
