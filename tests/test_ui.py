import subprocess
import sys

import pytest

from prosapia import ui
from prosapia.cli.cli import _report
from prosapia.errors import SapiaError


@pytest.fixture(autouse=True)
def quiet():
    ui.set_verbose(False)
    yield
    ui.set_verbose(False)


def test_messages_go_to_stderr_plain_when_captured(capsys):
    ui.step("Submitted", "40 designs to slurm", elapsed=1.23)
    ui.detail("logs", "/runs/demo/logs")
    ui.warn("2 designs failed", names=["d07", "d19"], hint="see the logs")
    out, err = capsys.readouterr()
    assert out == ""
    assert "\x1b[" not in err  # no colour codes off a terminal
    assert "Submitted 40 designs to slurm in 1.2s\n  logs: /runs/demo/logs\n" in err
    assert err.startswith("Submitted")
    assert "warning: 2 designs failed (d07, d19)" in err
    assert "hint: see the logs" in err


def test_text_is_escaped(capsys):
    ui.step("Selected", "chains [A,B] from [bold]x[/bold]")
    assert "chains [A,B] from [bold]x[/bold]" in capsys.readouterr().err


def test_long_lines_are_not_wrapped(capsys):
    path = "/very/long/" + "x" * 300
    ui.detail("logs", path)
    assert path in capsys.readouterr().err


def test_debug_only_when_verbose(capsys):
    ui.debug("sbatch --array=1-4")
    assert capsys.readouterr().err == ""
    ui.set_verbose(True)
    ui.debug("sbatch --array=1-4")
    assert "sbatch --array=1-4" in capsys.readouterr().err


def test_status_nests_and_traces_with_verbose(capsys):
    ui.set_verbose(True)
    with ui.status("Submitting proteinmpnn"):
        ui.update("reading rfd_t1")
        with ui.status("Collecting proteinmpnn"):
            pass
        ui.update("sending to slurm")
    ui.update("ignored without a spinner")
    err = capsys.readouterr().err
    assert "Submitting proteinmpnn · reading rfd_t1…" in err
    assert "Collecting proteinmpnn…" in err
    assert "Submitting proteinmpnn · sending to slurm…" in err
    assert "ignored" not in err


@pytest.mark.parametrize(
    "names, expected",
    [
        ([], ""),
        (["a", "b"], "a, b"),
        ([f"d{i}" for i in range(8)], "d0, d1, d2, d3, d4 … +3"),
    ],
)
def test_preview(names, expected):
    assert ui.preview(names) == expected


@pytest.mark.parametrize(
    "seconds, expected",
    [(0.84, "0.8s"), (42.2, "42s"), (133, "2m13s"), (3840, "1h04m")],
)
def test_format_elapsed(seconds, expected):
    assert ui.format_elapsed(seconds) == expected


def test_plural():
    assert ui.plural(1, "design") == "1 design"
    assert ui.plural(3, "design") == "3 designs"


def test_report_sapia_error_has_no_traceback(capsys):
    exc = SapiaError("run_dir runs/x does not exist", hint="sapia new-run --label x")
    exc.add_note("nothing was written")
    assert _report(exc) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "error: run_dir runs/x does not exist" in err
    assert "hint: sapia new-run --label x" in err
    assert "note: nothing was written" in err


def test_report_bug_shows_traceback_then_error(capsys):
    try:
        {}["missing"]
    except KeyError as exc:
        assert _report(exc) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert err.rstrip().splitlines()[-2].startswith("error: KeyError")
    assert "looks like a bug" in err


def test_report_exit_codes(capsys):
    assert _report(SystemExit("bad flag combo")) == 1
    assert "error: bad flag combo" in capsys.readouterr().err
    assert _report(SystemExit(3)) == 3
    assert _report(KeyboardInterrupt()) == 130


def test_cli_reports_errors_without_traceback(tmp_path):
    """End to end: a user mistake exits 1 with an error line, no traceback."""
    code = "from prosapia.cli.cli import main; main()"
    out = subprocess.run(
        [sys.executable, "-c", code, "init", "--print", "--config"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert out.returncode == 1
    assert "error:" in out.stderr and "Traceback" not in out.stderr


def test_verbose_flag_before_and_after_verb(tmp_path):
    code = "from prosapia.cli.cli import main; main()"
    for argv in (["-v", "new-run", "--help"], ["new-run", "-v", "--help"]):
        out = subprocess.run(
            [sys.executable, "-c", code, *argv],
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        assert out.returncode == 0, out.stderr


def test_console_sees_through_the_live_display_proxy(monkeypatch):
    """A spinner swaps sys.stderr for rich's FileProxy; messages printed meanwhile
    must go through the console that owns the live display, not a new one."""
    from rich.file_proxy import FileProxy

    c = ui.console()
    monkeypatch.setattr(sys, "stderr", FileProxy(c, sys.stderr))
    assert ui.console() is c
