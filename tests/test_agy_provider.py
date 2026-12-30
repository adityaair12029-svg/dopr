"""`agy:` provider: the user's own Antigravity CLI in ACP stdio mode.

Never runs the real Antigravity CLI or hits the network. Integration tests
start `tests/agy_stub.py` as a child process speaking ACP JSON-RPC over stdio.
"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import accounts, activity
from freefall.cli import _key_vendor
from freefall.commands import NORM1000, PIXELS
from freefall.config import Config
from freefall.providers import agy, chatgpt, get_provider, spec_problem
from freefall.providers.base import Message, ProviderError
from freefall.server.session import WARM_VENDORS
from freefall.types import Frame

STUB = Path(__file__).with_name("agy_stub.py")
MSGS = [Message("system", "SYSTEM PROMPT"), Message("user", "Task: click the Apple menu")]
FRAME = Frame(b"\xff\xd8jpeg", 64, 40, 0.0)
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX ownership and chmod checks")


@pytest.fixture(autouse=True)
def _ignore_real_agy_install(monkeypatch):
    """Keep real system install folders out of the search so tests never touch a real `agy`."""
    real = chatgpt._candidate_dirs
    monkeypatch.setattr(chatgpt, "_candidate_dirs", lambda home: [d for d in real(home) if d.startswith(str(home))])
    monkeypatch.delenv("FREEFALL_AGY_BIN", raising=False)
    yield
    agy._cleanup_all()
    agy._SHARED.clear()


@pytest.fixture
def fake_agy(tmp_path):
    """A trusted `agy` executable backed by `tests/agy_stub.py` + its JSONL log."""
    (tmp_path / "bin").mkdir()
    settings = tmp_path / "stub-settings.json"
    log = tmp_path / "agy.jsonl"
    wrapper = (
        "import json, os, runpy\n"
        f"os.environ.update(json.load(open({str(settings)!r}, encoding='utf-8')))\n"
        f"runpy.run_path({str(STUB)!r}, run_name='__main__')\n"
    )
    if sys.platform == "win32":
        script = tmp_path / "bin" / "agy-stub.py"
        script.write_text(wrapper, encoding="utf-8")
        exe = tmp_path / "bin" / "agy.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp_path / "bin" / "agy"
        exe.write_text(f"#!{sys.executable}\n{wrapper}", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    def mode(value: str) -> None:
        settings.write_text(json.dumps({"AGY_STUB_LOG": str(log), "AGY_STUB_MODE": value}), encoding="utf-8")

    mode("lines")

    def entries() -> list[dict]:
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return SimpleNamespace(exe=str(exe), log=log, entries=entries, home=tmp_path, mode=mode)


def provider_for(fake_agy, spec: str = "agy:") -> agy.AgyProvider:
    cfg = Config(provider=spec, agy_bin=fake_agy.exe, data_dir=str(fake_agy.home / "data"))
    return get_provider(spec, cfg)


def collect(provider, messages=MSGS, images=(FRAME,)) -> str:
    async def go() -> str:
        try:
            return "".join([chunk async for chunk in provider.stream(messages, images=images, max_tokens=200)])
        finally:
            await agy.close_shared()

    return asyncio.run(go())


def test_vendor_registration_and_metadata():
    assert spec_problem("agy:") is None
    assert spec_problem("agy:default") is None
    assert spec_problem("agy:gemini-4-hydrogen-low") is None
    assert spec_problem("antigravity:") is None
    assert spec_problem("antigravity:medium") is None
    assert _key_vendor("agy:default") is None
    assert _key_vendor("antigravity:gemini-4-hydrogen-low") is None
    assert {"agy", "antigravity"} <= activity.PLAN_VENDORS
    assert {"agy", "antigravity"} <= WARM_VENDORS

    p_default = get_provider("agy:", Config())
    assert p_default.name == "agy:default"
    assert p_default.coordinate_space == NORM1000

    p_effort = get_provider("agy:medium", Config())
    assert p_effort.coordinate_space == NORM1000

    p_claude = get_provider("antigravity:claude-sonnet-5-5-low", Config())
    assert p_claude.coordinate_space == PIXELS


def test_resolve_model_handles_default_effort_and_explicit():
    avail = [
        {"modelId": "gemini-4-hydrogen-low", "name": "Gemini Hydrogen (Low)"},
        {"modelId": "gemini-4-hydrogen-medium", "name": "Gemini Hydrogen (Medium)"},
        {"modelId": "gemini-4-neon-high", "name": "Gemini Neon (High)"},
        {"modelId": "claude-sonnet-5-5-low", "name": "Claude Sonnet 5.5 (Low)"},
    ]
    # Default picks a fast Gemini -low model when current is -high
    assert agy._resolve_model("default", avail, "gemini-4-neon-high") == "gemini-4-hydrogen-low"
    # Already on a fast Gemini -low model: no set_model needed
    assert agy._resolve_model("default", avail, "gemini-4-hydrogen-low") is None
    # Effort shortcut matches current family or preferred Gemini model
    assert agy._resolve_model("medium", avail, "gemini-4-hydrogen-low") == "gemini-4-hydrogen-medium"
    assert agy._resolve_model("high", avail, "gemini-4-neon-high") is None
    # Exact id, display name, prefix match, and unknown fallback
    assert agy._resolve_model("claude-sonnet-5-5-low", avail, "gemini-4-neon-high") == "claude-sonnet-5-5-low"
    assert agy._resolve_model("Gemini Hydrogen (Low)", avail, "gemini-4-neon-high") == "gemini-4-hydrogen-low"
    assert agy._resolve_model("claude-sonnet-5-5", avail, "gemini-4-neon-high") == "claude-sonnet-5-5-low"
    assert agy._resolve_model("custom-future-model", avail, "gemini-4-neon-high") == "custom-future-model"
    assert agy._resolve_model("custom-future-model", [], None) == "custom-future-model"


def test_stream_sends_sandboxed_acp_and_records_timing(fake_agy, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak-1234567890")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaShouldNotLeak123456789012345678901")
    monkeypatch.setenv("FREEFALL_OWNER_TOKEN", "owner-secret-token")

    p = provider_for(fake_agy, "agy:")
    out = collect(p)
    assert out == 'click 500 250\ndone "clicked"\n'
    assert p.timing.headers_at is not None
    assert p.timing.first_token_at is not None
    assert p.timing.done_at is not None
    assert p.timing.input_tokens == 42
    assert p.timing.output_tokens == 11

    entries = fake_agy.entries()
    start = next(e for e in entries if e["event"] == "start")
    assert start["argv"] == [
        "acp",
        "--sandbox",
        "--include-default-customizations=false",
        "--disable-telemetry",
    ]
    # Trimmed child env: zero API keys and zero owner token reach agy.
    assert start["env_keys"] == []

    methods = [e["msg"]["method"] for e in entries if e["event"] == "recv"]
    assert methods == ["initialize", "session/new", "session/set_model", "session/prompt", "session/close"]

    new_req = next(e["msg"] for e in entries if e["event"] == "recv" and e["msg"]["method"] == "session/new")
    assert new_req["params"]["mcpServers"] == []
    set_model = next(e["msg"] for e in entries if e["event"] == "recv" and e["msg"]["method"] == "session/set_model")
    assert set_model["params"]["modelId"] == "gemini-4-hydrogen-low"
    prompt_req = next(e["msg"] for e in entries if e["event"] == "recv" and e["msg"]["method"] == "session/prompt")
    blocks = prompt_req["params"]["prompt"]
    assert any(b.get("type") == "image" and b.get("mimeType") == "image/jpeg" for b in blocks)
    assert any("SYSTEM PROMPT" in b.get("text", "") for b in blocks if b.get("type") == "text")


def test_warm_reuses_single_acp_process_across_turns(fake_agy):
    p = provider_for(fake_agy, "agy:claude-sonnet-5-5-low")

    async def two_turns() -> tuple[str, str]:
        try:
            await p.warm()
            a = "".join([c async for c in p.stream(MSGS, images=(FRAME,))])
            b = "".join([c async for c in p.stream(MSGS, images=())])
            return a, b
        finally:
            await agy.close_shared()

    a, b = asyncio.run(two_turns())
    assert a == 'click 500 250\ndone "clicked"\n'
    assert b == 'click 500 250\ndone "clicked"\n'
    starts = [e for e in fake_agy.entries() if e["event"] == "start"]
    assert len(starts) == 1  # one warm process shared across both turns


@pytest.mark.parametrize(
    "stub_mode, expected",
    [
        ("permission_request", "tool permission"),
        ("client_method", "disallowed client method"),
        ("tool_call_update", "attempted to call a tool"),
    ],
)
def test_fails_closed_on_permission_callback_or_tool_call(fake_agy, stub_mode, expected):
    fake_agy.mode(stub_mode)
    p = provider_for(fake_agy, "agy:")
    with pytest.raises(ProviderError, match=expected):
        collect(p)

    entries = fake_agy.entries()
    if stub_mode == "permission_request":
        replies = [e["msg"] for e in entries if e["event"] == "client_reply"]
        assert replies and replies[0]["result"]["outcome"]["outcome"] == "cancelled"
    elif stub_mode == "client_method":
        replies = [e["msg"] for e in entries if e["event"] == "client_reply"]
        assert replies and replies[0]["error"]["code"] == -32601
    assert any(e["event"] == "cancelled" for e in entries)


@pytest.mark.parametrize(
    "stub_mode, expected",
    [
        ("crash_on_start", "agy login"),
        ("init_error", "agy login"),
        ("new_error", "agy login"),
        ("no_sid", "sessionId"),
        ("model_error", "agy models"),
        ("prompt_error", "agy login"),
        ("eof_mid_turn", "exited unexpectedly"),
    ],
)
def test_error_handling_and_redaction(fake_agy, stub_mode, expected):
    fake_agy.mode(stub_mode)
    p = provider_for(fake_agy, "agy:")
    with pytest.raises(ProviderError) as exc_info:
        collect(p)
    msg = str(exc_info.value)
    assert expected in msg
    assert "sk-secret1234567890abcdef" not in msg


def test_request_timeout_and_cancellation(fake_agy, monkeypatch):
    fake_agy.mode("hang")
    monkeypatch.setattr(agy, "TURN_TIMEOUT_S", 0.25)
    p = provider_for(fake_agy, "agy:")
    with pytest.raises(ProviderError, match="timed out"):
        collect(p)

    # Explicit task cancellation sends session/cancel and cleans up
    monkeypatch.setattr(agy, "TURN_TIMEOUT_S", 10.0)

    async def cancel_mid_stream() -> None:
        try:
            task = asyncio.create_task(p.stream(MSGS, images=(FRAME,)).__anext__())
            await asyncio.sleep(0.25)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0.1)
        finally:
            await agy.close_shared()

    asyncio.run(cancel_mid_stream())
    assert any(e["event"] == "cancelled" for e in fake_agy.entries())


@posix_only
def test_find_agy_enforces_trust_and_explicit_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    exe = bin_dir / "agy"
    exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(0o755)

    # Found under trusted home install folder
    assert agy.find_agy(env={"HOME": str(tmp_path), "PATH": ""}, home=tmp_path) == str(exe)
    assert accounts.find(
        next(c for c in accounts.CLIS if c.id == "antigravity"), env={"PATH": ""}, home=tmp_path
    ) == str(exe)

    # Explicit config / FREEFALL_AGY_BIN must be absolute and trusted
    cfg = Config(agy_bin=str(exe))
    assert agy.find_agy(cfg, env={"PATH": ""}, home=tmp_path / "other") == str(exe)
    assert agy.find_agy(Config(agy_bin="relative/agy"), env={"PATH": ""}, home=tmp_path) is None
    assert agy.find_agy(env={"FREEFALL_AGY_BIN": str(exe), "PATH": ""}, home=tmp_path / "other") == str(exe)

    # World-writable folder is refused
    bin_dir.chmod(bin_dir.stat().st_mode | stat.S_IWOTH)
    try:
        assert agy.find_agy(env={"HOME": str(tmp_path), "PATH": ""}, home=tmp_path) is None
        assert agy.find_agy(cfg, env={"PATH": ""}, home=tmp_path) is None
    finally:
        bin_dir.chmod(0o755)

    # Relative and current-folder PATH entries are skipped
    monkeypatch.chdir(bin_dir)
    assert agy.find_agy(env={"PATH": ".:bin"}, home=tmp_path / "nobody") is None

    # Missing binary raises actionable ProviderError
    p = get_provider("agy:", Config(data_dir=str(tmp_path / "data")))
    monkeypatch.setattr(agy, "find_agy", lambda cfg=None: None)
    with pytest.raises(ProviderError, match="agy login"):
        collect(p)
