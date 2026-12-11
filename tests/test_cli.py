import subprocess
import sys
from importlib import import_module

import pytest

from prosapia.cli.cli import _VERBS


@pytest.mark.parametrize("verb", sorted(_VERBS))
def test_verb_follows_module_convention(verb):
    """``sapia <verb>`` loads ``cli/<module>.py`` with ``build_<module>_parser`` and
    ``<module>_from_args`` (``module`` = verb with ``-`` as ``_``)."""
    module = verb.replace("-", "_")
    mod = import_module(f"prosapia.cli.{module}")
    assert callable(getattr(mod, f"build_{module}_parser"))
    assert callable(getattr(mod, f"{module}_from_args"))


def test_cli_import_skips_pandas():
    """Building the CLI (help, completion) must not import pandas or any tool."""
    code = "import sys, prosapia.cli.cli; print('pandas' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.strip() == "False", out.stderr
