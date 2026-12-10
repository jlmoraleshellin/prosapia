"""Everything ``sapia`` tells the user while it works, written to stderr.

Command *results* (a new run_dir path, a table name) are not messages: print those to
stdout so ``$(sapia ...)`` captures exactly them.

Only the imperative shell calls this module: the drivers, the executors and the CLI
verbs. Planning and data functions return what happened (counts, names) and let their
caller report it; tool hooks report through capabilities the driver injects
(``ctx.skip``).

Each helper styles only its own fixed parts (verb, label, prefix) and escapes the
text it is given, so ``[A,B]`` chain specs or bracketed paths print as written.
Colours and spinners appear only on a terminal; piped or captured output is plain.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from rich.console import Console
from rich.file_proxy import FileProxy
from rich.markup import escape
from rich.status import Status

_verbose = False
_console: Console | None = None
_status: Status | None = None
_titles: list[str] = []  # the active spinner's title stack (innermost last)


def console() -> Console:
    """The stderr console, rebuilt when ``sys.stderr`` is swapped (e.g. pytest).

    A running spinner or bar swaps ``sys.stderr`` for rich's ``FileProxy``; that is
    the same stream, and printing through the console that owns the live display is
    what keeps messages on their own lines above it.
    """
    global _console
    stream = sys.stderr
    if isinstance(stream, FileProxy):
        stream = stream.rich_proxied_file
    if _console is None or _console.file is not stream:
        _console = Console(file=stream, highlight=False, soft_wrap=True)
    return _console


def set_verbose(on: bool) -> None:
    global _verbose
    _verbose = on


def is_verbose() -> bool:
    return _verbose


# ---- formatting helpers (pure) ---------------------------------------------------


def plural(n: int, noun: str) -> str:
    """``1 design`` / ``3 designs``."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def preview(names: Iterable[object], limit: int = 5) -> str:
    """``d01, d07, d12 … +9``: the first ``limit`` names and how many more."""
    names = [str(n) for n in names]
    shown = ", ".join(names[:limit])
    return shown + (f" … +{len(names) - limit}" if len(names) > limit else "")


def display_path(path: object) -> str:
    """``path`` relative to the working directory when inside it, else as given."""
    p = Path(str(path))
    try:
        return str(p.relative_to(Path.cwd())) or "."
    except ValueError:
        return str(p)


def format_elapsed(seconds: float) -> str:
    """``0.8s``, ``42s``, ``2m13s``, ``1h04m``."""
    if seconds < 10:
        return f"{seconds:.1f}s"
    s = round(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


# ---- messages --------------------------------------------------------------------


def step(verb: str, msg: str, *, elapsed: float | None = None) -> None:
    """A finished step: ``Submitted 40 designs to slurm (job 81234)``.
    Past tense verbs; ``elapsed`` (seconds) appends a dim ``in 1.2s``."""
    tail = f" [dim]in {format_elapsed(elapsed)}[/]" if elapsed is not None else ""
    console().print(f"[bold green]{escape(verb)}[/] {escape(msg)}{tail}")


def detail(label: str, value: object) -> None:
    """``  logs: <path>``, indented under the last step."""
    console().print(f"  [dim]{escape(label)}:[/] {escape(str(value))}")


def item(text: str) -> None:
    """``  <text>``: one entry of a list under the last step (what a clean removes)."""
    console().print(f"  {escape(text)}")


def next_step(cmd: str) -> None:
    """The command the user most likely runs next."""
    console().print(f"  [dim]next:[/] [cyan]{escape(cmd)}[/]")


def warn(
    msg: str, names: Iterable[object] | None = None, hint: str | None = None
) -> None:
    """``warning: <msg>``; ``names`` appends a short preview, e.g. ``(d07, d19)``."""
    c = console()
    tail = f" ({escape(preview(names))})" if names is not None else ""
    c.print(f"[bold yellow]warning:[/] {escape(msg)}{tail}")
    if hint:
        c.print(f"  [dim]hint:[/] {escape(hint)}")


def error(msg: str, hint: str | None = None, notes: Iterable[str] = ()) -> None:
    """``error: <msg>`` with optional ``hint:`` and ``note:`` lines. Code raises
    ``SapiaError`` rather than calling this; ``sapia``'s entrypoint reports it."""
    c = console()
    c.print(f"[bold red]error:[/] {escape(msg)}")
    if hint:
        c.print(f"  [dim]hint:[/] {escape(hint)}")
    for note in notes:
        c.print(f"  [dim]note:[/] {escape(note)}")


def debug(msg: str) -> None:
    """Internal detail, shown only with ``-v``."""
    if _verbose:
        console().print(f"[dim]{escape(msg)}[/]")


# ---- spinner ---------------------------------------------------------------------


def _status_text(title: str, detail: str | None = None) -> str:
    text = f"[bold]{escape(title)}[/]"
    if detail:
        text += f" [dim]· {escape(detail)}[/]"
    return text + "…"


@contextmanager
def status(title: str) -> Iterator[None]:
    """Show a spinner reading ``title…`` while the block runs, so a slow step never
    looks like a hang. Inside it, ``update(detail)`` shows ``title · detail…``.

    One spinner at a time: a nested ``status`` retitles the running one until it
    exits. Nothing is drawn when stderr is not a terminal (with ``-v``, each title
    and update is printed as a debug line instead).
    """
    global _status
    _titles.append(title)
    owner = _status is None
    if _status is None:
        _status = console().status(_status_text(title), spinner="dots")
        _status.start()
    else:
        _status.update(_status_text(title))
    spinner = _status
    _trace(title)
    try:
        yield
    finally:
        _titles.pop()
        if owner:
            spinner.stop()
            _status = None
        else:
            spinner.update(_status_text(_titles[-1]))


def update(detail: str) -> None:
    """Set the running spinner's detail (``title · detail…``); a no-op without one."""
    if _status is None:
        return
    _status.update(_status_text(_titles[-1], detail))
    _trace(f"{_titles[-1]} · {detail}")


def _trace(text: str) -> None:
    """Spinner text as a debug line where no spinner is drawn (logs, agents)."""
    if not console().is_terminal:
        debug(f"{text}…")


# ---- progress bar ----------------------------------------------------------------

ProgressFn = Callable[..., None]  # report(done, running=0, failed=0)


@contextmanager
def progress(title: str, total: int) -> Iterator[ProgressFn]:
    """A task bar for work with a known size: ``title ━━━╺━━ 31/40 · 4 running ·
    1 failed · 0:02:13``. Yields ``report(done, running=0, failed=0)``; safe to call
    from worker threads. Pauses the running spinner (one live display at a time) and
    is cleared when done, so only the caller's summary line remains.
    """
    from rich.progress import (
        BarColumn,
        MofNCompleteColumn,
        Progress,
        SpinnerColumn,
        TextColumn,
        TimeElapsedColumn,
    )

    if not console().is_terminal:  # nothing to draw (and Live would print a newline)
        yield lambda done, running=0, failed=0: None
        return
    paused = _status
    if paused is not None:
        paused.stop()
    bar = Progress(
        SpinnerColumn(),
        TextColumn("[bold]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("{task.fields[extra]}"),
        TimeElapsedColumn(),
        console=console(),
        transient=True,
    )
    task = bar.add_task(escape(title), total=total, extra="")

    def report(done: int, running: int = 0, failed: int = 0) -> None:
        extra = [f"[dim]{running} running[/]"] if running else []
        if failed:
            extra.append(f"[red]{failed} failed[/]")
        bar.update(task, completed=done, extra=" · ".join(extra))

    try:
        with bar:
            yield report
    finally:
        if paused is not None:
            paused.start()
