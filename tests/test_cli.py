import subprocess
import sys


def test_cli_import_skips_pandas():
    """Building the CLI (help, completion) must not import pandas or any tool."""
    code = "import sys, prosapia.cli.cli; print('pandas' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.strip() == "False", out.stderr
