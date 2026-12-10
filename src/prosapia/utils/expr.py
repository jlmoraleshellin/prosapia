"""Opt-in integer-expression evaluator with table-column resolution.

``resolve_expr`` evaluates a small whitelisted arithmetic language where bare
identifiers are resolved as table columns via a lineage ``lookup``. Tools use
it to let users write specs like ``hairpin_length - 1`` or ``{prebundle_length}``
whose values are inherited per-design from the table. ``table.column`` reads one
table of the lineage, e.g. ``{table1_hairpin.hairpin_length}``.

Only integers, column names, ``table.column`` references, and ``+ - * //`` are
allowed; calls, other attributes, and every other node type are rejected.

``resolve_template`` is the string layer (``{expr}`` islands inside a tool's own
mini-language) and ``resolve_tree`` the structured one: a parsed YAML/JSON spec
walked per design, resolving the strings it holds and leaving every other scalar
its own type.
"""

import ast
import operator
import re
from typing import Any

import pandas as pd

from ..core.data_manager import LookupFn
from ..errors import SapiaError

# ``{expr}`` islands inside a template string; the inner expression is resolved
# per-design via resolve_expr and everything outside is left literal.
_PLACEHOLDER = re.compile(r"\{([^}]*)\}")

# Whitelisted binary operators for the safe evaluator.
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
}


def _resolve_column(column: str, lookup: LookupFn, name: str) -> int:
    """Resolve a bare column name to an int via lineage lookup."""
    val = lookup(name, column)
    if val is None or pd.isna(val):
        raise SapiaError(
            f"design {name!r}: column {column!r} not found (or empty) in lineage"
        )
    f = float(val)
    if not f.is_integer():
        raise SapiaError(
            f"design {name!r}: column {column!r}={val!r} is not an integer"
        )
    return int(f)


def _safe_eval(node: ast.AST, lookup: LookupFn, name: str, expr: str) -> int:
    """Evaluate a whitelisted integer-arithmetic AST.

    Bare identifiers and ``table.column`` references are resolved as table columns
    via ``lookup``; calls, other attributes and any other node type are rejected.
    """
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body, lookup, name, expr)
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return node.value
    if isinstance(node, ast.Name):
        return _resolve_column(node.id, lookup, name)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return _resolve_column(f"{node.value.id}.{node.attr}", lookup, name)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return _BIN_OPS[type(node.op)](
            _safe_eval(node.left, lookup, name, expr),
            _safe_eval(node.right, lookup, name, expr),
        )
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _safe_eval(node.operand, lookup, name, expr)
        return v if isinstance(node.op, ast.UAdd) else -v
    raise SapiaError(
        f"design {name!r}: unsupported expression {expr!r} "
        f"(only integers, column names, table.column, and + - * // are allowed)"
    )


def resolve_expr(expr: str, lookup: LookupFn, name: str) -> int:
    """Evaluate an integer arithmetic expression, resolving bare names as table columns.

    ``expr`` may be an integer literal, a bare table column name (resolved up the
    lineage for ``name`` via ``lookup``), a ``table.column`` reference (that one
    table of the lineage), or any ``+ - * //`` combination thereof.
    """
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        raise SapiaError(f"design {name!r}: could not parse expression {expr!r}")
    return _safe_eval(tree, lookup, name, expr)


def resolve_template(template: str, lookup: LookupFn, name: str) -> str:
    """Substitute every ``{expr}`` island in a template with its resolved integer.

    This is the shared, tool-agnostic expression layer: text outside braces is a
    tool's native/mini-language (RFdiffusion contigs, ProteinMPNN position lists,
    ...) and is left verbatim; each ``{expr}`` is resolved via ``resolve_expr``
    (integers, bare table column names, ``table.column``, and ``+ - * //`` up the
    lineage for ``name``).
    """
    return _PLACEHOLDER.sub(
        lambda m: str(resolve_expr(m.group(1), lookup, name)), template
    )


def tree_has_placeholder(obj: Any) -> bool:
    """True if any string key/value anywhere in ``obj`` embeds a ``{expr}`` island.

    Only string leaves are inspected -- structural dict/list braces don't count.
    """
    if isinstance(obj, dict):
        return any(
            tree_has_placeholder(k) or tree_has_placeholder(v) for k, v in obj.items()
        )
    if isinstance(obj, list):
        return any(tree_has_placeholder(v) for v in obj)
    if isinstance(obj, str):
        return bool(_PLACEHOLDER.search(obj))
    return False


def resolve_tree(obj: Any, lookup: LookupFn, name: str) -> Any:
    """Recursively resolve ``{expr}`` placeholders in a parsed spec structure.

    Strings (and dict keys) pass through ``resolve_template``; dicts and lists are
    walked; other scalars (int/float/bool/None) are returned unchanged. So native
    YAML/JSON types are preserved except where a string embeds ``{expr}`` -- including
    non-string KEYS (``1:``, ``true:``), which are left exactly as parsed: a key that
    is not a string cannot hold an island, and stringifying it would rewrite the spec.
    """
    if isinstance(obj, dict):
        return {
            (resolve_template(k, lookup, name) if isinstance(k, str) else k): (
                resolve_tree(v, lookup, name)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [resolve_tree(v, lookup, name) for v in obj]
    if isinstance(obj, str):
        return resolve_template(obj, lookup, name)
    return obj
