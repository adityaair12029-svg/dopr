"""Provider warm-up is outside doctor's per-piece ping timeout (#3638)."""

import asyncio
import time

from freefall import cli, providers
from freefall.config import Config


class _SlowWarm:
    async def warm(self):
        await asyncio.sleep(0.2)

    async def stream(self, messages, max_tokens):
        yield "ok"


class _HungWarm:
    async def warm(self):
        await asyncio.sleep(30)

    async def stream(self, messages, max_tokens):
        yield "ok"


class _FailingWarm:
    async def warm(self):
        raise RuntimeError("startup failed")

    async def stream(self, messages, max_tokens):
        yield "ok"


def test_warm_time_does_not_count_against_first_token(monkeypatch):
    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: _SlowWarm())
    monkeypatch.setattr(cli, "PING_TIMEOUT_S", 0.05, raising=False)
    t0 = time.perf_counter()
    ok, message = asyncio.run(cli._ping("chatgpt:test", Config()))
    assert ok
    assert time.perf_counter() - t0 > 0.2
    assert "warm " in message and "reply 'ok'" in message


def test_hung_warm_is_bounded_and_ping_still_runs(monkeypatch):
    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: _HungWarm())
    monkeypatch.setattr(cli, "PING_TIMEOUT_S", 0.05, raising=False)
    monkeypatch.setattr(cli, "PING_WARM_TIMEOUT_S", 0.05, raising=False)
    t0 = time.perf_counter()
    ok, message = asyncio.run(cli._ping("chatgpt:test", Config()))
    assert ok
    assert time.perf_counter() - t0 < 2
    assert "reply 'ok'" in message


def test_failed_warm_leaves_the_stream_to_report(monkeypatch):
    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: _FailingWarm())
    ok, message = asyncio.run(cli._ping("chatgpt:test", Config()))
    assert ok
    assert "reply 'ok'" in message
