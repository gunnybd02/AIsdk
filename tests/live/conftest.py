"""Live tests: they call a real model through OpenRouter, cost a little money, and run only when ``AISDK_LIVE=1``.

    AISDK_LIVE=1 python -m pytest tests/live -q -s

The key is never in the code: it comes from ``OPENROUTER_API_KEY`` or ``OPENROUTERKEY1``. With a proxy that adds the real key
to requests for openrouter.ai (a network secret of the environment), any placeholder works and this file sets one.

Every test also adds a line to a report that is printed at the end, with the numbers a person wants to see (host, tokens, cache,
cost), because most of what these runs are worth is what they show, not only whether they pass.
"""
import os

import pytest

from aisdk.adapters import openai_compat
from aisdk.adapters.anthropic import UrllibTransport

MODEL = "openrouter/" + os.environ.get("AISDK_LIVE_MODEL", "deepseek/deepseek-v4.1-flash-1017")
HOSTS = {"sail": os.environ.get("AISDK_LIVE_HOST_A", "sail-research/fp4/us"),
         "deepinfra": os.environ.get("AISDK_LIVE_HOST_B", "deepinfra/fp8")}
_REPORT: list[str] = []


def pytest_collection_modifyitems(config, items):
    if os.environ.get("AISDK_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live test: set AISDK_LIVE=1 to call a real model (it costs a little money)")
    for item in items:
        if item.get_closest_marker("live") is not None:  # not item.keywords: it also holds the folder's name, "live"
            item.add_marker(skip)


def pytest_terminal_summary(terminalreporter):
    if _REPORT:
        terminalreporter.section("live report")
        for line in _REPORT:
            terminalreporter.write_line(line)


class Recorder(UrllibTransport):
    """The real network, and a copy of every request body, so a test can check what was really sent."""

    def __init__(self):
        super().__init__()
        self.bodies: list[dict] = []

    async def post(self, url, headers, body, timeout):
        import json
        self.bodies.append(json.loads(body))
        return await super().post(url, headers, body, timeout)

    async def open_stream(self, url, headers, body, timeout):
        import json
        self.bodies.append(json.loads(body))
        return await super().open_stream(url, headers, body, timeout)


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    if not (os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTERKEY1")):
        monkeypatch.setenv("OPENROUTER_API_KEY", "proxy-injected")


@pytest.fixture
def net(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(openai_compat, "UrllibTransport", lambda: recorder)
    return recorder


@pytest.fixture
def report(request):
    def add(**facts):
        _REPORT.append(f"{request.node.name}: " + ", ".join(f"{k}={v}" for k, v in facts.items()))

    return add
