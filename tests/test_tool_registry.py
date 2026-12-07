import pytest

from prosapia.core.tool_registry import BUILTIN_TOOLS_DIR, load_tool, tool_specs


def test_tool_specs_later_dir_shadows(tmp_path):
    (tmp_path / "usalign").mkdir()
    (tmp_path / "usalign" / "spec.py").write_text("")
    specs = tool_specs(BUILTIN_TOOLS_DIR, tmp_path)
    assert specs["usalign"] == tmp_path / "usalign" / "spec.py"
    assert specs["proteinmpnn"].parent.parent == BUILTIN_TOOLS_DIR


def test_load_tool_name_must_match_folder(tmp_path):
    spec = tmp_path / "my_mpnn" / "spec.py"
    spec.parent.mkdir()
    spec.write_text('from prosapia.core import get_builtin\nTOOL = get_builtin("proteinmpnn")\n')
    with pytest.raises(ValueError, match="must match its folder name 'my_mpnn'"):
        load_tool(spec)
