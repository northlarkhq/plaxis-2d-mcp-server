"""The .mcpb manifest template: valid against the MCPB spec's rules and wired to the server's settings."""

import json
import re
from pathlib import Path

from plaxis_2d_mcp import config

ROOT = Path(__file__).resolve().parents[1]


def template():
    text = (ROOT / "packaging" / "manifest.template.json").read_text(encoding="utf-8")
    return json.loads(text.replace("{{version}}", "0.1.0"))


def test_manifest_fields_and_user_config():
    data = template()
    for key in ("manifest_version", "name", "version", "description", "author", "server"):
        assert key in data
    assert data["name"] == "plaxis-2d" and data["display_name"] == "PLAXIS 2D"
    assert "unofficial" in data["description"].lower() and "not made, endorsed" in data["long_description"]
    fields = data["user_config"]
    assert set(fields) == {"input_port", "input_password", "output_port", "output_password", "workdir"}
    assert fields["input_password"]["sensitive"] and fields["output_password"]["sensitive"]
    assert fields["workdir"]["type"] == "directory" and fields["workdir"]["required"] is False
    assert fields["workdir"]["default"] == "${DOCUMENTS}/PLAXIS 2D MCP"  # shown as typed; the server fills it in
    assert config.load({"PLAXIS_WORKDIR": fields["workdir"]["default"]}).workdir == config.default_workdir().resolve()
    used = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(data["server"])))
    assert used == set(fields)


def test_manifest_env_is_what_the_server_reads(tmp_path):
    env = template()["server"]["mcp_config"]["env"]
    values = {"input_port": "10000.0", "output_port": "10001", "input_password": "a", "output_password": "b",
              "workdir": str(tmp_path)}
    filled = {k: re.sub(r"\$\{user_config\.(\w+)\}", lambda m: values[m.group(1)], v) for k, v in env.items()}
    settings = config.load(filled)
    assert settings.input.port == 10000 and settings.output.port == 10001
    assert settings.input.password == "a" and settings.output.password == "b"
    assert settings.workdir == tmp_path.resolve()
    assert settings.plaxis_python is None  # found by itself: PLAXIS's own Python, else the extension's


def test_bundle_entry_point_exists():
    data = template()
    assert data["server"]["entry_point"] == "server/main.py"
    assert (ROOT / "packaging" / "server_main.py").is_file()
    config = data["server"]["mcp_config"]
    assert data["server"]["type"] == "uv" and data["manifest_version"] == "0.4"
    assert config["command"] == "uv" and config["args"] == ["run", "--directory", "${__dirname}", "server/main.py"]
    assert config["env"]["PLAXIS_2D_MCP_COPY_HELPER"] == "1"  # PLAXIS's Python may not see the extension folder
    assert "PLAXIS_PYTHON" not in config["env"]


def test_no_python_runtime_requirement():
    # The bundle runs in PLAXIS's own Python (the PLAXIS Python field), not in a Python Claude Desktop finds:
    # a runtimes range made Claude Desktop refuse the install when the system Python was another version.
    compatibility = template()["compatibility"]
    assert "runtimes" not in compatibility and compatibility["platforms"] == ["win32"]


def test_empty_or_unfilled_workdir_means_documents():
    for raw in ("", "${user_config.workdir}"):
        assert config.load({"PLAXIS_WORKDIR": raw}).workdir == config.default_workdir().resolve()


def test_each_connection_field_says_where_to_find_its_value():
    # Claude Desktop shows each field on its own: every one names its program and the menu path
    fields = template()["user_config"]
    for key, program in (("input_port", "Input"), ("input_password", "Input"), ("output_port", "Output"),
                         ("output_password", "Output")):
        text = fields[key]["description"]
        assert "PLAXIS " + program in text and "Expert > Configure remote scripting server" in text, key
