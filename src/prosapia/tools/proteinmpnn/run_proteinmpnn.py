"""Submit a SLURM array to run ProteinMPNN on designs, spawning a new child table.

Designs are taken from the source table as individuals. To keep the GPU busy, the
submitter auto-groups designs whose params are identical -- the signature
``(chains, fixed_positions, tie_mode, tied_positions)`` -- so each group runs as a
single batched ``protein_mpnn_run`` call (model loaded once). Groups are then
bin-packed onto SLURM array tasks up to ``--designs-per-task`` designs each.

The pipeline (``parse_multiple_chains`` -> optional helper steps -> ``protein_mpnn_run``)
runs inline in ``proteinmpnn.sh``, once per group. Each helper step is opt-in
and gated by a flag below; anything else is deferred to the binary via repeatable
``--set`` (native flags and pre-made jsonl paths alike).

This is a terse, fully-explicit interface over ProteinMPNN's per-chain helper
syntax. Two small mini-languages drive it, and only ``--symmetry`` reads anything
from the structure (its chain names, to size the oligomer).

Chain mini-language (``--chains-to-design``): the chains you design, in ProteinMPNN
order. ``:`` is an inclusive letter range, ``,`` separates:

    --chains-to-design A:C,E     # -> "A B C E"
    --chains-to-design A,C        # -> "A C" (non-contiguous)
    --chains-to-design ''         # design all chains (default)

This one list is passed as ``--chain_list`` to ``assign_fixed_chains`` and, for the
position flags below, to ``make_{fixed,tied}_positions_dict``.

Position mini-language (``--fixed-positions`` / ``--tied-positions``): ``/`` breaks
chains (its groups map one-to-one onto ``--chains-to-design``, in order), ``,``
separates fragments within a chain, ``start:end`` expands inclusively, a single
position passes through; table column expressions live in ``{...}`` islands (resolved
up the lineage with ``+ - * //`` arithmetic), everything else is a literal integer;
outer ``[...]`` optional:

    --fixed-positions 9:23/10,11,18:20,22    # -> "9 10 ... 23, 10 11 18 19 20 22"
    --tied-positions  1:8/1:8                # -> "1 2 3 4 5 6 7 8, 1 2 3 4 5 6 7 8"
    --fixed-positions 24:{hairpin_length-1}/…  # arithmetic + lineage column

Positions are 1-indexed within each parsed chain (ProteinMPNN renumbers every chain
to 1..L), NOT original PDB numbering. Order is preserved and NOT de-duplicated (tied
positions are index-parallel: group j's i-th entry ties to group 0's i-th entry).
The user is responsible for aligning group counts to chains and keeping tied groups
equal length; ProteinMPNN raises on a mismatch.

Symmetry (``--symmetry auto|N``): homo-oligomer convenience with no ProteinMPNN
equivalent as a single switch. It ties all chains via ``make_tied_positions_dict
--homooligomer 1``, and it makes the position mini-language describe a single
asymmetric unit: a lone group is broadcast across the designed chains, since
ProteinMPNN wants one group per chain in ``--chain_list``. ``auto`` takes the order
from the input's polymer chain count, otherwise pass that count as a plain integer;
with no ``--chains-to-design`` the designed chains are the structure's first N.
Mutually exclusive with ``--tied-positions``.

    --fixed-positions 1:3,48:96 --symmetry auto   # that unit, in every chain

Other generalized knobs:
    --bias-aa "D:1.39 E:1.39" global AA composition bias (make_bias_AA); space-
                              separated AA:bias pairs. Empty = no bias.
    --set "--ca_only"         forward a raw protein_mpnn_run.py flag verbatim
                              (repeatable); also accepts pre-made jsonl paths, e.g.
                              --set "--pssm_jsonl /path/pssm.jsonl".

Usage:
    # after diffusion, an explicit per-chain design (reproduces upstream example 5)
    sapia run proteinmpnn outputs/<run> --table diffusion_table --table-label proteinmpnn \\
        --chains-to-design A,C --fixed-positions 9:23/10,11,18:20,22 --tied-positions 1:8/1:8

    # after boltz, a homo-oligomer (reproduces upstream example 6), larger tasks
    sapia run proteinmpnn outputs/<run> --table proteinmpnn_table --table-label proteinmpnn_r2 \\
        --input-column boltz_path --filter filters/filter1_after_boltz.py \\
        --symmetry auto --designs-per-task 20 --num-seq-per-target 10
"""

import json
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from typing import cast

from prosapia.core.executors import volume_path
from prosapia.errors import SapiaError
from prosapia.core import (
    CommonArgs,
    LookupFn,
    ManifestCtx,
)
from prosapia.utils import (
    ensure_pdb,
    expand_chain_spec,
    parse_positions,
    polymer_chain_names,
)


class ProteinMPNNArgs(CommonArgs):
    chains_to_design: str
    fixed_positions: str
    tied_positions: str
    symmetry: str | None
    bias_aa: str
    set: list[str]
    num_seq_per_target: int
    sampling_temp: str
    seed: int
    batch_size: int
    designs_per_task: int


def _parse_chains(spec: str) -> str:
    """Expand the chain mini-language into a space-separated ``--chain_list`` string.

    ``:`` is an inclusive letter range and ``,`` separates: ``A:C,E`` -> ``"A B C E"``.
    Order is preserved (no sort/dedupe). Empty spec -> "" (design all chains). The
    expansion itself is shared (see ``prosapia.utils.expand_chain_spec``).
    """
    return " ".join(expand_chain_spec(spec))


def _parse_positions(
    spec: str,
    lookup: LookupFn,
    name: str,
    *,
    broadcast_to: int | None = None,
) -> str:
    """Expand the position mini-language into a ProteinMPNN ``--position_list``.

    A thin string formatter over the shared ``parse_positions`` (which resolves
    ``{...}`` islands, splits chains on ``/`` and fragments on ``,``, and expands
    ``start:end`` inclusively): per-chain groups joined by ``", "``, positions
    within a group by spaces. Order is preserved and NOT de-duplicated -- tied
    positions are index-parallel (group j's i-th entry ties to group 0's i-th).
    Empty spec -> "". Open-ended ranges are rejected here (no chain length is
    known); alignment and validity are left to ProteinMPNN.

    ``broadcast_to`` (set from ``--symmetry``) replicates a spec that describes a
    SINGLE asymmetric unit across that many chains, so one group can serve a
    homo-oligomer. Only a lone group is replicated: any other count is passed
    through untouched, and ProteinMPNN remains the judge of whether it matches the
    chain list.
    """
    groups = parse_positions(spec, lookup, name)
    if broadcast_to and len(groups) == 1:
        groups = groups * broadcast_to
    return ", ".join(" ".join(str(p) for p in group) for group in groups)


def _check_symmetry_spec(spec: str | None) -> None:
    """Validate the ``--symmetry`` value up front, before anything is submitted.

    Structure-independent, so it runs once per submit rather than per design.
    ``auto`` defers the order to each design's chain count; anything else must be
    a plain integer >= 2, since for ProteinMPNN symmetry only ever means "how many
    chains are tied" -- a point-group id has nothing to contribute.
    """
    if spec is None or spec == "auto":
        return
    try:
        order = int(spec)
    except ValueError:
        raise SapiaError(
            f"--symmetry: expected 'auto' or an integer chain count, got {spec!r} "
            f"(write the number of chains in the oligomer, e.g. --symmetry 12)"
        )
    if order < 2:
        raise SapiaError(f"--symmetry: order must be at least 2, got {order}")


def _resolve_chains(args: ProteinMPNNArgs, pdb_src: Path) -> str:
    """One design's designed-chain list, as a ProteinMPNN ``--chain_list`` string.

    ``--chains-to-design`` wins when given. Otherwise ``--symmetry`` derives the
    list from the structure itself -- the first ``order`` polymer chains, where
    ``auto`` takes every one of them -- so a homo-oligomer needs neither a chain
    spec nor a count. With neither flag, "" leaves every chain designed.
    """
    if args.chains_to_design:
        return _parse_chains(args.chains_to_design)
    if args.symmetry is None:
        return ""
    names = polymer_chain_names(pdb_src)
    order = len(names) if args.symmetry == "auto" else int(args.symmetry)
    return " ".join(names[:order])


def _write_bias_jsonl(spec: str, out_dir: Path) -> str:
    """Write a global AA-bias jsonl from a ``AA:bias`` spec; return its path.

    ``make_bias_AA.py`` is purely generative (no structure input), so we write the
    dict directly (format ``{"D": 1.39, ...}``) and avoid needing the ProteinMPNN
    env on the submit node. Empty spec => no bias (returns "").
    """
    spec = spec.strip()
    if not spec:
        return ""
    bias: dict[str, float] = {}
    for token in spec.split():
        if ":" not in token:
            raise SapiaError(
                f"--bias-aa: malformed pair {token!r} (expected 'AA:bias', "
                f"e.g. 'D:1.39')"
            )
        aa, value = token.split(":", 1)
        try:
            bias[aa] = float(value)
        except ValueError:
            raise SapiaError(f"--bias-aa: bias for {aa!r} is not a number: {value!r}")
    bias_path = out_dir / "bias_AA.jsonl"
    with open(bias_path, "w") as f:
        f.write(json.dumps(bias) + "\n")
    return str(bias_path)


def _mpnn_extra(args: ProteinMPNNArgs, bias_path: str) -> str:
    """Assemble the run-wide protein_mpnn_run.py argv tail (same for every design).

    Typed run flags, then the bias jsonl (if any), then verbatim ``--set`` tokens
    (native flags or pre-made jsonl paths).
    """
    parts = [
        "--num_seq_per_target",
        str(args.num_seq_per_target),
        "--sampling_temp",
        args.sampling_temp,
        "--seed",
        str(args.seed),
        "--batch_size",
        str(args.batch_size),
    ]
    if bias_path:
        parts += ["--bias_AA_jsonl", bias_path]
    parts.extend(args.set)
    return " ".join(parts)


# A design ready to run, and the (chains, fixed_positions, tie_mode, tied_positions)
# signature that decides which designs can share one batched protein_mpnn_run call.
Member = tuple[str, Path]  # (design_name, staged_pdb_source)
Signature = tuple[str, str, str, str]
Subgroup = tuple[Signature, list[Member]]


def _pack_subgroups(chunks: list[Subgroup], max_per_task: int) -> list[list[Subgroup]]:
    """First-fit-pack subgroup chunks (each <= max_per_task) into tasks.

    Each task holds at most ``max_per_task`` designs total, possibly spanning
    several signatures; every subgroup stays intact so batching is preserved.
    """
    tasks: list[list[Subgroup]] = []
    remaining: list[int] = []
    for chunk in chunks:
        size = len(chunk[1])
        for t, cap in enumerate(remaining):
            if size <= cap:
                tasks[t].append(chunk)
                remaining[t] -= size
                break
        else:
            tasks.append([chunk])
            remaining.append(max_per_task - size)
    return tasks


def _symlink_member(pdb_src: Path, inputs_dir: Path, name: str) -> None:
    """Symlink a staged design into ``inputs_dir`` as ``<name>.pdb`` (no copy)."""
    link = inputs_dir / f"{name}.pdb"
    if not link.exists() and not link.is_symlink():
        link.symlink_to(pdb_src)


def build_proteinmpnn_manifest(
    ctx: ManifestCtx[ProteinMPNNArgs],
) -> list[tuple[str, ...]]:
    # A present input --input-column (ctx.ready) already implies the upstream
    # diffusion succeeded (collect writes a _path only on status OK), so no extra
    # input-status prefilter is needed here.
    ready = ctx.ready

    # Run-wide pieces (all structure-independent): argv tail and the bias jsonl.
    bias_path = _write_bias_jsonl(ctx.args.bias_aa, ctx.submission_dir)
    mpnn_extra = _mpnn_extra(ctx.args, bias_path)

    # Guardrails: tying is either the homo-oligomer shortcut or explicit, not both;
    # per-chain positions need a chain list to map their groups onto, which
    # --symmetry can supply from the structure instead.
    _check_symmetry_spec(ctx.args.symmetry)
    if ctx.args.symmetry is not None and ctx.args.tied_positions:
        raise SapiaError(
            "--symmetry (homo-oligomer tie) and --tied-positions (explicit tie) are "
            "mutually exclusive"
        )
    if (
        (ctx.args.fixed_positions or ctx.args.tied_positions)
        and not ctx.args.chains_to_design
        and ctx.args.symmetry is None
    ):
        raise SapiaError(
            "--fixed-positions/--tied-positions require --chains-to-design (their "
            "groups map one-to-one onto those chains), or --symmetry to derive the "
            "chains and broadcast one group across them"
        )

    # Stage each design (CIF->PDB via the shared cache; PDBs returned as-is) and
    # compute its signature. Positions may resolve per-design via lineage, so grouping
    # by signature lets same-param designs share one batched protein_mpnn_run call.
    groups: dict[Signature, list[Member]] = defaultdict(list)
    for design_name in sorted(cast(str, n) for n in ready.index):
        input_path = Path(str(ready.at[design_name, ctx.args.input_column]))
        pdb_src = volume_path(ensure_pdb(input_path, ctx.args.run_dir))
        chains = _resolve_chains(ctx.args, pdb_src)
        # Under --symmetry a lone position group describes one asymmetric unit and
        # is replicated across the designed chains (ProteinMPNN wants one group per
        # chain in --chain_list).
        broadcast = len(chains.split()) if ctx.args.symmetry is not None else None
        fixed_pl = _parse_positions(
            ctx.args.fixed_positions,
            ctx.lookup,
            design_name,
            broadcast_to=broadcast,
        )
        if ctx.args.symmetry is not None:
            tie_mode, tied_pl = "homo", ""
        elif ctx.args.tied_positions:
            tie_mode, tied_pl = (
                "explicit",
                _parse_positions(ctx.args.tied_positions, ctx.lookup, design_name),
            )
        else:
            tie_mode, tied_pl = "", ""
        sig: Signature = (chains, fixed_pl, tie_mode, tied_pl)
        groups[sig].append((design_name, pdb_src))

    # Split each signature group into subgroups of <= X, then bin-pack subgroups
    # into array tasks with a total budget of X designs each.
    x = ctx.args.designs_per_task
    chunks: list[Subgroup] = []
    for sig, members in groups.items():
        for i in range(0, len(members), x):
            chunks.append((sig, members[i : i + x]))
    tasks = _pack_subgroups(chunks, x)

    # Materialize: one grp_<g>/ output dir per subgroup (inputs/ holds symlinks), one
    # sub-manifest per task (a row per subgroup), and a 1-field top-level row per task.
    tasks_dir = ctx.submission_dir / "proteinmpnn_tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    manifest_rows: list[tuple[str, ...]] = []
    gid = 0
    for t, subgroups in enumerate(tasks):
        sub_rows: list[tuple[str, ...]] = []
        for (chains_sig, fixed_pl, tie_mode, tied_pl), members in subgroups:
            grp_dir = ctx.submission_dir / f"grp_{gid}"
            inputs_dir = grp_dir / "inputs"
            inputs_dir.mkdir(parents=True, exist_ok=True)
            for name, pdb_src in members:
                _symlink_member(pdb_src, inputs_dir, name)
            sub_rows.append(
                (
                    str(grp_dir),
                    chains_sig,
                    fixed_pl,
                    tie_mode,
                    tied_pl,
                    mpnn_extra,
                )
            )
            gid += 1
        task_file = tasks_dir / f"task_{t}.tsv"
        with open(task_file, "w") as f:
            for row in sub_rows:
                f.write("\t".join(row) + "\n")
        manifest_rows.append((str(task_file),))

    return manifest_rows


def add_run_proteinmpnn_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--designs-per-task",
        type=int,
        default=10,
        help="Max designs per SLURM array task (default 10). Designs are auto-grouped "
        "by identical params (chains, fixed/tied positions, symmetry) so a group shares "
        "one batched protein_mpnn_run call, and groups are bin-packed up to this budget. "
        "Lower it for more parallelism, raise it for fewer tasks.",
    )
    parser.add_argument(
        "--chains-to-design",
        type=str,
        default="",
        help="Chains to design, in ProteinMPNN order, as a chain mini-language: ':' is "
        "an inclusive letter range and ',' separates (e.g. 'A:C,E' -> 'A B C E'). Passed "
        "as --chain_list to assign_fixed_chains and, for the position flags, to "
        "make_{fixed,tied}_positions_dict. Empty (default): design all chains, or "
        "the structure's first N when --symmetry says so.",
    )
    parser.add_argument(
        "--fixed-positions",
        type=str,
        default="",
        help="Positions to keep FIXED (not redesigned), as a position mini-language: "
        "'/' breaks chains (groups map one-to-one onto --chains-to-design, in order), "
        "',' separates fragments within a chain, 'start:end' is an inclusive range; table "
        "column expressions go in {...} islands (resolved up the lineage with + - * // "
        "arithmetic), everything else is a literal integer. 1-indexed within each parsed "
        "chain. E.g. '9:23/10,11,18:20,22'. One group per designed chain is expected, "
        "unless --symmetry broadcasts a single group across them. Empty (default): "
        "redesign everything.",
    )
    parser.add_argument(
        "--tied-positions",
        type=str,
        default="",
        help="Positions to TIE across chains for symmetric design, same position "
        "mini-language as --fixed-positions (groups map to --chains-to-design; tied "
        "groups must be equal length and are tied index-parallel). E.g. '1:8/1:8'. "
        "Mutually exclusive with --symmetry. Empty (default): no explicit tie.",
    )
    parser.add_argument(
        "--symmetry",
        type=str,
        default=None,
        metavar="AUTO|N",
        help="Homo-oligomer convenience. Ties all chains via make_tied_positions_dict "
        "--homooligomer 1, AND lets --fixed-positions describe a single asymmetric "
        "unit: a lone position group is broadcast across the designed chains. "
        "'auto' takes the order from the input structure's polymer chain count; "
        "otherwise pass that count as a plain integer (e.g. 12 -- ProteinMPNN "
        "symmetry is only ever a number of tied chains, not a point group). With no "
        "--chains-to-design, the designed chains are the structure's first N. "
        "Omitted by default. Mutually exclusive with --tied-positions.",
    )
    parser.add_argument(
        "--bias-aa",
        type=str,
        default="",
        help="Global AA composition bias as space-separated AA:bias pairs "
        "(e.g. 'D:1.39 E:1.39 K:1.39'), applied via make_bias_AA/--bias_AA_jsonl. "
        "Empty (default): no bias.",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="FLAG",
        help="Raw flag forwarded verbatim to protein_mpnn_run.py (repeatable); also "
        "accepts pre-made jsonl paths. E.g. --set '--ca_only', --set '--omit_AAs C', "
        "--set '--pssm_jsonl /path/pssm.jsonl'.",
    )
    parser.add_argument("--num-seq-per-target", type=int, default=2)
    parser.add_argument("--sampling-temp", type=str, default="0.2")
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--batch-size", type=int, default=1)
