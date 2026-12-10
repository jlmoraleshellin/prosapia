#!/usr/bin/env python3
"""
Run Boltz structure predictions on the sequences in a table.

Writes one boltz YAML input per design, groups them into shard directories and
runs one array task per shard (optionally across several GPUs via ``--devices``).

Chains are derived per-sequence from the MPNN chainbreak syntax (``/``-separated
chains): chains sharing a sequence collapse into one homo-oligomer entity, distinct
sequences become separate hetero-oligomer entities. ``--chains`` narrows which
chains to predict (mini-language, e.g. ``A:D``).

MSAs and templates: by default nothing is searched and every entity is ``msa:
empty``. These flags decide per chain instead (letters are positional in the
chainbreak sequence, first segment is A):

- ``--use-msa-server``: boltz searches every chain that has no MSA of its own.
- ``--msa-empty-chains B``: the named chains stay ``msa: empty``, so the rest are
  still searched -- the natural target gets an MSA while a de-novo binder does not.
- ``--msa-file A=a.a3m``: the named chains read that A3M, copied into the run.
- ``--chain-spec file.yaml``: a mapping of chains to boltz's own fields (``msa``,
  ``templates``), the place for anything the flags don't reach. Its string values
  may embed ``{expr}`` placeholders resolved per design up the lineage, so one file
  can hand each design its own alignment or template. Files it names are copied
  into the run.

An entity has a single policy, so naming only some of the chains that share a
sequence is an error. Boltz's ``templates:`` block is top level rather than per
entity, so a spec key's templates are written out there with the key's chains as
``chain_id``. The YAMLs in ``boltz_inputs/`` are the audit trail of what each chain
was given.

An alignment whose first row isn't the chain's own sequence is refused here, at
submit time, rather than in the task.

Manifest layout: the only genuinely per-task field is the shard directory. Every
run-wide boltz CLI option (``--devices``, ``--use_msa_server``, ...) is collapsed
into a single space-separated ``extra`` field (see ``_boltz_predict_global_args``), which the
sbatch drops unquoted into the ``boltz predict`` argv. Adding a run-wide flag
means extending ``_boltz_predict_global_args``, not adding a manifest column.

Usage:
    sapia run boltz outputs/20260420_123035_grow_hairpin --table table1
    sapia run boltz <run_dir> -t table1 --use-msa-server --msa-empty-chains B
"""

import json
from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path
from shutil import copy2
from typing import Any, cast

import yaml

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.data_manager import LookupFn
from prosapia.utils import (
    ChainSpec,
    add_chains_and_positions_args,
    add_devices_arg,
    build_chain_map,
    check_msa_queries,
    expand_chain_spec,
    group_by_sequence,
    load_chain_spec,
    maybe_set_gpus_per_task,
    parse_chains_path,
    resolve_tree,
    set_field,
    spec_path,
    stage,
)
from prosapia.errors import SapiaError

# boltz's own name for "fold this chain without an alignment".
MSA_EMPTY = "empty"

# Where the files the flags and the spec name are staged inside the submission dir.
MSA_DIR = "boltz_msas"
TEMPLATE_DIR = "boltz_templates"

SPEC_FIELDS = "boltz fields (e.g. msa, templates)"


class BoltzArgs(CommonArgs):
    shard_size: int
    devices: int
    use_msa_server: bool
    msa_empty_chains: str | None
    msa_file: list[str] | None
    chain_spec: str | None
    chains: str | None
    positions: str | None


def build_template(entry: Any, dest_dir: Path, tag: str, spec: ChainSpec) -> dict:
    """One boltz template entry, with its structure staged into the run.

    ``chain_id`` is not the author's to set: the spec key already says which chains
    the template is for, and that is what gets written out.
    """
    if not isinstance(entry, dict):
        raise SapiaError(
            "--chain-spec: a templates entry must be a mapping of boltz template "
            f"fields (e.g. cif, template_id), got {type(entry).__name__}"
        )
    if "chain_id" in entry:
        raise SapiaError(
            f"--chain-spec: a template for chain(s) {tag} sets chain_id. The chains "
            "a template applies to come from the key it sits under, so drop "
            "chain_id, or move the entry to the key for those chains."
        )
    built = dict(entry)
    if "cif" in built:
        built["cif"] = stage(
            spec_path(built["cif"], spec.base, "cif"), dest_dir, tag, spec
        )
    return built


def build_boltz_chain_spec(args: BoltzArgs, out_dir: Path) -> ChainSpec:
    """Settle the run-wide half of the policy: everything the flags fix.

    The ``--chain-spec`` file is parsed but not resolved; ``design_policies`` does
    that per design.
    """
    explicit = bool(args.msa_file or args.chain_spec)
    if args.msa_empty_chains is not None and not (args.use_msa_server or explicit):
        raise SapiaError(
            "--msa-empty-chains needs some other chain to have an MSA: without "
            "--use-msa-server, --msa-file or --chain-spec NO entity is given one, so "
            "naming a subset changes nothing. Either add --use-msa-server (the named "
            "chains stay empty, every other chain is searched), give the others an "
            "alignment with --msa-file / --chain-spec, or drop --msa-empty-chains "
            "(nothing is searched)."
        )

    spec = ChainSpec(
        spec=load_chain_spec(args.chain_spec, SPEC_FIELDS),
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
        path = stage(src, out_dir / MSA_DIR, "".join(letters), spec)
        set_field(spec, letters, "msa", path, "--msa-file")

    return spec


def design_policies(
    spec: ChainSpec, name: str, chain_map: dict[str, str], lookup: LookupFn
) -> dict[str, dict]:
    """One design's ``{chain: boltz fields}``: the flags' half plus the spec's.

    The spec's ``{expr}`` islands resolve against this design's lineage, so its
    files are staged here rather than up front -- once per distinct path, not once
    per design. Only chains some source speaks for appear; what the rest get is the
    run-wide policy, which ``write_boltz_yaml`` applies.
    """
    per = replace(
        spec,
        fields={c: dict(f) for c, f in spec.fields.items()},
        source={c: dict(s) for c, s in spec.source.items()},
    )

    for letters, entry in spec.spec:
        tag = "".join(letters)
        for field_name, value in resolve_tree(entry, lookup, name).items():
            if field_name == "msa" and value != MSA_EMPTY:
                # `msa: empty` is boltz's own value, not a path: the spec speaks
                # boltz, so it says "no alignment" the way boltz does.
                src = spec_path(value, per.base, field_name)
                value = stage(src, per.dest / MSA_DIR, tag, per)
            elif field_name == "templates":
                if not isinstance(value, list):
                    raise SapiaError(
                        f"--chain-spec: chain(s) {tag} have templates that are not a "
                        f"list of boltz template entries, got {type(value).__name__}"
                    )
                dest = per.dest / TEMPLATE_DIR
                value = [build_template(e, dest, tag, per) for e in value]
            set_field(per, letters, field_name, value, "--chain-spec")

    policies = {c: per.fields.get(c, {}) for c in sorted(set(per.fields) | per.empty)}
    check_msa_queries(
        # `msa: empty` names no alignment, so there is nothing to check against.
        name,
        chain_map,
        {c: f for c, f in policies.items() if f.get("msa") != MSA_EMPTY},
        spec.queries,
        ("msa",),
        "Boltz",
    )
    return policies


def entity_policy(
    chain: str, policies: dict[str, dict], empty: set[str], use_msa_server: bool
) -> dict:
    """A chain's finished boltz fields, with the run-wide MSA default applied.

    A chain no source speaks for is searched when ``--use-msa-server`` is on and
    left ``msa: empty`` when it is not, which is boltz's own default either way.
    """
    fields = dict(policies.get(chain, {}))
    if "msa" not in fields and (chain in empty or not use_msa_server):
        fields["msa"] = MSA_EMPTY
    return fields


def write_boltz_yaml(
    yaml_path: Path,
    name: str,
    chain_map: dict[str, str],
    policies: dict[str, dict],
    empty: set[str],
    use_msa_server: bool,
) -> None:
    """Write one boltz input YAML.

    ``chain_map`` is the ordered ``{chain: sequence}`` to predict. Chains sharing a
    sequence collapse into one entity with a multi-letter ``id`` (homo-oligomer);
    distinct sequences become separate ``- protein:`` entities (hetero-oligomer). A
    policy is per entity, so naming only some of the chains that share a sequence is
    an error.

    ``templates`` is top level in boltz rather than per entity, so an entity's
    templates are lifted out with its chains as ``chain_id``. Entities that were
    given the same template share one entry.
    """
    unknown = [c for c in policies if c not in chain_map]
    if unknown:
        raise SapiaError(
            f"design {name!r}: the MSA flags and --chain-spec name chain(s) "
            f"{','.join(unknown)}, which this complex does not have. Chains present "
            f"after --chains: {','.join(chain_map) or '(none)'}. Chain letters are "
            "positional in the '/'-chainbreak sequence (first segment is A)."
        )

    sequences: list[dict] = []
    templates: dict[str, list[str]] = {}
    for letters, seq in group_by_sequence(chain_map):
        chosen = [entity_policy(c, policies, empty, use_msa_server) for c in letters]
        if any(p != chosen[0] for p in chosen):
            raise SapiaError(
                f"design {name!r}: chains {','.join(letters)} share one sequence and "
                "therefore form a SINGLE boltz entity, which can only have one "
                "MSA/template policy. Give them the same one (e.g. --msa-file "
                f"{','.join(letters)}=<a3m>) or name none of them."
            )
        policy = dict(chosen[0])
        for entry in policy.pop("templates", []):
            templates.setdefault(json.dumps(entry, sort_keys=True), []).extend(letters)
        sequences.append({"protein": {"id": letters, "sequence": seq, **policy}})

    payload: dict[str, Any] = {"version": 1, "sequences": sequences}
    if templates:
        payload["templates"] = [
            {**json.loads(entry), "chain_id": letters}
            for entry, letters in templates.items()
        ]

    # width: a plain scalar PyYAML decides to wrap comes back with the break folded
    # into a space, which would quietly corrupt a sequence or a path.
    yaml_path.write_text(
        yaml.safe_dump(payload, sort_keys=False, default_flow_style=None, width=10**9)
    )


def _boltz_predict_global_args(args: BoltzArgs) -> str:
    """Run-wide `boltz predict` args (same for every shard), joined space-separated."""
    parts = [f"--devices {args.devices}"]
    if args.use_msa_server:
        parts.append("--use_msa_server")
    return " ".join(parts)


def add_run_boltz_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--shard-size",
        type=int,
        default=10,
        help="Number of YAML inputs per shard directory. Defaults to 10.",
    )
    add_devices_arg(parser)
    parser.add_argument(
        "--use-msa-server",
        action="store_true",
        help="Let boltz search an MSA for every chain that has none of its own. "
        "Without it nothing is searched and every entity is `msa: empty`.",
    )
    parser.add_argument(
        "--msa-empty-chains",
        type=str,
        default=None,
        metavar="B",
        help="Chains pinned to `msa: empty`, in the chain mini-language (':' "
        "inclusive letter range, ',' separates): e.g. 'B', 'A,C', 'B:D'. For a "
        "de-novo binder complex name the BINDER chain, so the natural target is "
        "searched and the design is not. Chains sharing a sequence must be named "
        "together. Needs another chain to have an MSA (--use-msa-server, "
        "--msa-file or --chain-spec), or it changes nothing. Default: unset.",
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
        "--chain-spec",
        type=str,
        default=None,
        metavar="FILE",
        help="YAML/JSON file mapping chains (chain mini-language) to boltz's own "
        "fields: `msa`, `templates`, and anything else a boltz entity takes. String "
        "values may embed {expr} placeholders resolved per design up the lineage "
        "(e.g. msa: 'msas/bundle{bundle_id}.a3m'). Paths are relative to the spec "
        "file and are copied into the run. Default: unset.",
    )
    add_chains_and_positions_args(parser)


def build_boltz_manifest(ctx: ManifestCtx[BoltzArgs]):
    args = ctx.args
    maybe_set_gpus_per_task(args)

    yaml_dir = ctx.submission_dir / "boltz_inputs"
    yaml_dir.mkdir(parents=True, exist_ok=True)

    spec = build_boltz_chain_spec(args, ctx.submission_dir)

    yaml_paths: list[Path] = []
    for name in ctx.ready.index:
        name = cast(str, name)
        sequence = str(ctx.ready.at[name, args.input_column])
        chain_map = build_chain_map(
            sequence, args.chains, args.positions, ctx.lookup, name
        )
        policies = design_policies(spec, name, chain_map, ctx.lookup)
        yaml_path = yaml_dir / f"{name}.yml"
        write_boltz_yaml(
            yaml_path, name, chain_map, policies, spec.empty, args.use_msa_server
        )
        yaml_paths.append(yaml_path)

    shards_dir = ctx.submission_dir / "boltz_shards"
    shards_dir.mkdir(parents=True, exist_ok=True)

    extra = _boltz_predict_global_args(args)

    manifest_rows: list[tuple[str, ...]] = []
    for i in range(0, len(yaml_paths), args.shard_size):
        shard_idx = i // args.shard_size
        shard = shards_dir / f"shard_{shard_idx}"
        shard.mkdir(parents=True, exist_ok=True)
        for yaml_path in yaml_paths[i : i + args.shard_size]:
            copy2(yaml_path, shard / yaml_path.name)
        manifest_rows.append((str(shard), extra))

    return manifest_rows
