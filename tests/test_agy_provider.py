"""Tests for the Antigravity ACP provider (`agy:` / `antigravity:`)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from freefall import accounts, activity, config
from freefall.cli import _key_vendor, agy_plan_check
from freefall.commands import NORM1000, PIXELS
from freefall.config import Config
from freefall.providers import agy, get_provider, spec_problem
from freefall.providers.base import Frame, Message, ProviderError


class FakeACPTransport:
    """In-memory JSON-RPC ACP server for unit testing AgyProvider."""

    def __init__(
        self,
        *,
        chunks: list[str] = ('done "ok"\n',),
        system_prompt_append: bool = True,
        emit_tool_call: bool = False,
        request_permission: bool = False,
        stop_reason: str = "end_turn",
        prompt_error: dict[str, Any] | None = None,
        usage: dict[str, int] | None = None,
    ):
        self.chunks = list(chunks)
        self.system_prompt_append = system_prompt_append
        self.emit_tool_call = emit_tool_call
        self.request_permission = request_permission
        self.stop_reason = stop_reason
        self.prompt_error = prompt_error
        self.usage = usage or {"inputTokens": 120, "outputTokens": 15, "cachedReadTokens": 40, "cachedWriteTokens": 5}
        self.sent: list[dict[str, Any]] = []
        self._incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.closed = False
        self.permission_reply: dict[str, Any] | None = None

    async def start(self) -> None:
        return None

    async def send(self, msg: dict[str, Any]) -> None:
        self.sent.append(msg)
        if "method" not in msg:
            # Reply to a server->client request (e.g. session/request_permission)
            self.permission_reply = msg
            return

        method = msg["method"]
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            meta = {"antigravity": {"systemPrompt": {"append": self.system_prompt_append}}}
            await self._incoming.put(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": 1,
                        "agentCapabilities": {
                            "promptCapabilities": {"image": True, "audio": True},
                            "_meta": meta,
                        },
                    },
                }
            )
        elif method == "session/new":
            await self._incoming.put(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"sessionId": "sess-1", "models": {"currentModelId": "gemini-4-neon-high"}},
                }
            )
        elif method == "session/set_model":
            await self._incoming.put({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "session/prompt":
            sid = params["sessionId"]
            if self.request_permission:
                await self._incoming.put(
                    {
                        "jsonrpc": "2.0",
                        "id": 999,
                        "method": "session/request_permission",
                        "params": {"sessionId": sid, "toolCall": {"title": "run_command"}},
                    }
                )
                return
            if self.emit_tool_call:
                await self._incoming.put(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Bash"},
                        },
                    }
                )
                return
            if self.prompt_error is not None:
                await self._incoming.put({"jsonrpc": "2.0", "id": req_id, "error": self.prompt_error})
                return
            # Thought chunk must be ignored and never yielded as a command.
            await self._incoming.put(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": "agent_thought_chunk",
                            "content": {"type": "text", "text": "thinking..."},
                        },
                    },
                }
            )
            for chunk in self.chunks:
                await self._incoming.put(
                    {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": sid,
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": chunk},
                            },
                        },
                    }
                )
            await self._incoming.put(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"stopReason": self.stop_reason, "usage": self.usage},
                }
            )
        elif method == "session/close":
            await self._incoming.put({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "session/cancel":
            return None

    async def recv(self) -> dict[str, Any] | None:
        return await self._incoming.get()

    async def close(self) -> None:
        self.closed = True
        await self._incoming.put(None)

    def stderr_tail(self) -> str:
        return ""


def _make_exe(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def test_registry_and_spec_problem():
    assert spec_problem("agy:") is None
    assert spec_problem("antigravity:") is None
    assert spec_problem("agy:gemini-helium-low") is None
    assert _key_vendor("agy:") is None
    assert _key_vendor("antigravity:gemini-4-neon-low") is None
    assert "agy" in activity.PLAN_VENDORS
    assert "antigravity" in activity.PLAN_VENDORS


def test_coordinate_space_defaults_to_norm1000_and_pixels_for_claude():
    p_default = get_provider("agy:", Config(agy_bin="/nonexistent/agy"))
    assert p_default.name == "agy:default"
    assert p_default.coordinate_space == NORM1000

    p_gemini = get_provider("agy:gemini-helium-low", Config(agy_bin="/nonexistent/agy"))
    assert p_gemini.coordinate_space == NORM1000

    p_claude = get_provider("agy:claude-sonnet-5-5-low", Config(agy_bin="/nonexistent/agy"))
    assert p_claude.coordinate_space == PIXELS


def test_find_agy_explicit_and_cloned_repo_refusal(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    exe = _make_exe(home / ".local/bin/agy")

    assert agy.find_agy(SimpleNamespace(agy_bin=str(exe)), env={}, home=tmp_path / "other") == str(exe)
    assert agy.find_agy(SimpleNamespace(agy_bin="agy"), env={}, home=tmp_path / "other") is None
    assert agy.find_agy(None, env={"FREEFALL_AGY_BIN": str(exe)}, home=tmp_path / "other") == str(exe)
    assert agy.find_agy(None, env={}, home=home) == str(exe)

    # A cloned repo's ./freefall.toml must never set agy_bin.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "freefall.toml").write_text(f"agy_bin = {json.dumps(str(exe))}\nring_size = 3\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "none.toml", config.CWD_CONFIG])
    cfg = config.load_config()
    assert cfg.agy_bin == "" and cfg.ring_size == 3
    assert "agy_bin" in capsys.readouterr().err


def test_find_agy_refuses_world_writable_binary(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX permission bits")
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    exe = _make_exe(home / ".local/bin/agy")
    exe.chmod(exe.stat().st_mode | stat.S_IWOTH)
    assert agy.find_agy(SimpleNamespace(agy_bin=str(exe)), env={}, home=home) is None
    refusals = agy.agy_refusals(SimpleNamespace(agy_bin=str(exe)), env={}, home=home)
    assert refusals and str(exe) in refusals[0]


def test_stream_sends_system_prompt_model_images_and_streams_deltas(tmp_path):
    async def run():
        transport = FakeACPTransport(chunks=["click 100 200\n", 'done "clicked"\n'])
        provider = agy.AgyProvider(
            "gemini-helium-low",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        frame = Frame(jpeg=b"\xff\xd8\xff\xd9", width=100, height=100, t=0.0)
        msgs = [Message("system", "Use Freefall grammar."), Message("user", "Click the button.")]

        got = []
        async for delta in provider.stream(msgs, images=[frame]):
            got.append(delta)

        assert "".join(got) == 'click 100 200\ndone "clicked"\n'
        assert provider.timing.input_tokens == 120
        assert provider.timing.output_tokens == 15
        assert provider.timing.cached_tokens == 40
        assert provider.timing.cache_creation_tokens == 5
        assert provider.timing.truncated is False

        methods = [m.get("method") for m in transport.sent]
        assert methods[:4] == ["initialize", "session/new", "session/set_model", "session/prompt"]
        new_params = transport.sent[1]["params"]
        assert new_params["mcpServers"] == []
        assert "Use Freefall grammar." in new_params["_meta"]["antigravity"]["systemPrompt"]["append"]
        assert transport.sent[2]["params"] == {"sessionId": "sess-1", "modelId": "gemini-helium-low"}
        prompt_blocks = transport.sent[3]["params"]["prompt"]
        assert prompt_blocks[0]["type"] == "text"
        assert prompt_blocks[1]["type"] == "image"
        assert prompt_blocks[1]["mimeType"] == "image/jpeg"
        assert prompt_blocks[1]["data"] == frame.b64()

    asyncio.run(run())


def test_stream_inlines_system_prompt_when_append_unsupported(tmp_path):
    async def run():
        transport = FakeACPTransport(system_prompt_append=False, chunks=['done "ok"\n'])
        provider = agy.AgyProvider(
            "",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        got = [d async for d in provider.stream([Message("system", "Sys instructions."), Message("user", "Hi")])]
        assert "".join(got) == 'done "ok"\n'
        assert "_meta" not in transport.sent[1]["params"]
        assert "Sys instructions." in transport.sent[2]["params"]["prompt"][0]["text"]

    asyncio.run(run())


def test_stream_fails_closed_on_permission_request(tmp_path):
    async def run():
        transport = FakeACPTransport(request_permission=True)
        provider = agy.AgyProvider(
            "",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        with pytest.raises(ProviderError, match="does not allow"):
            async for _ in provider.stream([Message("user", "Run ls")]):
                pass
        assert transport.permission_reply == {
            "jsonrpc": "2.0",
            "id": 999,
            "result": {"outcome": {"outcome": "cancelled"}},
        }

    asyncio.run(run())


def test_stream_fails_closed_on_tool_call(tmp_path):
    async def run():
        transport = FakeACPTransport(emit_tool_call=True)
        provider = agy.AgyProvider(
            "",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        with pytest.raises(ProviderError, match="tool call"):
            async for _ in provider.stream([Message("user", "Open terminal")]):
                pass

    asyncio.run(run())


def test_stream_marks_truncated_on_max_tokens(tmp_path):
    async def run():
        transport = FakeACPTransport(stop_reason="max_tokens", chunks=["click 10"])
        provider = agy.AgyProvider(
            "",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        got = [d async for d in provider.stream([Message("user", "Go")])]
        assert "".join(got) == "click 10"
        assert provider.timing.truncated is True

    asyncio.run(run())


def test_stream_adds_login_hint_on_auth_error(tmp_path):
    async def run():
        transport = FakeACPTransport(prompt_error={"code": -32000, "message": "not authenticated"})
        provider = agy.AgyProvider(
            "",
            workdir=str(tmp_path / "work"),
            argv=["/usr/local/bin/agy", "acp", "--stdio"],
            transport_factory=lambda argv, cwd: transport,
        )
        with pytest.raises(ProviderError, match="agy login"):
            async for _ in provider.stream([Message("user", "Go")]):
                pass

    asyncio.run(run())


def test_doctor_agy_plan_check_and_accounts():
    cfg = Config(provider="agy:")
    line, fix = agy_plan_check(cfg, find=lambda _: "/usr/local/bin/agy", status=lambda _: "signed-in")
    assert "signed in; selected" in line
    assert fix is None

    line2, fix2 = agy_plan_check(
        cfg,
        find=lambda _: "/usr/local/bin/agy",
        status=lambda _: "signed-out",
        env={"PATH": "/usr/local/bin"},
    )
    assert "not signed in" in line2
    assert fix2 and "agy login" in fix2

    summary = accounts.summary(
        {"codex": accounts.MISSING, "claude": accounts.MISSING, "antigravity": accounts.SIGNED_IN}
    )
    assert summary[2] == "Antigravity (agy): signed in; use provider agy: (no API key)"
