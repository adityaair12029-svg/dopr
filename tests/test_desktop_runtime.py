"""Desktop timeline events use acknowledgements from the native client."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from clients.windows.desktop.runtime import DesktopSession, Request


def test_drive_task_approval_covers_start_but_sensitive_actions_ask_every_time(tmp_path, monkeypatch):
    from brain_host import as_brain_host

    from freefall.commands import parse_line
    from freefall.decide.local import LocalDecider
    from freefall.server.dispatch import WireGate

    as_brain_host(monkeypatch, "windows")

    async def check():
        spec = Request("Send an email", provider="ollama:vision", mode="drive")
        cfg = spec.config()
        cfg.data_dir = str(tmp_path)
        prompts = []

        def notify(kind, value):
            if kind == "confirm":
                summary, reply, _ = value
                prompts.append(summary)
                reply.set_result(True)

        s = DesktopSession(cfg, request_spec=spec, notify=notify)
        s.mode, s.platform = "drive", "windows"
        s.owner = s.consent = True
        s.modes = {"drive"}
        gate = WireGate(s, LocalDecider())
        s.cmd_id = "test"

        async def plan(*args, **kwargs):
            # Exercise the real task activation without calling a planner.
            return None

        monkeypatch.setattr(s, "plan", plan)

        async def step(line):
            return await gate.check(parse_line(line), context="Task: Send an email")

        try:
            await s.receive(json.dumps({"type": "input.text.append", "data": {"text": spec.text}}))
            for line in ("press win", "press win+s", "press ctrl+esc", "press tab"):
                assert (await step(line)).action == "allow"
            assert prompts == []
            for line in ("press ctrl+return", "press ctrl+return", "press ctrl+delete", "press ctrl+w"):
                assert (await step(line)).confirmed
            assert len(prompts) == 4
            s.current += 1
            assert (await step("press win")).confirmed
        finally:
            await s.close()

    asyncio.run(check())


def test_drive_task_approval_expires_and_never_approves_a_sensitive_step(tmp_path, monkeypatch):
    from brain_host import as_brain_host

    from freefall.commands import parse_line
    from freefall.decide.local import LocalDecider
    from freefall.server.dispatch import WireGate

    as_brain_host(monkeypatch, "windows")

    async def check():
        spec = Request("Send an email", provider="ollama:vision", mode="drive")
        cfg = spec.config()
        cfg.data_dir = str(tmp_path)
        s = DesktopSession(cfg, request_spec=spec, notify=lambda *_: None)
        s.platform, s.mode, s.modes = "windows", "drive", {"drive"}
        s.consent = s.owner = True
        gate = WireGate(s, LocalDecider())
        step = parse_line("press win")

        async def assess(cmd):
            return (await gate.assess(parse_line(cmd), context="Task: Send an email")).action

        async def plan(*args, **kwargs):
            return None

        monkeypatch.setattr(s, "plan", plan)
        try:
            assert await assess("press win") == "confirm"
            event = json.dumps({"type": "input.text.append", "data": {"text": spec.text}})
            await s.receive(event)
            assert await assess("press win") == "allow"
            for line in (
                "press win+r",
                "press ctrl+return",
                "press ctrl+delete",
                "press alt+f4",
                "press return",
                'type "my password"',
                "click 12 19",
            ):
                assert await assess(line) == "confirm", line
            assert await assess('type "rm -rf /"') == "deny"
            for key, value in (("mode", "background"), ("consent", False), ("owner", False), ("stopping", True)):
                original = getattr(s, key)
                setattr(s, key, value)
                assert await assess("press win") == "confirm", key
                setattr(s, key, original)
            assert (await gate.assess(step, context=spec.text, held=["control"])).action == "confirm"
            assert (await gate.assess(step, context=spec.text, allow_fast=False)).action == "confirm"
            assert (await gate.assess(step, context=spec.text, stale=True)).action == "confirm"
            s.state["held"] = ["alt"]
            assert await assess("press win") == "confirm"
            s.state["held"] = []
            assert (await gate.assess(step, context=spec.text, under="Pay now")).action == "confirm"
            focus = [{"role": "button", "title": "Send"}]
            assert (await gate.assess(step, context=spec.text, focus=focus)).action == "confirm"
            await s.job
            await s.receive(event)
            assert await assess("press win") == "confirm"
        finally:
            await s.close()

    asyncio.run(check())


def test_invalid_desktop_request_ends_capture():
    async def check():
        spec = Request("hi")
        socket = AsyncMock()
        events = []
        session = DesktopSession(spec.config(), socket, request_spec=spec, notify=lambda k, v: events.append((k, v)))
        try:
            await session.emit("error", code="bad_event", message="Invalid event or busy session")
            assert events[0][1]["code"] == "bad_event"
            socket.send.assert_awaited_once()
            socket.close.assert_awaited_once_with(1008, "invalid desktop request")
        finally:
            await session.close()

    asyncio.run(check())


def test_selected_model_reaches_planner_request(monkeypatch, tmp_path):
    from freefall.providers import openai_compatible
    from freefall.providers.base import Message
    from clients.windows.desktop.runtime import DesktopSession

    sent = []

    async def respond(url, *, payload, **kwargs):
        sent.append((url, payload["model"], payload["messages"][-1]["content"]))
        yield {"choices": [{"delta": {"content": 'done "ready"'}}]}

    async def check():
        request = Request("Open Calculator", provider="ollama:vision:latest", mode="drive")
        cfg = request.config()
        cfg.data_dir = str(tmp_path)
        session = DesktopSession(cfg, request_spec=request, notify=lambda *_: None)
        try:
            model = session.brain(planning=True).provider
            reply = [chunk async for chunk in model.stream([Message("user", request.text)])]
            assert reply == ['done "ready"']
            assert sent == [("http://127.0.0.1:11434/v1/chat/completions", "vision:latest", request.text)]
        finally:
            await session.close()

    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(openai_compatible, "sse_json", respond)
    asyncio.run(check())


def test_native_drive_uses_selected_planner_and_task(monkeypatch):
    from clients.windows.desktop import runtime

    process = AsyncMock()
    process.returncode = 0
    process.communicate.return_value = (b"", b"")
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(runtime.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    request = Request("Open Calculator", provider="ollama:vision:latest", mode="drive")
    cfg = request.config()
    assert cfg.provider == "ollama:vision:latest"
    asyncio.run(runtime.run_client(__file__, request, cfg, lambda *_: None))
    _, flag, url, mode, target = spawn.await_args.args
    assert (flag, mode, target) == ("--desktop", "drive", "")
    assert url.startswith("ws://127.0.0.1:")
    process.communicate.assert_awaited_once_with(b"Open Calculator")
    with pytest.raises(ValueError, match="planner changed"):
        asyncio.run(runtime.run_client(__file__, request, Request("demo").config(), lambda *_: None))
    spawn.assert_awaited_once()


@pytest.mark.parametrize("cancelled", [False, True])
def test_desktop_releases_providers_before_loop_exit(monkeypatch, cancelled):
    from clients.windows.desktop import runtime

    async def check():
        close_codex = AsyncMock()
        close_http = AsyncMock()
        monkeypatch.setattr(runtime.chatgpt, "close_all", close_codex)
        monkeypatch.setattr(runtime, "aclose_all", close_http)
        # Replace the native client before launch. The ephemeral server is loopback only.
        process = AsyncMock()
        process.returncode = 0
        process.communicate.return_value = (b"", b"")
        if cancelled:
            process.communicate.side_effect = asyncio.CancelledError
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        monkeypatch.setattr(runtime.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
        spec = Request("hi")
        run = runtime.run_client(__file__, spec, spec.config(), lambda k, v: None)
        if cancelled:
            with pytest.raises(asyncio.CancelledError):
                await run
        else:
            await run
        close_codex.assert_awaited_once()
        close_http.assert_awaited_once()

    asyncio.run(check())


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"ok": True, "at": 42}, {"ok": True, "error": ""}),
        ({"ok": False, "error": "blocked"}, {"ok": False, "error": "blocked"}),
        (None, {"ok": False, "error": "no acknowledgement"}),
    ],
)
def test_activity_matches_command_reply(reply, expected):
    async def check():
        events = []
        spec = Request("hi", provider="ollama:model")
        session = DesktopSession(spec.config(), request_spec=spec, notify=lambda k, v: events.append((k, v)))
        session.cmd_id = "c_1"
        item = {"cmd_id": session.cmd_id, "line": "click 20 40"}
        try:
            task = asyncio.create_task(
                session.request(session.cmd_id, "computer.commands", 1 if reply else 0, cmds=[item])
            )
            await asyncio.sleep(0)
            if reply:
                results = [{"cmd_id": "old", "ok": False}, {"cmd_id": session.cmd_id, **reply}]
                await session.receive(json.dumps({"type": "computer.command.results", "data": {"results": results}}))
                assert await task == results[1]
            else:
                assert await task is None
            assert events == [
                ("activity", item),
                ("action", item["line"]),
                ("result", {"cmd_id": session.cmd_id, **expected}),
            ]
        finally:
            await session.close()

    asyncio.run(check())
