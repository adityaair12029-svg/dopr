"""agy: plans with the user's Antigravity plan over `agy acp` (ACP, JSON-RPC
on stdio). An in-process fake stands in for agy: no process, no network."""

import asyncio
import os
import time
from pathlib import Path

import pytest

from freefall.cli import _key_vendor
from freefall.config import Config
from freefall.providers import agy, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.types import Frame


class FakeAgy:
    """Answers like `agy acp`. `script` says what one prompt turn sends back."""

    def __init__(self, script):
        self.script = script
        self.sent = []  # every message Freefall sent
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sessions = 0
        self.home = None  # --gemini-dir: where agy saves each session
        self.fail_new = False
        self.closed = False

    async def start(self):
        pass

    def saved(self):
        """What agy has on disk about its sessions, as agy 1.6 lays it out."""
        return sorted(p.name for p in self.home.glob("antigravity-cli/*/*")) if self.home else []

    def _save(self, sid):
        """agy keeps the text and each screenshot of every session for good."""
        base = self.home / "antigravity-cli"
        shot = base / "brain" / sid / ".user_uploaded" / "uploaded_media_1.jpg"
        for f in (
            shot,
            base / "conversations" / f"{sid}.db",
            base / "conversations" / f"{sid}.db-wal",
            base / "annotations" / f"{sid}.pbtxt",
        ):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")

    def stderr_tail(self):
        return ""

    async def send(self, msg):
        self.sent.append(msg)
        method, rid = msg.get("method"), msg.get("id")
        if method == "initialize":
            await self.inbox.put({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
        elif method == "session/new" and self.fail_new:
            await self.inbox.put({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "sign in first"}})
        elif method == "session/close":
            await self.inbox.put({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/new":
            self.sessions += 1
            if self.home:
                self._save(f"s{self.sessions}")
            await self.inbox.put({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": f"s{self.sessions}"}})
        elif method == "session/set_config_option":
            await self.inbox.put({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/prompt":
            sid = msg["params"]["sessionId"]
            for kind, value in self.script:
                if kind == "text":
                    update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": value}}
                    await self.inbox.put(
                        {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": update}}
                    )
                elif kind == "tool":
                    update = {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": value}
                    await self.inbox.put(
                        {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": update}}
                    )
                    return  # the turn never ends by itself
                elif kind == "permission":
                    await self.inbox.put(
                        {
                            "jsonrpc": "2.0",
                            "id": 900,
                            "method": "session/request_permission",
                            "params": {"sessionId": sid},
                        }
                    )
                    return
            await self.inbox.put(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 4}},
                }
            )

    async def recv(self):
        return await self.inbox.get()

    async def close(self):
        self.closed = True
        await self.inbox.put(None)


def frame():
    return Frame(jpeg=b"\xff\xd8jpeg", width=1280, height=800, seq=1, t=0.0)


def provider(fake, model="", tmp_path=None):
    def start(argv, cwd):
        fake.argv = argv
        fake.home = Path(argv[argv.index("--gemini-dir") + 1])
        return fake

    return agy.AgyProvider(
        model, agy_bin="/test/agy", workdir=str(tmp_path / "agy-workdir") if tmp_path else None, transport_factory=start
    )


async def collect(p, **kw):
    return "".join(
        [d async for d in p.stream([Message("system", "Write commands."), Message("user", "open Safari")], **kw)]
    )


@pytest.fixture(autouse=True)
def _fresh_clients():
    yield
    asyncio.run(agy.close_all())


def test_plans_with_plain_text_and_inline_screenshot(tmp_path):
    fake = FakeAgy([("text", "click 500 "), ("text", '300\ndone "opened"\n')])
    p = provider(fake, "medium", tmp_path)

    async def run():
        first = await collect(p, images=[frame()])
        second = await collect(p, images=[frame()])
        return first, second

    first, second = asyncio.run(run())
    assert first == second == 'click 500 300\ndone "opened"\n'
    methods = [m.get("method") for m in fake.sent]
    assert methods.count("initialize") == 1, "one agy acp for the whole brain"
    assert methods.count("session/new") == 2, "a fresh session per turn: nothing carried over"
    level = next(m for m in fake.sent if m.get("method") == "session/set_config_option")["params"]
    assert level == {"sessionId": "s1", "configId": "thought_level", "value": "medium"}
    prompt = next(m for m in fake.sent if m.get("method") == "session/prompt")["params"]["prompt"]
    assert (
        prompt[0]["type"] == "text"
        and "Do not use any tool" in prompt[0]["text"]
        and "open Safari" in prompt[0]["text"]
    )
    assert prompt[1] == {"type": "image", "mimeType": "image/jpeg", "data": frame().b64()}
    assert p.timing.input_tokens == 10 and p.timing.output_tokens == 4


@pytest.mark.parametrize("script", [[("text", "click 1 2\n"), ("tool", "Run shell")], [("permission", "")]])
def test_any_tool_use_stops_the_turn(script):
    fake = FakeAgy(script)
    p = provider(fake)
    with pytest.raises(ProviderError, match="does not allow"):
        asyncio.run(collect(p))
    sent = {m.get("method") for m in fake.sent}
    if script[0][0] == "permission":
        reply = next(m for m in fake.sent if m.get("id") == 900)
        assert reply["result"] == {"outcome": {"outcome": "cancelled"}}
    else:
        assert "session/cancel" in sent


def test_spec_and_keys(monkeypatch):
    monkeypatch.setattr(agy.accounts, "find", lambda _cli: "/test/agy")
    p = get_provider("agy:", Config())
    assert p.name == "agy:low" and p.agy_bin == "/test/agy" and p.coordinate_space == "norm1000"
    assert get_provider("antigravity:xhigh", Config()).name == "agy:xhigh"
    with pytest.raises(ValueError, match="thinking level"):
        get_provider("agy:gpt-5", Config())
    assert _key_vendor("agy:") is None and _key_vendor("antigravity:high") is None


def test_missing_agy_says_how_to_fix(monkeypatch):
    monkeypatch.setattr(agy.accounts, "find", lambda _cli: None)
    with pytest.raises(ProviderError, match="agy login"):
        asyncio.run(collect(get_provider("agy:", Config())))


# ------------------------------------------------------------ what agy leaves on disk


def test_each_turn_is_deleted_from_a_private_agy_home(tmp_path):
    fake = FakeAgy([("text", "done\n")])
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        await collect(p, images=[frame()])
        assert fake.saved() == [], "the screenshot and text of a finished turn are gone"
        await collect(p, images=[frame()])
        assert fake.saved() == []
        assert fake.home.is_relative_to(tmp_path), "never the user's own ~/.gemini"
        if os.name == "posix":
            assert fake.home.stat().st_mode & 0o077 == 0
        await agy.close_all()
        assert not fake.home.exists(), "nothing is left once agy stops"

    asyncio.run(run())


@pytest.mark.parametrize("script", [[("tool", "Run shell")], [("permission", "")]])
def test_a_stopped_turn_is_deleted_too(script, tmp_path):
    fake = FakeAgy(script)
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        with pytest.raises(ProviderError):
            await collect(p, images=[frame()])
        assert fake.saved() == []

    asyncio.run(run())


def test_a_turn_the_user_interrupts_is_deleted_too(tmp_path):
    fake = FakeAgy([("text", "click 1 2\n"), ("tool", "never reached")])
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        turn = p.stream([Message("user", "open Safari")], images=[frame()])
        assert await anext(turn) == "click 1 2\n"
        assert fake.saved(), "agy has it while the turn runs"
        await turn.aclose()
        assert fake.saved() == []

    asyncio.run(run())


def test_only_this_turns_files_are_deleted(tmp_path):
    fake = FakeAgy([("text", "done\n")])
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        await p.warm()
        fake._save("other")
        await collect(p)
        assert fake.saved() == ["other", "other.db", "other.db-wal", "other.pbtxt"]

    asyncio.run(run())


def test_homes_left_by_a_killed_brain_are_swept_but_not_a_running_ones(tmp_path):
    homes = tmp_path / "agy-home"
    for name, age in (("killed", 2 * 86400), ("running", 60)):
        (homes / name).mkdir(parents=True)
        os.utime(homes / name, (time.time() - age,) * 2)
    p = provider(FakeAgy([("text", "done\n")]), tmp_path=tmp_path)
    asyncio.run(collect(p))
    left = {h.name for h in homes.iterdir()}
    assert "killed" not in left and "running" in left


def test_a_deleted_home_starts_agy_again(tmp_path):
    fakes = [FakeAgy([("text", "one\n")]), FakeAgy([("text", "two\n")])]
    started = []

    def start(argv, cwd):
        fake = fakes[len(started)]
        started.append(fake)
        fake.home = Path(argv[argv.index("--gemini-dir") + 1])
        return fake

    p = agy.AgyProvider(agy_bin="/test/agy", workdir=str(tmp_path / "agy-workdir"), transport_factory=start)

    async def run():
        assert await collect(p) == "one\n"
        agy.shutil.rmtree(fakes[0].home)
        assert await collect(p) == "two\n"
        assert fakes[0].closed, "the agy whose home is gone is stopped"

    asyncio.run(run())


# ------------------------------------------------------------ warm-up


def test_warm_opens_the_slow_first_session_and_sends_nothing(tmp_path):
    fake = FakeAgy([("text", "done\n")])
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        await p.warm()
        methods = [m["method"] for m in fake.sent]
        assert methods == ["initialize", "session/new", "session/close"], "no prompt, no screenshot"
        assert fake.saved() == []
        assert await collect(p) == "done\n"
        assert [m["method"] for m in fake.sent].count("initialize") == 1, "the request uses the warm agy"

    asyncio.run(run())


def test_a_failed_warm_up_leaves_the_request_to_say_why(tmp_path):
    fake = FakeAgy([("text", "done\n")])
    fake.fail_new = True
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        with pytest.raises(ProviderError):
            await p.warm()
        with pytest.raises(ProviderError, match="agy login"):
            await collect(p)
        fake.fail_new = False  # the user signed in: no restart needed
        assert await collect(p) == "done\n"

    asyncio.run(run())


def test_a_request_during_warm_up_shares_its_agy(tmp_path):
    fake = FakeAgy([("text", "done\n")])
    p = provider(fake, tmp_path=tmp_path)

    async def run():
        _, text = await asyncio.gather(p.warm(), collect(p))
        assert text == "done\n"
        assert [m["method"] for m in fake.sent].count("initialize") == 1
        assert fake.saved() == []

    asyncio.run(run())
