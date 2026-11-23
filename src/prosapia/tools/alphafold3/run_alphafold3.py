#!/usr/bin/env python3
"""
Run AlphaFold3 predictions on the sequences in a table.

Creates individual AF3 JSON input files, groups them into shard directories, and
submits one task per shard (each task runs AF3 on a whole shard via ``--input_dir``).

Chains are derived per-sequence from the MPNN chainbreak syntax (``/``-separated
chains): chains sharing a sequence collapse into one homo-oligomer entity, distinct
sequences become separate hetero-oligomer entities. ``--chains`` narrows which
chains to predict (mini-language, e.g. ``A:D``).

MSAs and templates: by default AF3 searches every chain, which needs the genetic
databases. These flags decide per chain instead (letters are positional in the
chainbreak sequence, first segment is A; chains no flag names are still searched):

- ``--no-msa``: every chain gets an empty MSA and no templates.
- ``--msa-empty-chains B``: the named chains do.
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from shutil import copy2, rmtree
from typing import Any, cast

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.data_manager import LookupFn
from prosapia.core.executors import volume_path
from prosapia.utils import (
    a3m_query,
    add_chains_and_positions_args,
    build_chain_map,
    expand_chain_spec,
    group_by_sequence,
    load_spec_mapping,
    resolve_tree,
)

AF3_NAME_CHARS = frozenset(string.ascii_letters + string.digits + "_-.")

# The --chain-spec fields that name a file, and the dir each is staged into. A
# template's own ``mmcifPath`` is staged by stage_template.
SPEC_MSA_DIRS = {
    "unpairedMsaPath": "af3_msas",
    "pairedMsaPath": "af3_paired_msas",
}


class AlphaFold3Args(CommonArgs):
    shard_size: int
    model_seeds: list[int]
    chains: str | None
    positions: str | None
    no_msa: bool
    msa_empty_chains: str | None
    msa_file: list[str] | None
    paired_msa_file: list[str] | None
    chain_spec: str | None


@dataclass
class ChainSpec:
    """The MSA/template policy of a run, before it is resolved per design.

    The flags hold no placeholders, so what they fix is settled once, up front:
    ``fields`` is each chain's AF3 fields, ``source`` the flag each came from (for
    the error when two sources set one field) and ``empty`` the chains pinned to an
    empty MSA. ``spec`` is the parsed ``--chain-spec``, left *unresolved*, since its
    values carry ``{expr}`` islands that mean something different per design.

    ``dest`` is the submission dir staged files land under and ``base`` the dir a
    relative path in the spec resolves against. ``staged``, ``names`` and ``queries``
    are the per-design memos, shared by every design through ``replace``: a file the
    whole table shares is copied and parsed once, not once per row.
    """

    spec: list[tuple[list[str], dict[str, Any]]]
    dest: Path
    base: Path
    fields: dict[str, dict[str, Any]] = field(default_factory=dict)
    source: dict[str, dict[str, str]] = field(default_factory=dict)
    empty: set[str] = field(default_factory=set)
    staged: dict[tuple[str, str, str], str] = field(default_factory=dict)
    names: dict[Path, Path] = field(default_factory=dict)
    queries: dict[str, str] = field(default_factory=dict)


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


def stage(src: Path, dest_dir: Path, tag: str, spec: ChainSpec) -> str:
    """Copy ``src`` into the run and return its path as the task container sees it.

    A source is copied once per ``tag``, however many designs name it. Two different
    sources that would land on one name get a counter, since a per-design path can
    name a whole directory of files ``msa.a3m``.
    """
    key = (dest_dir.name, tag, str(src))
    if key not in spec.staged:
        dest = dest_dir / f"{tag}_{src.name}"
        n = 0
        while spec.names.get(dest, src) != src:
            n += 1
            dest = dest_dir / f"{tag}_{n}_{src.name}"
        dest_dir.mkdir(parents=True, exist_ok=True)
        copy2(src, dest)
        spec.names[dest] = src
        spec.staged[key] = str(volume_path(dest))
    return spec.staged[key]


def parse_chains_path(item: str, flag: str) -> tuple[list[str], Path]:
    """``CHAINS=PATH`` -> chain letters and the file."""
    chains, sep, path = item.partition("=")
    letters = expand_chain_spec(chains) if sep else []
    if not letters or not path:
        raise ValueError(f"{flag} {item!r} must be CHAINS=PATH, e.g. {flag} A:C=t.a3m")
    src = Path(path).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"{flag} {item!r}: no file at {src}")
    return letters, src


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
                raise ValueError(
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
        raise ValueError(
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
        raise ValueError(
            f"--chain-spec: a template for chain(s) {tag} aligns {len(query)} query "
            f"position(s) to {len(template)} template position(s). AF3 pairs them one "
            "to one, so the two lists have to be the same length."
        )
    if (
        query
        and sequence is not None
        and (min(query) < 0 or max(query) >= len(sequence))
    ):
        raise ValueError(
            f"--chain-spec: a template for chain(s) {tag} names query indices "
            f"{min(query)}..{max(query)}, but the chain is {len(sequence)} residues. "
            f"queryIndices are AF3's own 0-based positions in the chain being folded, "
            f"so they have to fall in 0..{len(sequence) - 1}."
        )
    return built


def spec_path(value: Any, base: Path, field_name: str) -> Path:
    """A path a --chain-spec field names, resolved against the spec file's own dir."""
    src = Path(str(value)).expanduser()
    if not src.is_absolute():
        src = base / src
    if not src.is_file():
        raise FileNotFoundError(
            f"--chain-spec {field_name} {value!r}: no file at {src}"
        )
    return src


def set_field(
    spec: ChainSpec, letters: list[str], field_name: str, value: Any, flag: str
) -> None:
    """Give each chain one AF3 field, refusing a chain two sources both speak for.

    An emptied chain can still take ``templates``: an empty alignment beside a
    template is a real AF3 setup, and it is what ``--msa-empty-chains`` paired with
    a template was always for. Any other field would contradict the emptying.
    """
    for c in letters:
        if c in spec.empty and field_name != "templates":
            raise ValueError(
                f"{flag}: chain {c} is pinned to an empty MSA by --msa-empty-chains, "
                f"so it cannot also take {field_name}. A chain takes one MSA policy."
            )
        taken = spec.source.get(c, {}).get(field_name)
        if taken:
            raise ValueError(
                f"{flag}: chain {c} already has {field_name} from {taken}. "
                "A chain takes each field from exactly one source."
            )
        spec.fields.setdefault(c, {})[field_name] = value
        spec.source.setdefault(c, {})[field_name] = flag


def load_chain_spec(chain_spec: str | None) -> list[tuple[list[str], dict[str, Any]]]:
    """Parse ``--chain-spec`` into ``[(chains, AF3 fields)]``, one entry per key.

    The keys are the chain mini-language and are expanded here, once: which chains a
    spec speaks for is the same for every design, only its values resolve per design.

    A key's chains stay **together**, because the entry is one policy for all of
    them: the files it names are staged once, under the whole group's tag. Staging
    per letter would give each chain its own copy at its own path, and chains that
    share a sequence are a single AF3 entity, which AF3 then refuses for holding
    several policies.
    """
    raw = load_spec_mapping(
        chain_spec, "--chain-spec", "a mapping of chains to AF3 fields"
    )
    groups: list[tuple[list[str], dict[str, Any]]] = []
    claimed: dict[str, str] = {}
    for key, entry in raw.items():
        letters = expand_chain_spec(str(key))
        if not letters:
            raise ValueError(
                f"--chain-spec key {key!r} expands to no chains. Use the chain "
                "mini-language (e.g. 'A', 'A,C', 'A:L')."
            )
        if not isinstance(entry, dict):
            raise ValueError(
                f"--chain-spec {key!r} must be a mapping of AF3 fields (e.g. "
                f"unpairedMsaPath, templates), got {type(entry).__name__}"
            )
        for c in letters:
            if c in claimed:
                raise ValueError(
                    f"--chain-spec names chain {c} under both {claimed[c]!r} and "
                    f"{str(key)!r}. Each chain takes exactly one policy, so give it "
                    "one entry."
                )
            claimed[c] = str(key)
        groups.append((letters, entry))
    return groups


def build_chain_spec(args: AlphaFold3Args, out_dir: Path) -> ChainSpec:
    """Settle the run-wide half of the policy: everything the flags fix.

    The ``--chain-spec`` file is parsed but not resolved; ``design_policies`` does
    that per design. Chains no source speaks for are left for AF3 to search.
    """
    if args.no_msa and (
        args.msa_empty_chains is not None
        or args.msa_file
        or args.paired_msa_file
        or args.chain_spec
    ):
        raise ValueError(
            "--no-msa empties every chain, so it cannot be combined with "
            "--msa-empty-chains / --msa-file / --paired-msa-file / --chain-spec."
        )

    spec = ChainSpec(
        spec=load_chain_spec(args.chain_spec),
        dest=out_dir,
        base=Path(args.chain_spec).expanduser().parent if args.chain_spec else Path(),
    )

    if args.msa_empty_chains is not None:
        letters = expand_chain_spec(args.msa_empty_chains)
        if not letters:
            raise ValueError(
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
    spec: ChainSpec, name: str, chain_map: dict[str, str], lookup: LookupFn
) -> dict[str, dict]:
    """One design's ``{chain: AF3 json fields}``: the flags' half plus the spec's.

    The spec's ``{expr}`` islands resolve against this design's lineage, so its
    files are staged here rather than up front -- once per distinct path, not once
    per design. Chains with no entry are left for AF3 to search.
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
                    raise ValueError(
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
        if "pairedMsaPath" in fields and not unpaired:
            raise ValueError(
                f"chain {chain} has a paired MSA but no unpaired one. AF3 needs both "
                "alignments set together: give it --msa-file or a --chain-spec "
                "unpairedMsaPath."
            )
        if "templates" in fields and not unpaired:
            raise ValueError(
                f"chain {chain} has templates but no MSA policy, which would quietly "
                "fold it from an empty alignment. Say which you mean: give it an "
                f"--msa-file / --chain-spec unpairedMsaPath, or --msa-empty-chains "
                f"{chain}."
            )
        policies[chain] = complete(fields)

    check_msa_queries(name, chain_map, policies, spec.queries)
    return policies


def check_msa_queries(
    name: str,
    chain_map: dict[str, str],
    policies: dict[str, dict],
    cache: dict[str, str],
) -> None:
    """Refuse an alignment whose query isn't the chain's own sequence.

    AF3 requires the first row of an MSA to be the sequence it is folding and dies
    with ``First MSA sequence ... is not the query_sequence`` otherwise -- hours
    later, in a task log. One A3M serves many designs, so parsed queries are cached
    by path. A chain the design doesn't have is left to ``write_af3_json``, which
    has the better message for it.
    """
    for chain, policy in policies.items():
        sequence = chain_map.get(chain)
        if sequence is None:
            continue
        for field_name in SPEC_MSA_DIRS:
            path = policy.get(field_name)
            if not path:
                continue
            if path not in cache:
                cache[path] = a3m_query(Path(path))
            if cache[path] != sequence:
                raise ValueError(
                    f"design {name!r}: the {field_name} given for chain {chain} has a "
                    f"different query from the chain itself (alignment "
                    f"{len(cache[path])} residues, chain {len(sequence)}). AF3 "
                    "requires the first row of an MSA to be the chain's own "
                    "sequence. Give an alignment whose query is this sequence, or "
                    f"--msa-empty-chains {chain} to fold it without one.\n"
                    f"  {path}"
                )


def write_af3_json(
    json_path: Path,
    name: str,
    chain_map: dict[str, str],
    model_seeds: list[int],
    *,
    no_msa: bool = False,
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
    default = complete({}) if no_msa else {}

    unknown = [c for c in policies if c not in chain_map]
    if unknown:
        raise ValueError(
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
            raise ValueError(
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
        "--no-msa",
        action="store_true",
        help="Give EVERY chain an empty MSA and no templates, so nothing is "
        "searched. Cannot be combined with the per-chain MSA flags.",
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
        policies = design_policies(spec, name, chain_map, ctx.lookup)
        json_path = json_dir / f"{name}.json"
        specified[json_path] = write_af3_json(
            json_path,
            name,
            chain_map,
            args.model_seeds,
            no_msa=args.no_msa,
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
