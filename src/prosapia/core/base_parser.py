import argparse

from .executors import volume_path


def base_parser(require_table: bool = True) -> argparse.ArgumentParser:
    """Parent parser with arguments shared across all pipeline scripts.

    ``require_table`` defaults True (every collect/array tool needs a source
    table); a create tool passes False since it may not need an input table.
    """
    parser = argparse.ArgumentParser(add_help=False)
    # Absolute from here on: out_dir and every path a manifest or table holds are
    # built from it and read elsewhere (task scripts, container binds, other cwds).
    parser.add_argument("run_dir", type=volume_path)
    parser.add_argument(
        "-t",
        "--table",
        type=str,
        required=require_table,
        default=None,
        help="Name of the TSV table in run_dir (without extension)."
        + (" Required." if require_table else " Optional for a create tool."),
    )
    return parser
