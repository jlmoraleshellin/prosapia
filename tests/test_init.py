"""``sapia init``: config scaffolding and shell completion, together or apart."""

import os
import sys

import pytest

import prosapia.cli.init as completion
from prosapia.cli import cli
from prosapia.core.config import load_config


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A cwd and data dir of our own, with zsh as the detected shell."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setattr(completion, "_shellcode", lambda shell: f"# {shell} code\n")
    return tmp_path


def _sapia(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["sapia", *argv])
    cli.main()


def _completion_file(home):
    return home / "data" / "zsh" / "site-functions" / "_sapia"


def test_init_writes_config_and_completions(home, monkeypatch):
    _sapia(monkeypatch, "init")
    assert (home / "prosapia.toml").is_file()
    assert (home / "activation" / "boltz.sh").is_file()
    assert _completion_file(home).read_text() == "# zsh code\n"


def test_init_config_only(home, monkeypatch):
    _sapia(monkeypatch, "init", "--config")
    assert (home / "prosapia.toml").is_file()
    assert not _completion_file(home).exists()


def test_init_completions_only(home, monkeypatch):
    _sapia(monkeypatch, "init", "--completions")
    assert _completion_file(home).is_file()
    assert not (home / "prosapia.toml").exists()


def test_init_both_flags_is_the_default(home, monkeypatch):
    _sapia(monkeypatch, "init", "--config", "--completions")
    assert (home / "prosapia.toml").is_file() and _completion_file(home).is_file()


def test_init_print_emits_only_shellcode(home, monkeypatch, capsys):
    _sapia(monkeypatch, "init", "--print")
    assert capsys.readouterr().out == "# zsh code\n"
    assert not (home / "prosapia.toml").exists()
    with pytest.raises(SystemExit) as exc:
        _sapia(monkeypatch, "init", "--print", "--config")
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "error: --print emits only the completion shellcode" in err
    assert "hint: drop --config" in err


def test_scaffolded_config_is_valid_and_points_at_its_templates(home, monkeypatch):
    _sapia(monkeypatch, "init", "--config")
    cfg = load_config(home / "prosapia.toml")
    assert cfg.activation == {}  # every tool commented out until the user opts in

    # Uncommented, each entry names a template the scaffold wrote.
    text = (home / "prosapia.toml").read_text().replace("# alphafold3 =", "alphafold3 =")
    (home / "prosapia.toml").write_text(text.replace("# boltz =", "boltz ="))
    cfg = load_config(home / "prosapia.toml")
    assert cfg.activation == {
        "alphafold3": str(home / "activation" / "alphafold3.sh"),
        "boltz": str(home / "activation" / "boltz.sh"),
    }
    assert all(os.path.isfile(p) for p in cfg.activation.values())
