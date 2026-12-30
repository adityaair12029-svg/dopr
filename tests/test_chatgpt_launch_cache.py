"""Codex launch checks are cached until the CLI or its config files change."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.providers import chatgpt


def _runner(calls):
    def run(argv):
        calls.append(argv)
        if argv[1:3] == ["features", "list"]:
            lines = "\n".join(f"{name} stable true" for name in chatgpt.DISABLE_FEATURES)
            return SimpleNamespace(returncode=0, stdout=lines + "\n", stderr="")
        if argv[-3:] == ["mcp", "list", "--json"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps([{"name": "demo"}]), stderr="")
        raise AssertionError(argv)

    return run


def test_launch_check_reuses_argv_until_config_changes(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text('model = "default"\n', encoding="utf-8")
    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    calls = []
    monkeypatch.setattr(chatgpt, "_run", _runner(calls))
    chatgpt._LAUNCH_CACHE.clear()

    first = chatgpt.launch_argv(str(codex))
    second = chatgpt.launch_argv(str(codex))
    assert first == second
    assert len(calls) == 2  # one features list and one mcp list

    config.write_text('model = "changed"\n', encoding="utf-8")
    chatgpt.launch_argv(str(codex))
    assert len(calls) == 4  # the changed config reruns both checks


def test_unreadable_config_skips_the_cache(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").mkdir()  # a directory makes reading the fingerprint fail
    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    calls = []
    monkeypatch.setattr(chatgpt, "_run", _runner(calls))
    chatgpt._LAUNCH_CACHE.clear()

    chatgpt.launch_argv(str(codex))
    chatgpt.launch_argv(str(codex))
    assert len(calls) == 4


def test_failed_launch_check_is_not_cached(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    chatgpt._LAUNCH_CACHE.clear()
    calls = []

    def failing(argv):
        calls.append(argv)
        return SimpleNamespace(returncode=1, stdout="", stderr="nope")

    monkeypatch.setattr(chatgpt, "_run", failing)
    try:
        chatgpt.launch_argv(str(codex))
    except chatgpt.ProviderError:
        pass
    monkeypatch.setattr(chatgpt, "_run", _runner(calls))
    assert chatgpt.launch_argv(str(codex))
    assert len(calls) == 3  # failed check, then features and mcp on retry


def test_cancelled_reuse_check_keeps_the_shared_server(monkeypatch):
    class Client:
        closed = False
        loop = None
        closed_calls = 0

        async def close(self):
            self.closed_calls += 1

    key = ("codex-cancel", "app-server")
    client = Client()
    chatgpt._CLIENTS[key] = client
    chatgpt._LOCKS.pop(key, None)

    async def cancel(_client, _disabled):
        raise asyncio.CancelledError

    monkeypatch.setattr(chatgpt, "verify_no_mcp", cancel)

    async def go():
        client.loop = asyncio.get_running_loop()
        with pytest.raises(asyncio.CancelledError):
            await chatgpt.shared_client(list(key), None)

    try:
        asyncio.run(go())
        assert chatgpt._CLIENTS[key] is client
        assert not client.closed and client.closed_calls == 0
    finally:
        chatgpt._CLIENTS.pop(key, None)
        chatgpt._LOCKS.pop(key, None)
