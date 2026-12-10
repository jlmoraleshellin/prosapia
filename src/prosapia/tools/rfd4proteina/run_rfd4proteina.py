#!/usr/bin/env python3
"""Submit RFD4-Proteina (``rfd4-generate``) tasks from a condition spec.

RFD4-Proteina is spec-driven: one YAML/JSON file holds ``{design_key: example}``
entries, each naming its own CIF ``input`` plus a ``contig`` and ``conditions``.
``rfd4-generate`` is pointed at that file and told which keys to run. This tool
keeps that file as the interface rather than growing a flag per condition, and
adds the two things a spec alone cannot express: which keys run in which task,
and how a spec is instantiated per table row.

Two shapes, chosen by ``--table``:

ROOT (no ``-t``)
    Every top-level key of ``--spec`` is a design and carries its own ``input``.
    The spec and its structures are staged into the submission dir, so the run
    is reproducible from the leaf alone. ``--num-replicates`` designs per key are
    split across ``--num-jobs`` tasks.

CHILD (``-t`` plus ``-i`` naming a CIF column)
    ``--spec`` is a ONE-KEY template with no ``input``, whose strings may carry
    ``{expr}`` islands resolved per row up the lineage. It is instantiated once
    per ready row, and ``--shard-size`` rows are packed into one task.

Bookkeeping goes into the submission's ``meta.json`` through ``ctx.write_meta``:
the collector reads ``tasks`` / ``rows`` from the submission it is handed, and
``root_designs`` is what a root collect iterates.
"""

import random
import re
import shutil
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

import yaml

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.executors import volume_path
from prosapia.errors import SapiaError
from prosapia.utils import resolve_template, resolve_tree

SPEC_DIRNAME = "spec"
# Not {braces}: those are the {expr} island syntax, whose grammar is integers only.
TARGET_TOKEN = "@TARGET_SEGMENTS@"
TASKS_DIRNAME = "tasks"
STAGED_SPEC_NAME = "spec.yaml"

# The value -i holds when the caller never passed one. Must equal spec.py's default.
NO_INPUT_COLUMN = "not applicable"

_DESIGN_KEY = re.compile(r"^[A-Za-z0-9_]+$")


class RFD4ProteinaArgs(CommonArgs):
    spec: str
    designs: str | None
    contig: str | None
    num_replicates: int
    num_jobs: int
    shard_size: int
    seed: int | None
    design_prefix: str | None
    compile_model: bool
    no_prevalidate: bool
    quiet_model: bool
    set: list[str]
    target_segments: str | None


def add_run_rfd4proteina_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--spec",
        type=str,
        required=True,
        help="REQUIRED. Condition spec (.yaml/.yml/.json). ROOT run (no -t): every "
        "top-level key is a design and carries its own CIF `input`, resolved against "
        "THIS file's directory. CHILD run (-t): a TEMPLATE with one key and NO "
        "`input`, whose contig/conditions may carry {expr} islands resolved per row. "
        "Allowed fields: input, input_as_annotated_cif, contig, conditions, plus the "
        "reserved top-level `global_args`.",
    )
    parser.add_argument(
        "--designs",
        type=str,
        default=None,
        help="ROOT only: comma-separated subset of the spec's design keys (default: "
        "all). In a child run select rows with -f/-w.",
    )
    parser.add_argument(
        "--contig",
        type=str,
        default=None,
        help="Contig written into EVERY design key that runs, replacing the spec's own "
        "(a missing key gains it). Default: the spec is untouched. Verbatim and "
        "unchecked: rfd4 syntax (one comma-separated string, `/0` chain break, "
        "label_seq_id residue ids, designed segments as length ranges), not rfd3's. "
        "ROOT: set in the staged copy of the spec after --designs; the spec file is "
        "not modified; {expr} islands are not resolved. CHILD: set on the template "
        "before {expr} resolution, so islands are resolved per row, e.g. "
        "'60-80, /0, A1-{rfd4proteina_n_preserved_found}'. May contain "
        f"{TARGET_TOKEN}, substituted when --target-segments is given. An empty string "
        "is written as an empty string.",
    )
    parser.add_argument(
        "--num-replicates",
        type=int,
        default=1,
        help="Designs per design key. ROOT: the TOTAL per key, which --num-jobs splits "
        "across tasks. CHILD: the number per ROW, so the run is rows x this. Default 1.",
    )
    parser.add_argument(
        "--num-jobs",
        type=int,
        default=1,
        help="ROOT only: tasks to split each key's replicates across. In a child run "
        "the rows are the fan-out and --shard-size is the packing. Default 1.",
    )
    parser.add_argument(
        "--shard-size",
        type=int,
        default=4,
        help="CHILD only: table rows packed into one `rfd4-generate` call, run in "
        "series with the weights loaded once. Default 4 (lower than rfdiffusion3's 10: "
        "a task holds shard_size x --num-replicates designs and upstream publishes no "
        "per-design runtime). Raise it once a run has been measured.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Base seed; task k runs with base + k. Unset, a base is drawn once; it is "
        "recorded in the submission's meta.json, in manifest field 5 and in each "
        "task's log, but not in the table. Upstream's own default is `seed + job_id` "
        "with job_id 0, i.e. identical designs from every task.",
    )
    parser.add_argument(
        "--design-prefix",
        type=str,
        default=None,
        help="Prefix for ROOT row names and for CHILD shard directories only (default: "
        "none). ROOT rows are <prefix><design_key>_t<task>_<replicate>; CHILD rows "
        "stay <parent_row>_<replicate>, so two child runs from one parent table into "
        "the same child table collide on row names. --table-label forks a child run.",
    )
    parser.add_argument(
        "--compile-model",
        action="store_true",
        help="Re-enable torch.compile (drops the preset's compile_lengths: null). OFF "
        "by default: the warm-up costs minutes and its cache dies with the container.",
    )
    parser.add_argument(
        "--no-prevalidate",
        action="store_true",
        help="Skip prevalidate_inputs, which is ON by default so a bad spec fails "
        "before the first sample. It runs AFTER the weights load, so it saves GPU "
        "time, not model-load time.",
    )
    parser.add_argument(
        "--quiet-model",
        action="store_true",
        help="Run with verbose=false (upstream's default). Verbose is ON here because "
        "the per-design condition summary is the only place a condition that matched "
        "ZERO atoms shows, and that is not an error upstream.",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Raw Hydra override, verbatim and repeatable (e.g. --set batch_size=4). "
        "Hydra syntax is key=value, never --key value. An override naming one of this "
        "tool's own overrides (inference_experiment, metrics_tags, skip_existing, "
        "compress_outputs, save_chain_of_interest, verbose, prevalidate_inputs, "
        "compile_lengths) replaces it; inputs, out_dir, subset_to_examples, "
        "num_replicates and seed are fixed arguments of the task script and are not "
        "deduplicated (what Hydra does with a duplicate key is not established here). "
        "Overrides reach the program by word splitting, so a value must contain no "
        "SPACE (write [a,b], never [a, b]); do not pass ~metrics (unnecessary, and "
        "bash tilde-expands it).",
    )
    parser.add_argument(
        "--target-segments",
        type=str,
        default=None,
        help="Run-level target crop, substituted into the spec wherever the literal "
        f"{TARGET_TOKEN} appears. Comma-separated contig tokens in the INPUT frame, "
        "chain breaks included, e.g. 'B71-183, /0, B207-262'. {expr} islands are "
        "resolved per row in a child run. Nothing checks that the residues exist.",
    )


def _load_spec(spec_path: Path) -> dict[str, Any]:
    if not spec_path.is_file():
        raise SapiaError(
            f"--spec {spec_path} does not exist",
            hint="pass the path to a .yaml/.yml/.json condition spec",
        )
    spec = yaml.safe_load(spec_path.read_text())  # YAML is a JSON superset
    if not isinstance(spec, dict):
        raise SapiaError(
            f"--spec {spec_path} is not a mapping of design keys",
            hint="the top level must be {design_key: {input, contig, conditions}}",
        )
    return spec


def _examples(spec: dict[str, Any]) -> dict[str, dict]:
    """Design keys with ``global_args`` folded in, as upstream's split_global_args does."""
    global_args = spec.get("global_args", {})
    return {
        key: {**global_args, **example}
        for key, example in spec.items()
        if key != "global_args"
    }


def _with_contig(design: dict, contig: str | None) -> dict:
    return design if contig is None else {**design, "contig": contig}


def _input_paths(example: dict, spec_dir: Path) -> list[Path]:
    raw = example["input"]
    entries = [raw] if isinstance(raw, str) else list(raw)
    # Upstream resolves a relative input against the SPEC FILE's directory.
    return [
        p if p.is_absolute() else (spec_dir / p).resolve() for p in map(Path, entries)
    ]


def _unique_name(name: str, taken: set[str]) -> str:
    candidate, index = name, 2
    while candidate in taken:
        candidate = f"{index}_{name}"
        index += 1
    return candidate


def _stage(
    examples: dict[str, dict],
    spec: dict[str, Any],
    spec_path: Path,
    staging: Path,
) -> Path:
    """Copy a root spec and its structures into one dir, rewriting `input` to basenames.

    Upstream resolves a relative input against the spec file's own directory, so a spec
    copied alone would look in the wrong place and ``../../x.cif`` would escape the leaf.
    """
    staging.mkdir(parents=True, exist_ok=True)
    spec_dir = spec_path.parent

    staged_names: dict[Path, str] = {}
    for key, example in examples.items():
        if "input" not in example:
            raise SapiaError(
                f"--spec design key {key!r} has no `input`",
                hint="a ROOT run needs a CIF per key; for a template run pass -t/-i",
            )
        for source in _input_paths(example, spec_dir):
            if source in staged_names:
                continue
            if not source.is_file():
                raise SapiaError(f"--spec design key {key!r}: {source} does not exist")
            staged_names[source] = _unique_name(source.name, set(staged_names.values()))
            shutil.copy2(source, staging / staged_names[source])

    staged_spec: dict[str, Any] = {}
    if isinstance(spec.get("global_args"), dict):
        staged_spec["global_args"] = dict(spec["global_args"])
    for key, example in examples.items():
        rewritten = dict(example)
        names = [staged_names[s] for s in _input_paths(example, spec_dir)]
        rewritten["input"] = names[0] if isinstance(example["input"], str) else names
        staged_spec[key] = rewritten

    out = staging / STAGED_SPEC_NAME
    out.write_text(
        yaml.safe_dump(staged_spec, sort_keys=False, default_flow_style=False)
    )
    shutil.copy2(spec_path, staging / f"original{spec_path.suffix}")
    return out


def _write_child_spec(
    instantiated: dict[str, dict], spec_path: Path, staging: Path
) -> Path:
    """Write the instantiated child spec with ABSOLUTE inputs, copying no structures."""
    staging.mkdir(parents=True, exist_ok=True)
    out = staging / STAGED_SPEC_NAME
    out.write_text(
        yaml.safe_dump(instantiated, sort_keys=False, default_flow_style=False)
    )
    shutil.copy2(spec_path, staging / f"template{spec_path.suffix}")
    return out


def _substitute_target(obj: Any, segments: str) -> Any:
    """Replace ``@TARGET_SEGMENTS@`` everywhere in a PARSED spec tree."""
    if isinstance(obj, dict):
        return {
            (
                k.replace(TARGET_TOKEN, segments) if isinstance(k, str) else k
            ): _substitute_target(v, segments)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_substitute_target(v, segments) for v in obj]
    if isinstance(obj, str):
        return obj.replace(TARGET_TOKEN, segments)
    return obj


def _row_keys(names: list[str]) -> dict[str, str]:
    """``{row_name: design_key}``, raising when two rows sanitise to one key.

    A collision would share one output directory, and the second design would
    overwrite the first with no error anywhere.
    """
    keys: dict[str, str] = {}
    source_of: dict[str, str] = {}
    for name in names:
        key = re.sub(r"[^A-Za-z0-9_]", "_", name)
        if key in source_of:
            raise SapiaError(
                f"row names {source_of[key]!r} and {name!r} both sanitise to the design "
                f"key {key!r}",
                hint="rename one row or filter one out with -f/-w",
            )
        source_of[key] = name
        keys[name] = key
    return keys


def _override_key(token: str) -> str:
    return token.split("=", 1)[0].lstrip("+~").strip()


def _tool_overrides(args: RFD4ProteinaArgs) -> list[str]:
    return [
        # quickstart composes NO metrics group and runs eagerly (compile_lengths: null).
        "inference_experiment=quickstart",
        # Belt and braces if a caller swaps the experiment: refolding metrics would
        # need an AF2/AF3/OpenFold3 runtime this tool does not carry.
        "metrics_tags=[]",
        # Upstream's default is true, which silently skips any design whose
        # *_generated.cif already exists and still reports success. prosapia's
        # --force/label rules own the rerun contract.
        "skip_existing=false",
        # The collector reads plain CIF with gemmi; .cif.zst would need a decoder.
        "compress_outputs=false",
        "save_chain_of_interest=false",
        f"verbose={'false' if args.quiet_model else 'true'}",
        f"prevalidate_inputs={'false' if args.no_prevalidate else 'true'}",
    ] + ([] if args.compile_model else ["compile_lengths=null"])


def _resolved_overrides(args: RFD4ProteinaArgs) -> str:
    """This tool's Hydra overrides, minus any key the caller set with --set.

    Hydra refuses the same key twice, so a user override must replace ours rather
    than join it. The result is written verbatim into manifest field 8, which is
    the record of what actually ran.
    """
    user_keys = {_override_key(s) for s in args.set}
    kept = [o for o in _tool_overrides(args) if _override_key(o) not in user_keys]
    return " ".join(kept + list(args.set))


def _split_replicates(total: int, njobs: int) -> list[int]:
    """Even split, remainder to the lowest task ids, as upstream's split_replicates_by_job."""
    per, remainder = divmod(total, njobs)
    return [per + (1 if i < remainder else 0) for i in range(njobs)]


def _base_seed(args: RFD4ProteinaArgs) -> int:
    return (
        args.seed if args.seed is not None else random.SystemRandom().randrange(2**31)
    )


def _manifest_row(
    group: str,
    keys: list[str],
    task: int,
    replicates: int,
    seed: int,
    spec_arg: Path,
    tasks_root: Path,
    overrides: str,
) -> tuple[str, ...]:
    return (
        group,
        ",".join(keys),
        str(task),
        str(replicates),
        str(seed),
        str(spec_arg),
        str(tasks_root / group),
        overrides,
        str(len(keys) * replicates),
    )


def _build_root(
    ctx: ManifestCtx[RFD4ProteinaArgs], spec_path: Path
) -> list[tuple[str, ...]]:
    args = ctx.args
    raw_spec = _load_spec(spec_path)
    examples = _examples(raw_spec)

    # The key rides in the comma-joined `subset_to_examples` field and the collector's
    # `{key}_[0-9]*` glob, so a comma or a glob character would corrupt both.
    for key in examples:
        if not _DESIGN_KEY.match(key):
            raise SapiaError(
                f"--spec design key {key!r} must match [A-Za-z0-9_]+",
                hint="rename the key in the spec file",
            )

    if args.designs:
        wanted = [k.strip() for k in args.designs.split(",") if k.strip()]
        unknown = [k for k in wanted if k not in examples]
        if unknown:
            raise SapiaError(
                f"--designs names key(s) not in the spec: {', '.join(unknown)}",
                hint=f"the spec holds {', '.join(examples) or '(nothing)'}",
            )
        examples = {k: examples[k] for k in wanted}

    if not examples:
        raise SapiaError(f"--spec {spec_path} holds no design keys")

    examples = {k: _with_contig(v, args.contig) for k, v in examples.items()}

    if args.target_segments:
        examples = {
            k: _substitute_target(v, args.target_segments) for k, v in examples.items()
        }

    staged_spec = _stage(
        examples, raw_spec, spec_path, ctx.submission_dir / SPEC_DIRNAME
    )
    base_seed = _base_seed(args)
    overrides = _resolved_overrides(args)
    tasks_root = volume_path(ctx.submission_dir) / TASKS_DIRNAME
    spec_arg = volume_path(staged_spec)

    shares = _split_replicates(args.num_replicates, args.num_jobs)
    prefix = args.design_prefix or ""

    rows: list[tuple[str, ...]] = []
    groups: list[str] = []
    task_meta: dict[str, dict[str, Any]] = {}
    task_index = 0
    for key in examples:
        for job, share in enumerate(shares):
            group = f"{prefix}{key}_t{job}"
            seed = base_seed + task_index
            rows.append(
                _manifest_row(
                    group, [key], job, share, seed, spec_arg, tasks_root, overrides
                )
            )
            groups.append(group)
            task_meta[group] = {"n_replicates_task": share, "keys": [key]}
            task_index += 1

    # A root run has no parent table for collect to iterate; the group names are the
    # only thing it can key off, and the framework unions `root_designs` across every
    # submission of this leaf.
    ctx.write_meta(
        mode="root",
        tasks_root=str(tasks_root),
        tasks=task_meta,
        base_seed=base_seed,
        root_designs=groups,
    )
    return rows


def _build_child(
    ctx: ManifestCtx[RFD4ProteinaArgs], spec_path: Path
) -> list[tuple[str, ...]]:
    args = ctx.args
    parsed = _examples(_load_spec(spec_path))
    if len(parsed) != 1:
        raise SapiaError(
            f"--spec {spec_path.name} holds {len(parsed)} design keys; a CHILD run "
            "needs exactly one, used as the per-row template",
            hint="split the spec, or drop -t for a ROOT run over every key",
        )
    template = _with_contig(next(iter(parsed.values())), args.contig)
    if "input" in template:
        raise SapiaError(
            f"--spec {spec_path.name} sets `input`, but a CHILD run takes each row's "
            f"structure from -i/--input-column ({args.input_column!r})",
            hint="remove `input` from the template",
        )

    instantiated: dict[str, dict] = {}
    row_meta: dict[str, dict[str, Any]] = {}
    names: list[str] = []
    keys = _row_keys([str(n) for n in ctx.ready.index])
    for name in map(str, ctx.ready.index):
        cif = str(ctx.ready.at[name, args.input_column]).strip()
        if not volume_path(cif).exists():
            ctx.skip(name, f"{args.input_column} file missing")
            continue
        try:
            resolved = resolve_tree(template, ctx.lookup, name)
            if args.target_segments:
                segments = resolve_template(args.target_segments, ctx.lookup, name)
                resolved = _substitute_target(resolved, segments)
        except SapiaError as e:
            # One bad row (an unresolvable {expr}) shouldn't sink the whole array.
            ctx.skip(name, str(e))
            continue
        resolved["input"] = str(volume_path(cif))
        instantiated[keys[name]] = resolved
        row_meta[name] = {"design_key": keys[name]}
        names.append(name)

    if not names:
        return []

    staged_spec = _write_child_spec(
        instantiated, spec_path, ctx.submission_dir / SPEC_DIRNAME
    )
    base_seed = _base_seed(args)
    overrides = _resolved_overrides(args)
    tasks_root = volume_path(ctx.submission_dir) / TASKS_DIRNAME
    spec_arg = volume_path(staged_spec)
    prefix = args.design_prefix or ""

    rows: list[tuple[str, ...]] = []
    task_meta: dict[str, dict[str, Any]] = {}
    for shard, start in enumerate(range(0, len(names), args.shard_size)):
        chunk = names[start : start + args.shard_size]
        group = f"{prefix}shard{shard}"
        shard_keys = [keys[n] for n in chunk]
        rows.append(
            _manifest_row(
                group,
                shard_keys,
                shard,
                args.num_replicates,
                base_seed + shard,
                spec_arg,
                tasks_root,
                overrides,
            )
        )
        task_meta[group] = {"keys": shard_keys}
        for name in chunk:
            row_meta[name].update(
                {"group": group, "n_replicates_task": args.num_replicates}
            )

    ctx.write_meta(
        mode="child",
        tasks_root=str(tasks_root),
        tasks=task_meta,
        rows=row_meta,
        base_seed=base_seed,
    )
    return rows


def build_rfd4proteina_manifest(
    ctx: ManifestCtx[RFD4ProteinaArgs],
) -> list[tuple[str, ...]]:
    spec_path = Path(ctx.args.spec).resolve()
    if ctx.args.table is None:
        return _build_root(ctx, spec_path)
    if ctx.args.input_column == NO_INPUT_COLUMN:
        raise SapiaError(
            "a CHILD run (-t) needs -i/--input-column naming a CIF column",
            hint="rfd4-proteina reads CIF only; PDB columns are not converted",
        )
    return _build_child(ctx, spec_path)


__all__ = [
    "TARGET_TOKEN",
    "NO_INPUT_COLUMN",
    "SPEC_DIRNAME",
    "STAGED_SPEC_NAME",
    "TASKS_DIRNAME",
    "add_run_rfd4proteina_args",
    "build_rfd4proteina_manifest",
]
