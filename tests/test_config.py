"""prosapia.toml loading: paths resolve against the file, env overrides."""

import os
import sys

import pytest

from prosapia.cli import cli
from prosapia.core.config import load_config
from prosapia.errors import SapiaError


def test_relative_paths_resolve_against_the_config_file(tmp_path, monkeypatch):
    cfg_file = tmp_path / "site" / "prosapia.toml"
    cfg_file.parent.mkdir()
    cfg_file.write_text(
        '[core]\ntools_dir = "tools:/abs/tools"\n'
        '[activation]\nboltz = "./activation/boltz.sh"\nafold = "/opt/af3.sh"\n'
    )
    monkeypatch.chdir(tmp_path)  # elsewhere: the cwd must not matter

    cfg = load_config(cfg_file)

    assert cfg.activation == {
        "boltz": str(tmp_path / "site" / "activation" / "boltz.sh"),
        "afold": "/opt/af3.sh",
    }
    assert cfg.core.tools_dir == os.pathsep.join(
        [str(tmp_path / "site" / "tools"), "/abs/tools"]
    )


def test_sapia_executor_overrides_the_file(tmp_path, monkeypatch):
    cfg_file = tmp_path / "prosapia.toml"
    cfg_file.write_text('[core]\nexecutor = "slurm"\n')
    monkeypatch.setenv("SAPIA_EXECUTOR", "modal")
    assert load_config(cfg_file).core.executor == "modal"


def test_unknown_keys_are_rejected(tmp_path):
    cfg_file = tmp_path / "prosapia.toml"
    cfg_file.write_text('[modal]\nrun_volume = "typo"\n')
    with pytest.raises(SapiaError, match="run_volume"):
        load_config(cfg_file)


def test_cli_runs_without_a_config_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["sapia", "init", "--print", "--shell", "bash"])
    cli.main()
    out, err = capsys.readouterr()
    assert "sapia" in out
    assert err == ""  # init is how the file gets made: no warning


def _new_run(tmp_path, monkeypatch, capsys) -> str:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["sapia", "new-run", "--label", "x"])
    cli.main()
    return capsys.readouterr().err


def test_cli_warns_when_the_config_is_missing(tmp_path, monkeypatch, capsys):
    err = _new_run(tmp_path, monkeypatch, capsys)
    assert f"no prosapia.toml in {tmp_path}" in err
    assert "sapia init --config" in err


def test_cli_is_quiet_with_a_config(tmp_path, monkeypatch, capsys):
    (tmp_path / "prosapia.toml").write_text("")
    assert _new_run(tmp_path, monkeypatch, capsys) == ""


def test_modal_volume_renames(tmp_path):
    cfg_file = tmp_path / "prosapia.toml"
    cfg_file.write_text('[modal.volumes]\nsapia-boltz-cache = "lab-boltz"\n')
    assert load_config(cfg_file).modal.volumes == {"sapia-boltz-cache": "lab-boltz"}


def test_slurm_takes_site_wide_settings_only(tmp_path):
    cfg_file = tmp_path / "prosapia.toml"
    cfg_file.write_text('[slurm]\naccount = "acc"\npartitions = "a,b"\n')
    slurm = load_config(cfg_file).slurm
    assert (slurm.account, slurm.partitions) == ("acc", "a,b")
    cfg_file.write_text('[slurm]\ncpus_per_task = 4\n')
    with pytest.raises(SapiaError, match="cpus_per_task"):
        load_config(cfg_file)
