"""The ``--chain-spec`` machinery the structure predictors share.

A predictor's MSA and template policy comes from two kinds of source. The flags
(``--msa-file``, ``--msa-empty-chains``, ...) carry no placeholders, so what they
fix is settled once, before any design is looked at. The ``--chain-spec`` file is
keyed by the chain mini-language but its values hold ``{expr}`` islands, so it
means something different for every design and is resolved, and its files staged,
inside the per-design loop.

What lives here is everything that doesn't depend on which predictor is running:
collecting a chain's fields from several sources without letting two of them
claim the same field, parsing the spec's keys, staging a file into the run once
however many designs name it, and refusing an alignment whose query isn't the
chain. Each tool keeps its own native field names, the shape it writes them in,
and whatever rules its own input format imposes.

See :mod:`prosapia.utils.prediction` for the ``--chains`` / ``--positions`` half
of the shared predictor surface.
"""

from dataclasses import dataclass, field
from pathlib import Path
from shutil import copy2
from typing import Any, Iterable

from ..core.executors import volume_path
from .chains import expand_chain_spec
from .msa import a3m_query
from .spec import load_spec_mapping


@dataclass
class ChainSpec:
    """The MSA/template policy of a run, before it is resolved per design.

    ``fields`` is each chain's native fields, ``source`` the flag each came from
    (for the error when two sources set one field) and ``empty`` the chains pinned
    to an empty MSA. ``spec`` is the parsed ``--chain-spec``, left *unresolved*,
    since its values carry ``{expr}`` islands.

    ``dest`` is the submission dir staged files land under and ``base`` the dir a
    relative path in the spec resolves against. ``staged``, ``names`` and
    ``queries`` are the per-design memos, shared by every design through
    ``replace``: a file the whole table shares is copied and parsed once, not once
    per row.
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
    """Give each chain one native field, refusing a chain two sources both speak for.

    An emptied chain can still take ``templates``: an empty alignment beside a
    template is a real setup, and it is what ``--msa-empty-chains`` paired with a
    template was always for. Any other field would contradict the emptying.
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


def load_chain_spec(
    chain_spec: str | None, fields: str
) -> list[tuple[list[str], dict[str, Any]]]:
    """Parse ``--chain-spec`` into ``[(chains, native fields)]``, one entry per key.

    ``fields`` names the tool's own fields, for the errors. The keys are the chain
    mini-language and are expanded here, once: which chains a spec speaks for is the
    same for every design, only its values resolve per design.

    A key's chains stay **together**, because the entry is one policy for all of
    them: the files it names are staged once, under the whole group's tag. Staging
    per letter would give each chain its own copy at its own path, and chains that
    share a sequence are a single entity, which the predictor then refuses for
    holding several policies.
    """
    raw = load_spec_mapping(
        chain_spec, "--chain-spec", f"a mapping of chains to {fields}"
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
                f"--chain-spec {key!r} must be a mapping of {fields}, got "
                f"{type(entry).__name__}"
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


def _excerpt(sequence: str, width: int = 50) -> str:
    """Enough of a sequence to see which one it is."""
    return sequence if len(sequence) <= width else f"{sequence[:width]}..."


def check_msa_queries(
    name: str,
    chain_map: dict[str, str],
    policies: dict[str, dict],
    cache: dict[str, str],
    fields: Iterable[str],
    tool: str,
) -> None:
    """Refuse an alignment whose query isn't the chain's own sequence.

    A predictor reads row 0 of an A3M as the sequence it is folding -- AF3 says so
    outright and dies with ``First MSA sequence ... is not the query_sequence``,
    hours later in a task log. ``fields`` are the policy fields holding an A3M path.
    One A3M serves many designs, so parsed queries are cached by path. A chain the
    design doesn't have is left to the input writer, which has the better message.
    """
    for chain, policy in policies.items():
        sequence = chain_map.get(chain)
        if sequence is None:
            continue
        for field_name in fields:
            path = policy.get(field_name)
            if not path:
                continue
            if path not in cache:
                cache[path] = a3m_query(Path(path))
            if cache[path] != sequence:
                raise ValueError(
                    f"design {name!r}: the {field_name} given for chain {chain} has a "
                    f"different query from the chain itself. {tool} reads the first "
                    "row of an MSA as the sequence it is folding.\n"
                    f"  alignment ({len(cache[path])}): {_excerpt(cache[path])}\n"
                    f"  chain {chain} ({len(sequence)}): {_excerpt(sequence)}\n"
                    f"  {path}\n"
                    "Give an alignment whose query is this sequence, or "
                    f"--msa-empty-chains {chain} to fold it without one."
                )
