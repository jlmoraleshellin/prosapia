#!/usr/bin/env python3
"""
Run AlphaFold3 predictions on the sequences in a table.

Creates individual AF3 JSON input files, groups them into shard directories, and
submits one task per shard (each task runs AF3 on a whole shard via ``--input_dir``).

Chains are derived per-sequence from the MPNN chainbreak syntax (``/``-separated
chains): chains sharing a sequence collapse into one homo-oligomer entity, distinct
sequences become separate hetero-oligomer entities. ``--chains`` narrows which
chains to predict (mini-language, e.g. ``A:D``).

MSAs and templates: by default nothing is searched -- every chain gets an empty
MSA and no templates, which needs no genetic databases. An alignment is opt-in
(letters are positional in the chainbreak sequence, first segment is A):

- ``--search-msa``: AF3's data pipeline searches every chain that has no MSA of
  its own. Needs the genetic databases.
- ``--msa-empty-chains B``: the named chains stay empty, so the rest are still
  searched -- the natural target gets an MSA while a de-novo binder does not.
- ``--msa-file A=a.a3m``: the named chains read that A3M, copied into the run.
  ``--paired-msa-file`` adds a paired A3M for chains that already have one.
- ``--chain-spec file.yaml``: a mapping of chains to AF3's own entity fields
  (``unpairedMsaPath``, ``pairedMsaPath``, ``templates``), the place for anything
  the flags don't reach. Its string values may embed ``{expr}`` placeholders
  resolved per design up the lineage, so one file can hand each design its own
  alignment or template. Files it names are copied into the run.

AF3 rejects a chain whose unpaired MSA, paired MSA and templates are only partly set,
so every policy written here sets all three. Chains sharing a sequence are one AF3
entity and must get the same policy: name them together (``--msa-file A:C=t.a3m``).

An alignment whose first row isn't the chain's own sequence is AF3's most common
run-time failure, so it is refused here instead, at submit time.

Manifest layout: the shard directory plus an ``extra`` field holding the
``run_alphafold.py`` data-pipeline option: ``--norun_data_pipeline`` when every chain
in the shard has a policy, else ``--run_data_pipeline``. AF3 checks that the databases
exist whenever the pipeline is on, so a database-free run needs the former.

Usage:
    sapia run alphafold3 outputs/20260420_123035_grow_hairpin --table table1
    sapia run alphafold3 <run_dir> -t table1 --msa-file A:C=/runs/htnf.a3m --msa-empty-chains D
"""

import json
import string
from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path
from shutil import copy2, rmtree
from typing import Any, cast

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.data_manager import LookupFn
from prosapia.utils import (
    ChainSpec,
    add_chains_and_positions_args,
    build_chain_map,
    check_msa_queries,
    expand_chain_spec,
    group_by_sequence,
    load_chain_spec,
    parse_chains_path,
    resolve_tree,
    set_field,
    spec_path,
    stage,
)
from prosapia.errors import SapiaError

AF3_NAME_CHARS = frozenset(string.ascii_letters + string.digits + "_-.")

# The --chain-spec fields that name an A3M, and the dir each is staged into. A
# template's own ``mmcifPath`` is staged by build_template.
SPEC_MSA_DIRS = {
    "unpairedMsaPath": "af3_msas",
    "pairedMsaPath": "af3_paired_msas",
}


class AlphaFold3Args(CommonArgs):
    shard_size: int
    model_seeds: list[int]
    chains: str | None
    positions: str | None
    search_msa: bool
    msa_empty_chains: str | None
    msa_file: list[str] | None
    paired_msa_file: list[str] | None
    chain_spec: str | None


def af3_sanitised_name(name: str) -> str:
    """The directory AF3 writes this design to (``Input.sanitised_name``)."""
    return "".join(c for c in name.replace(" ", "_") if c in AF3_NAME_CHARS)


def complete(policy: dict) -> dict:
    """Fill in whatever the policy left unset, so AF3 accepts the chain.

    AF3 rejects an entity whose unpaired MSA, paired MSA and templates are only
    partly given, so a chain with any policy at all gets the other fields emptied.
    An empty policy is therefore "search nothing".
    """
    filled = dict(policy)
    if "unpairedMsaPath" not in filled:
        filled.setdefault("unpairedMsa", "")
    if "pairedMsaPath" not in filled:
        filled.setdefault("pairedMsa", "")
    filled.setdefault("templates", [])
    return filled


def expand_indices(value: Any, field_name: str) -> list[int]:
    """An AF3 index list, from ints, numbers as text, or inclusive ``lo:hi`` ranges.

    AF3 wants a list of its own **0-based** positions, but a ``{expr}`` island
    resolves into a *string*, and a 44-residue motif is a tedious list to write
    out. So an element may also be a number as text or an inclusive ``lo:hi``
    range, and several may be comma-separated in one string::

        queryIndices: "50:93,{prefix_length+83}:{prefix_length+126}"

    A plain list of ints passes through unchanged. Mind the base: these are AF3's
    own 0-based indices, not the 1-based positions ``--positions`` takes.
    """
    out: list[int] = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, int) and not isinstance(item, bool):
            out.append(item)
            continue
        for part in str(item).split(","):
            lo, sep, hi = part.strip().partition(":")
            try:
                out.extend(range(int(lo), int(hi) + 1) if sep else [int(lo)])
            except ValueError:
                raise SapiaError(
                    f"--chain-spec {field_name}: {part.strip()!r} is neither an "
                    "index nor an inclusive 'lo:hi' range of them."
                ) from None
    return out


def build_template(
    entry: Any, dest_dir: Path, tag: str, spec: ChainSpec, sequence: str | None
) -> dict:
    """One AF3 template entry: its structure staged, its index lists expanded.

    ``sequence`` is the chain this template is aligned to, for the bounds check, or
    ``None`` when the design hasn't got that chain (``write_af3_json`` says so
    better). An index that doesn't land on the chain is a register error, and
    catching it here beats finding it in a container.
    """
    if not isinstance(entry, dict):
        raise SapiaError(
            f"--chain-spec: a templates entry must be a mapping of AF3 template "
            f"fields, got {type(entry).__name__}"
        )
    built = dict(entry)
    if "mmcifPath" in built:
        src = spec_path(built["mmcifPath"], spec.base, "mmcifPath")
        built["mmcifPath"] = stage(src, dest_dir, tag, spec)
    for field_name in ("queryIndices", "templateIndices"):
        if field_name in built:
            built[field_name] = expand_indices(built[field_name], field_name)

    query, template = built.get("queryIndices"), built.get("templateIndices")
    if query is not None and template is not None and len(query) != len(template):
        raise SapiaError(
            f"--chain-spec: a template for chain(s) {tag} aligns {len(query)} query "
            f"position(s) to {len(template)} template position(s). AF3 pairs them one "
            "to one, so the two lists have to be the same length."
        )
    if (
        query
        and sequence is not None
        and (min(query) < 0 or max(query) >= len(sequence))
    ):
        raise SapiaError(
            f"--chain-spec: a template for chain(s) {tag} names query indices "
            f"{min(query)}..{max(query)}, but the chain is {len(sequence)} residues. "
            f"queryIndices are AF3's own 0-based positions in the chain being folded, "
            f"so they have to fall in 0..{len(sequence) - 1}."
        )
    return built


def build_chain_spec(args: AlphaFold3Args, out_dir: Path) -> ChainSpec:
    """Settle the run-wide half of the policy: everything the flags fix.

    The ``--chain-spec`` file is parsed but not resolved; ``design_policies`` does
    that per design. Chains no source speaks for get the empty policy, unless
    ``--search-msa`` leaves them for AF3 to search.
    """
    explicit = bool(args.msa_file or args.paired_msa_file or args.chain_spec)
    if args.msa_empty_chains is not None and not (args.search_msa or explicit):
        raise SapiaError(
            "--msa-empty-chains needs some other chain to have an MSA: without "
            "--search-msa, --msa-file or --chain-spec NO chain is given one, so "
            "naming a subset changes nothing. Either add --search-msa (the named "
            "chains stay empty, every other chain is searched), give the others "
            "an alignment with --msa-file / --chain-spec, or drop "
            "--msa-empty-chains (nothing is searched anyway)."
        )

    spec = ChainSpec(
        spec=load_chain_spec(
            args.chain_spec, "AF3 fields (e.g. unpairedMsaPath, templates)"
        ),
        dest=out_dir,
        base=Path(args.chain_spec).expanduser().parent if args.chain_spec else Path(),
    )

    if args.msa_empty_chains is not None:
        letters = expand_chain_spec(args.msa_empty_chains)
        if not letters:
            raise SapiaError(
                f"--msa-empty-chains {args.msa_empty_chains!r} expands to no chains. "
                "Give at least one chain letter (e.g. 'B', 'A,C', 'B:D'), or omit "
                "the flag."
            )
        spec.empty.update(letters)

    for item in args.msa_file or []:
        letters, src = parse_chains_path(item, "--msa-file")
        tag = "".join(letters)
        path = stage(src, out_dir / "af3_msas", tag, spec)
        set_field(spec, letters, "unpairedMsaPath", path, "--msa-file")

    for item in args.paired_msa_file or []:
        letters, src = parse_chains_path(item, "--paired-msa-file")
        tag = "".join(letters)
        path = stage(src, out_dir / "af3_paired_msas", tag, spec)
        set_field(spec, letters, "pairedMsaPath", path, "--paired-msa-file")

    return spec


def design_policies(
    spec: ChainSpec,
    name: str,
    chain_map: dict[str, str],
    lookup: LookupFn,
    search_msa: bool = False,
) -> dict[str, dict]:
    """One design's ``{chain: AF3 json fields}``: the flags' half plus the spec's.

    The spec's ``{expr}`` islands resolve against this design's lineage, so its
    files are staged here rather than up front -- once per distinct path, not once
    per design. Only chains some source speaks for appear; what the rest get is
    the run-wide default, which ``write_af3_json`` applies.
    """
    per = replace(
        spec,
        fields={c: dict(f) for c, f in spec.fields.items()},
        source={c: dict(s) for c, s in spec.source.items()},
    )

    for letters, entry in spec.spec:
        tag = "".join(letters)
        # one entry is one policy for its chains, so an index has to fall inside
        # every one of them: the shortest is the binding constraint.
        sequence = min(
            (chain_map[c] for c in letters if c in chain_map), key=len, default=None
        )
        for field_name, value in resolve_tree(entry, lookup, name).items():
            if field_name in SPEC_MSA_DIRS:
                src = spec_path(value, per.base, field_name)
                value = stage(src, per.dest / SPEC_MSA_DIRS[field_name], tag, per)
            elif field_name == "templates":
                if not isinstance(value, list):
                    raise SapiaError(
                        f"--chain-spec: chain(s) {tag} have templates that are not a "
                        f"list of AF3 template entries, got {type(value).__name__}"
                    )
                dest = per.dest / "af3_templates"
                value = [build_template(e, dest, tag, per, sequence) for e in value]
            set_field(per, letters, field_name, value, "--chain-spec")

    policies: dict[str, dict] = {}
    for chain in sorted(set(per.fields) | per.empty):
        fields = per.fields.get(chain, {})
        unpaired = chain in per.empty or bool(
            {"unpairedMsaPath", "unpairedMsa"} & set(fields)
        )
        if "pairedMsaPath" in fields and "unpairedMsaPath" not in fields:
            raise SapiaError(
                f"chain {chain} has a paired MSA but no unpaired one. A paired "
                "alignment pairs against an unpaired one, so give it --msa-file "
                "or a --chain-spec unpairedMsaPath."
            )
        if search_msa and "templates" in fields and not unpaired:
            raise SapiaError(
                f"chain {chain} has templates but no MSA policy, so --search-msa "
                "would skip it and fold it from an empty alignment. Say which you "
                "mean: give it an --msa-file / --chain-spec unpairedMsaPath, or "
                f"--msa-empty-chains {chain}."
            )
        policies[chain] = complete(fields)

    check_msa_queries(
        name, chain_map, policies, spec.queries, SPEC_MSA_DIRS, "AlphaFold3"
    )
    return policies


def write_af3_json(
    json_path: Path,
    name: str,
    chain_map: dict[str, str],
    model_seeds: list[int],
    *,
    search_msa: bool = False,
    policies: dict[str, dict] | None = None,
    version: int = 1,
) -> bool:
    """Write one AF3 JSON input; return whether every entity has an MSA policy.

    Chains sharing a sequence collapse into one protein entity with a multi-letter
    ``id`` (homo-oligomer); distinct sequences become separate entities
    (hetero-oligomer). A policy is per entity, so naming only some of the chains
    that share a sequence is an error.
    """
    policies = policies or {}
    # A chain no source speaks for is searched only when asked; otherwise it gets
    # the empty policy, which is what keeps a run from needing the databases.
    default = {} if search_msa else complete({})

    unknown = [c for c in policies if c not in chain_map]
    if unknown:
        raise SapiaError(
            f"design {name!r}: the MSA/template flags and --chain-spec name chain(s) "
            f"{','.join(unknown)}, which this complex does not have. Chains present "
            f"after --chains: {','.join(chain_map) or '(none)'}. Chain letters are "
            "positional in the '/'-chainbreak sequence (first segment is A)."
        )

    sequences: list[dict] = []
    specified = True
    for letters, seq in group_by_sequence(chain_map):
        chosen = [policies.get(c) or default for c in letters]
        if any(p != chosen[0] for p in chosen):
            raise SapiaError(
                f"design {name!r}: chains {','.join(letters)} share one sequence and "
                "therefore form a SINGLE AlphaFold3 entity, which can only have one "
                "MSA/template policy. Give them the same one (e.g. --msa-file "
                f"{','.join(letters)}=<a3m>) or name none of them."
            )
        specified &= bool(chosen[0])
        sequences.append({"protein": {"id": letters, "sequence": seq, **chosen[0]}})

    payload = {
        "name": name,
        "modelSeeds": model_seeds,
        "sequences": sequences,
        "dialect": "alphafold3",
        "version": version,
    }
    json_path.write_text(json.dumps(payload, indent=2))
    return specified


def add_run_af3_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--shard-size",
        type=int,
        default=10,
        help="Number of JSON inputs per shard directory. Defaults to 10.",
    )
    parser.add_argument(
        "--model-seeds",
        type=int,
        nargs="+",
        default=[42],
        help="Model seeds for AF3 predictions. Defaults to [42].",
    )
    add_chains_and_positions_args(parser)
    parser.add_argument(
        "--search-msa",
        action="store_true",
        help="Let AF3's data pipeline search an MSA (and templates) for every "
        "chain that has none of its own. Needs the genetic databases. Without it "
        "nothing is searched and every chain gets an empty MSA and no templates.",
    )
    parser.add_argument(
        "--msa-empty-chains",
        type=str,
        default=None,
        metavar="B",
        help="Chains given an empty MSA and no templates, in the chain mini-language "
        "(':' inclusive letter range, ',' separates): e.g. 'B', 'A,C', 'B:D'. For a "
        "de-novo binder complex name the BINDER chain; the rest are still searched. "
        "Chains sharing a sequence must be named together. Default: unset.",
    )
    parser.add_argument(
        "--msa-file",
        action="append",
        default=None,
        metavar="CHAINS=PATH",
        help="An A3M alignment for the named chains (chain mini-language, e.g. "
        "A=t.a3m or A:C=t.a3m), repeatable. Chains sharing a sequence must be named "
        "together. The file is copied into the run; its first sequence must be the "
        "chain's own. Default: unset.",
    )
    parser.add_argument(
        "--paired-msa-file",
        action="append",
        default=None,
        metavar="CHAINS=PATH",
        help="A paired A3M for chains that already have an --msa-file, repeatable. "
        "Default: unset, i.e. no paired alignment.",
    )
    parser.add_argument(
        "--chain-spec",
        type=str,
        default=None,
        metavar="FILE",
        help="YAML or JSON mapping chains to AF3's own entity fields "
        "(unpairedMsaPath, pairedMsaPath, templates), for anything the flags above "
        "don't reach. Keys use the chain mini-language. String values may embed "
        "{expr} placeholders resolved per design up the lineage (integers, bare "
        "table column names, and + - * //), so a path like "
        "'msas/bundle{bundle_id}.a3m' gives each design its own alignment. Relative "
        "paths resolve against the file and are copied into the run; a chain given "
        "templates also needs an MSA policy. Default: unset.",
    )


def build_af3_manifest(ctx: ManifestCtx[AlphaFold3Args]):
    args = ctx.args
    json_dir = ctx.submission_dir / "af3_inputs"
    json_dir.mkdir(parents=True, exist_ok=True)

    spec = build_chain_spec(args, ctx.submission_dir)
    version = 2 if args.msa_file or args.paired_msa_file or args.chain_spec else 1

    json_paths: list[Path] = []
    specified: dict[Path, bool] = {}
    for name in ctx.ready.index:
        name = cast(str, name)
        sequence = str(ctx.ready.at[name, args.input_column])
        chain_map = build_chain_map(
            sequence, args.chains, args.positions, ctx.lookup, name
        )
        policies = design_policies(spec, name, chain_map, ctx.lookup, args.search_msa)
        json_path = json_dir / f"{name}.json"
        specified[json_path] = write_af3_json(
            json_path,
            name,
            chain_map,
            args.model_seeds,
            search_msa=args.search_msa,
            policies=policies,
            version=version,
        )
        json_paths.append(json_path)

    shards_dir = ctx.submission_dir / "af3_shards"
    rmtree(shards_dir, ignore_errors=True)
    shards_dir.mkdir(parents=True, exist_ok=True)

    manifest_rows: list[tuple[str, ...]] = []
    for i in range(0, len(json_paths), args.shard_size):
        shard_idx = i // args.shard_size
        shard = shards_dir / f"shard_{shard_idx}"
        shard.mkdir(parents=True, exist_ok=True)
        batch = json_paths[i : i + args.shard_size]
        for json_path in batch:
            copy2(json_path, shard / json_path.name)
        extra = (
            "--norun_data_pipeline"
            if all(specified[p] for p in batch)
            else "--run_data_pipeline"
        )
        manifest_rows.append((str(shard), extra))

    return manifest_rows
