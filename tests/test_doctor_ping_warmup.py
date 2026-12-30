"""doctor --ping starts a provider with warm() before it times the ping (public #3638).

The ChatGPT plan's provider starts the Codex app-server (account check,
lockdown checks) before the model is asked. That start-up used to count
against PING_TIMEOUT_S for the first token, so models that work failed with
"no answer". Now warm() runs first, under WARM_TIMEOUT_S of its own, is
reported on its own line, and a start-up that fails or takes too long says
so. The app-server the ping started is stopped afterwards. A provider
without warm() pings exactly as before."""

import asyncio

import pytest
from test_chatgpt_provider import MemoryTransport, fake_codex, note

from freefall import cli, providers
from freefall.config import Config
from freefall.providers import chatgpt
from freefall.providers.base import ProviderError

TOKEN = "zq81" + "x7" * 10  # synthetic, built at runtime (as tests/test_redact.py)


@pytest.fixture
def short_limits(monkeypatch):
    """Short limits keep the tests fast: start-up 0.3 s, longer than the
    first-token limit of 0.1 s and well inside a start-up limit of 2 s."""
    monkeypatch.setattr(cli, "PING_TIMEOUT_S", 0.1)
    monkeypatch.setattr(cli, "WARM_TIMEOUT_S", 2.0, raising=False)
    return 0.3


class _StartsFirst:
    """Like the ChatGPT provider: the first request waits for a start-up that
    warm() can do beforehand."""

    def __init__(self, start_s, warm_error=None):
        self.start_s = start_s
        self.warm_error = warm_error
        self.started = False
        self.streams = 0

    async def _start(self):
        await asyncio.sleep(self.start_s)
        self.started = True

    async def warm(self):
        if self.warm_error:
            raise self.warm_error
        await self._start()

    async def stream(self, messages, max_tokens):
        self.streams += 1
        if not self.started:
            await self._start()
        yield 'done "ok"'


class _NoWarm:
    """Any other provider: no warm(), answers at once."""

    async def stream(self, messages, max_tokens):
        yield "ok"


def ping(monkeypatch, provider):
    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: provider)
    return asyncio.run(cli._ping("chatgpt:gpt-6-luna", Config()))


def test_a_slow_start_up_no_longer_fails_a_model_that_answers(monkeypatch, short_limits):
    ok, message = ping(monkeypatch, _StartsFirst(short_limits))
    assert ok, message
    started, result = message.split("\n")
    assert started.startswith("start-up ") and started.endswith(" ms, not counted below")
    assert int(started.split()[1]) >= 300  # the start-up's own time
    assert result.startswith("ok  first token ") and "reply 'done \"ok\"'" in result


def test_a_start_up_over_its_own_limit_says_so(monkeypatch, short_limits):
    monkeypatch.setattr(cli, "WARM_TIMEOUT_S", 0.1, raising=False)
    provider = _StartsFirst(short_limits)
    ok, message = ping(monkeypatch, provider)
    assert not ok
    assert message == "FAIL start-up took over 0.1 s, before the ping"
    assert provider.streams == 0  # no request after a start-up that never finished


def test_a_start_up_error_is_reported_as_one_and_scrubbed(monkeypatch, short_limits):
    error = ProviderError(f"the Codex CLI is not signed in (https://auth.example/?token={TOKEN})")
    provider = _StartsFirst(short_limits, warm_error=error)
    ok, message = ping(monkeypatch, provider)
    assert not ok and "\n" not in message
    assert message.startswith("FAIL start-up: ProviderError: the Codex CLI is not signed in")
    assert TOKEN not in message and TOKEN[:12] not in message, message
    assert provider.streams == 0


def test_a_provider_without_warm_pings_as_before(monkeypatch, short_limits):
    stopped = []

    async def stop():
        stopped.append(True)

    monkeypatch.setattr(cli, "_stop_app_servers", stop, raising=False)
    ok, message = ping(monkeypatch, _NoWarm())
    assert ok and "\n" not in message and "start-up" not in message
    assert message.startswith("ok  first token ") and message.endswith("reply 'ok'")
    assert stopped == []  # nothing was started, nothing to stop


def test_the_app_server_the_ping_started_is_stopped(monkeypatch):
    """The real ChatGPT provider against an in-memory Codex: after the ping,
    its app-server is closed and the process holds none."""
    closed = []

    class Tracked(MemoryTransport):
        async def close(self):
            closed.append(True)
            await super().close()

    async def turn(t):
        # A tool call is a request from Codex: it carries an id.
        call = note("item/tool/call", callId="c", tool="freefall_commands", arguments={"lines": ['done "ok"']})
        await t.from_codex.put({"id": 7, **call})
        await t.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))

    async def go():
        t = Tracked()
        peer = asyncio.create_task(fake_codex(t, turn))
        provider = chatgpt.ChatGPTProvider("", argv=["codex", "app-server"], transport_factory=lambda argv, cwd: t)
        monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: provider)
        try:
            result = await cli._ping("chatgpt:gpt-6-luna", Config())
            return result, dict(chatgpt._CLIENTS)
        finally:
            peer.cancel()
            await chatgpt.close_all()

    (ok, message), left = asyncio.run(go())
    assert ok, message
    started, result = message.split("\n")
    assert started.startswith("start-up ") and result.startswith("ok  first token ")
    assert closed and left == {}, (message, left)
