"""Settings, the working directory and finding PLAXIS's Python."""

from pathlib import Path

import pytest

from plaxis_2d_mcp import config, plaxis_python
from plaxis_2d_mcp.paths import PathRefused, Workspace


def test_settings_defaults_and_unset_placeholders(tmp_path):
    s = config.load({"PLAXIS_INPUT_PASSWORD": "${user_config.input_password}", "PLAXIS_OUTPUT_PORT": "",
                     "PLAXIS_WORKDIR": str(tmp_path)})
    assert s.input.port == 10000 and s.output.port == 10001
    assert s.input.password == "" and s.workdir == tmp_path.resolve()
    assert "password" not in repr(s.input)


def test_bad_port():
    with pytest.raises(ValueError, match="PLAXIS_INPUT_PORT"):
        config.load({"PLAXIS_INPUT_PORT": "abc"})
    with pytest.raises(ValueError):
        config.load({"PLAXIS_OUTPUT_PORT": "70000"})


def test_workspace_paths(tmp_path):
    ws = Workspace(tmp_path / "work")
    ws.ensure()
    assert ws.resolve("a/b.txt") == (tmp_path / "work" / "a" / "b.txt").resolve()
    assert ws.project_file("model").name == "model.p2dx"
    assert ws.project_file("model.P2DX").name == "model.P2DX"
    ws.writable("exports/x.csv")
    with pytest.raises(PathRefused):
        ws.writable(tmp_path / "other" / "x.csv")
    with pytest.raises(PathRefused):
        ws.writable("../escape.csv")
    ws.remember_project(tmp_path / "projects" / "m.p2dx")
    ws.writable(tmp_path / "projects" / "m_copy.p2dx")


def test_python_discovery_uses_configured_path(tmp_path, monkeypatch):
    assert plaxis_python.candidates(str(tmp_path)) == [tmp_path / "python.exe"]
    good = tmp_path / "plaxis" / "python.exe"
    monkeypatch.setattr(plaxis_python, "probe", lambda exe, timeout=30.0: "3.12.1" if exe == good else None)
    assert plaxis_python.find(str(good)) == (good, "3.12.1")


def test_wrong_configured_path_falls_back_to_the_usual_places(tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "plxscripting", None)  # this test Python must not count as PLAXIS's
    monkeypatch.setitem(sys.modules, "plxscripting.easy", None)
    monkeypatch.setitem(sys.modules, "plxscripting.easy", None)
    usual = tmp_path / "Seequent" / "python.exe"
    usual.parent.mkdir()
    usual.write_text("")
    monkeypatch.setattr(plaxis_python, "candidates", lambda configured=None: [Path(configured)] if configured
                        else [usual])
    monkeypatch.setattr(plaxis_python, "probe", lambda exe, timeout=30.0: "3.12.1" if exe == usual else None)
    assert plaxis_python.find(str(tmp_path / "default-path-not-here.exe")) == (usual, "3.12.1")


def test_no_plaxis_python_anywhere(tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "plxscripting", None)  # this test Python must not count as PLAXIS's
    monkeypatch.setattr(plaxis_python, "candidates", lambda configured=None: [Path(configured)] if configured
                        else [tmp_path / "a.exe"])
    with pytest.raises(plaxis_python.PythonNotFound, match="plxscripting") as err:
        plaxis_python.find(str(tmp_path / "missing.exe"))
    assert "missing.exe (no such file)" in str(err.value) and "a.exe" in str(err.value)


def test_python_probe_rejects_a_python_without_plxscripting(tmp_path):
    assert plaxis_python.probe(tmp_path / "no-python.exe") is None


def test_own_interpreter_with_plxscripting_is_used_when_plaxis_python_is_missing(tmp_path, monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "plxscripting.easy", types.ModuleType("plxscripting.easy"))
    monkeypatch.setattr(plaxis_python, "candidates", lambda configured=None: [tmp_path / "not-installed.exe"])
    path, version = plaxis_python.find(None)
    assert path == Path(sys.executable)


def test_plaxis_own_python_is_preferred_over_the_servers(tmp_path, monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "plxscripting.easy", types.ModuleType("plxscripting.easy"))
    plaxis = tmp_path / "Seequent" / "python.exe"
    plaxis.parent.mkdir()
    plaxis.write_text("")
    monkeypatch.setattr(plaxis_python, "candidates", lambda configured=None: [plaxis])
    monkeypatch.setattr(plaxis_python, "probe", lambda exe, timeout=30.0: "3.12.12" if exe == plaxis else None)
    assert plaxis_python.find(None) == (plaxis, "3.12.12")


def test_workdir_placeholders_are_filled_in():
    documents = config.known_folder("DOCUMENTS")
    s = config.load({"PLAXIS_WORKDIR": "${DOCUMENTS}/PLAXIS 2D MCP"})
    assert s.workdir == (documents / "PLAXIS 2D MCP").resolve() and "${" not in str(s.workdir)
    assert config.load({"PLAXIS_WORKDIR": "${HOME}/x"}).workdir == (Path.home() / "x").resolve()
    assert config.load({"PLAXIS_WORKDIR": "${SOMETHING}/x"}).workdir == config.default_workdir().resolve()
    assert config.load({}).workdir == config.default_workdir().resolve()


def test_output_view_from_window_title():
    from plaxis_2d_mcp.hub import output_view
    title = ("PLAXIS 2D Advanced Output --- SERVER ACTIVE on port 10001 (SECURED) - [test_copy - Calculation "
             "results, MCP test phase [Phase_5] (5/148), Deformed mesh |u|]")
    assert output_view(title) == {"project": "test_copy", "phase_shown": "Phase_5",
                                  "phase_identification": "MCP test phase"}
    cut = "PLAXIS 2D Advanced Output --- SERVER ACTIVE on port 10001 (SECURED) - [long_name - Calculation results, Ex"
    assert output_view(cut) == {"project": "long_name"}
    assert output_view(None) == {} and output_view("PLAXIS 2D Output") == {}


def test_output_notice_other_project_or_saved_since(tmp_path):
    import os
    import time
    from conftest import make_settings
    from plaxis_2d_mcp.hub import Hub
    project = tmp_path / "model.p2dx"
    project.write_text("x")
    title = "PLAXIS 2D Output --- SERVER ACTIVE on port 10001 - [{} - Calculation results, x [Phase_1]]"
    shown = {"name": "other_model"}
    hub = Hub(make_settings(tmp_path), diagnose=None, output_title=lambda port: title.format(shown["name"]))
    hub.input_file = str(project)
    assert "not those of the project in Input" in hub.output_notice()
    shown["name"] = "model"
    assert hub.output_notice() is None
    hub.mark_output_opened()
    later = time.time() + 10
    os.utime(project, (later, later))  # saved in Input after Output opened the results
    assert "saved in Input after Output opened" in hub.output_notice()
