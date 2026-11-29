import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_plaxis"
sys.path.insert(0, str(FAKE))  # in-process tests import the fake plxscripting directly

from plaxis_2d_mcp import config  # noqa: E402
from plaxis_2d_mcp.helper_client import HelperClient  # noqa: E402
from plaxis_2d_mcp.helper.main import build_session  # noqa: E402
from plaxis_2d_mcp.hub import Hub  # noqa: E402
from plaxis_2d_mcp.server import build_server  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_fake_models():
    from plxscripting import easy
    easy._MODELS.clear()
    easy._CLOSED.clear()
    yield


@pytest.fixture
def input_session():
    s = build_session("input")
    s.connect({"host": "127.0.0.1", "port": 10000, "password": "secret"})
    return s


@pytest.fixture
def output_session():
    s = build_session("output")
    s.connect({"host": "127.0.0.1", "port": 10001, "password": "secret"})
    return s


def make_settings(tmp_path, input_password="secret", output_password="secret", input_port=10000,
                  output_port=10001, timeout=10):
    return config.load({"PLAXIS_INPUT_PORT": str(input_port), "PLAXIS_INPUT_PASSWORD": input_password,
                        "PLAXIS_OUTPUT_PORT": str(output_port), "PLAXIS_OUTPUT_PASSWORD": output_password,
                        "PLAXIS_WORKDIR": str(tmp_path / "work"), "PLAXIS_REQUEST_TIMEOUT": str(timeout)})


def real_helper_factory(extra_env=None):
    """Helpers as real subprocesses (this Python plus the fake plxscripting)."""

    env = {"PLAXIS_2D_MCP_TEST_PATH": str(FAKE)}
    env.update(extra_env or {})

    def factory(program, _python):
        return HelperClient(program, sys.executable, startup_timeout=30, extra_env=env)
    return factory


@pytest.fixture
def make_hub(tmp_path):
    hubs = []

    def make(diagnose=None, extra_env=None, **settings):
        hub = Hub(make_settings(tmp_path, **settings), client_factory=real_helper_factory(extra_env),
                  diagnose=diagnose, output_title=None)  # never the real PLAXIS windows
        hub.workspace.ensure()
        hubs.append(hub)
        return hub
    yield make
    for hub in hubs:
        hub.shutdown()


def tool_result(result):
    """FastMCP call_tool's result as a dict."""

    if isinstance(result, tuple):
        result = result[1] if isinstance(result[1], dict) and result[1] else result[0]
    if isinstance(result, dict):
        return result.get("result", result) if set(result) == {"result"} else result
    return json.loads(result[0].text)


@pytest.fixture
def mcp_server(make_hub):
    def make(**kwargs):
        hub = make_hub(**kwargs)
        return build_server(hub), hub
    return make
