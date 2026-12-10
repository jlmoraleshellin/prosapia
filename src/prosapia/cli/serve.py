"""``sapia serve`` -- browse a run_dir's lineage, tables and structures in the browser.

    sapia serve RUN_DIR
    sapia serve RUN_DIR --port 9000 --no-browser
    sapia serve RUN_DIR --roots /data/seeds     # structures stored as absolute paths elsewhere

The page opens only with the access token in the printed address, so other users of
a shared machine cannot read the run.
"""

import secrets
import threading
import webbrowser
from argparse import ArgumentParser, Namespace
from pathlib import Path

from .. import ui
from ..errors import SapiaError


class ServeArgs(Namespace):
    run_dir: Path
    host: str
    port: int
    no_browser: bool
    no_token: bool
    roots: list[Path]


TUNNEL_DOCS = "https://github.com/jlmoraleshellin/prosapia/blob/main/docs/browsing-a-run.md#on-a-cluster"


def build_serve_parser() -> ArgumentParser:
    parser = ArgumentParser(add_help=False)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3613)
    parser.add_argument("--no-browser", action="store_true", help="Don't open a browser tab.")
    parser.add_argument(
        "--no-token",
        action="store_true",
        help="Serve without the access token: anyone who can reach the port can read the run.",
    )
    parser.add_argument(
        "--roots",
        nargs="*",
        type=Path,
        default=[],
        help="Extra directories files may be served from, for tables holding absolute "
        "paths outside the run_dir.",
    )
    return parser


def serve_from_args(args: ServeArgs) -> None:
    import uvicorn

    from ..server.app import build_app

    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir() or not any(run_dir.glob("*.tsv")):
        raise SapiaError(
            f"{ui.display_path(run_dir)} is not a run_dir (no tables found)"
        )
    token = None if args.no_token else secrets.token_urlsafe(16)
    app = build_app(run_dir, roots=args.roots, token=token)
    # 0.0.0.0 listens on every address but is not one a browser can open.
    shown = "localhost" if args.host == "0.0.0.0" else args.host
    url = f"http://{shown}:{args.port}/" + (f"?token={token}" if token else "")
    # Each line is flushed, so the address shows at once in a job log too.
    ui.step("Serving", ui.display_path(run_dir))
    ui.detail("open", url)
    ui.detail("hint", f"on a cluster, open it through an SSH tunnel: {TUNNEL_DOCS}")
    if not args.no_browser:
        threading.Timer(0.7, webbrowser.open, [url]).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
