"""LiveAgent.tool_check must never send a held or pre-clear stale frame to the decider."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from test_live import jpeg, local_session

from freefall.live.agent import LiveAgent
from freefall.live.fake import FakeLiveBackend
from freefall.types import Frame


class RecordingDecider:
    def __init__(self, probability: float = 0.9):
        self.probability = probability
        self.calls: list[Frame] = []

    async def decide(self, questions, images=()):
        self.calls.extend(images)
        return [SimpleNamespace(probability=self.probability)]


def _make_agent():
    s, _ = local_session()
    decider = RecordingDecider()
    agent = LiveAgent(s, FakeLiveBackend(), None, decider)
    return s, agent, decider


def test_tool_check_refuses_while_frames_held():
    async def run():
        s, agent, decider = _make_agent()
        s.note_frames_held("password field")
        agent.last_act_t = s.clock.now()
        t0 = time.monotonic()
        res = await agent.tool_check("Is it done?")
        elapsed = time.monotonic() - t0
        assert res["ok"] is False
        assert "held:" in res["error"] and "password field" in res["error"]
        assert decider.calls == []
        assert agent.metrics.decisions == 0
        assert elapsed < 0.5, f"waited {elapsed:.2f}s while frames were already held"

    asyncio.run(asyncio.wait_for(run(), 5))


def test_tool_check_refuses_stale_frame_during_hold_recovery():
    async def run():
        s, agent, decider = _make_agent()
        s.note_frames_held("password field")
        s.note_frames_held(None)  # hold cleared, but newest frame is still from before clear
        res = await agent.tool_check("Is it done?")
        assert res["ok"] is False
        assert "held:" in res["error"]
        assert decider.calls == []
        assert agent.metrics.decisions == 0

    asyncio.run(asyncio.wait_for(run(), 5))


def test_tool_check_refuses_when_hold_begins_during_wait():
    async def run():
        s, agent, decider = _make_agent()
        f0 = s.ring.newest()
        assert f0 is not None
        agent.last_act_t = f0.t

        async def start_hold():
            await asyncio.sleep(0.05)
            s.note_frames_held("password field")

        trigger = asyncio.create_task(start_hold())
        t0 = time.monotonic()
        res = await agent.tool_check("Is it done?")
        elapsed = time.monotonic() - t0
        await trigger

        assert res["ok"] is False
        assert "held:" in res["error"] and "password field" in res["error"]
        assert decider.calls == []
        assert agent.metrics.decisions == 0
        assert elapsed < 0.5, f"waited {elapsed:.2f}s instead of waking when hold began"

    asyncio.run(asyncio.wait_for(run(), 5))


def test_tool_check_refuses_when_hold_starts_and_clears_during_wait_with_stale_frame():
    async def run():
        s, agent, decider = _make_agent()
        f0 = s.ring.newest()
        assert f0 is not None
        agent.last_act_t = f0.t

        async def hold_and_clear():
            await asyncio.sleep(0.05)
            s.note_frames_held("password field")
            s.note_frames_held(None)

        trigger = asyncio.create_task(hold_and_clear())
        res = await agent.tool_check("Is it done?")
        await trigger

        assert res["ok"] is False
        assert "held:" in res["error"]
        assert decider.calls == []
        assert agent.metrics.decisions == 0

    asyncio.run(asyncio.wait_for(run(), 5))


def test_tool_check_succeeds_on_fresh_frame_after_hold_clears():
    async def run():
        s, agent, decider = _make_agent()
        s.note_frames_held("password field")
        s.note_frames_held(None)
        fresh = Frame(jpeg(), 1280, 831, s.clock.now() + 1.0, meta={"hold_generation": s._frame_generation})
        s.ring.push(fresh)

        res = await agent.tool_check("Is it done?")
        assert res == {"ok": True, "answer": "yes", "probability": 0.9}
        assert decider.calls == [fresh]
        assert agent.metrics.decisions == 1

    asyncio.run(asyncio.wait_for(run(), 5))


def test_tool_check_waits_for_post_action_frame_after_earlier_hold():
    async def run():
        s, agent, decider = _make_agent()
        # Ring retains the pre-hold frame from generation 0 after hold clears.
        s.note_frames_held("password field")
        s.note_frames_held(None)
        pre_act_t = s.clock.now() + 1.0
        pre_act = Frame(jpeg(), 1280, 831, pre_act_t, meta={"hold_generation": s._frame_generation})
        s.ring.push(pre_act)
        agent.last_act_t = pre_act_t

        post_act = Frame(jpeg(), 1280, 831, pre_act_t + 0.2, meta={"hold_generation": s._frame_generation})

        async def push_post_action():
            await asyncio.sleep(0.05)
            s.ring.push(post_act)

        pusher = asyncio.create_task(push_post_action())
        res = await agent.tool_check("Is it done?")
        await pusher

        assert res == {"ok": True, "answer": "yes", "probability": 0.9}
        assert decider.calls == [post_act]
        assert agent.metrics.decisions == 1

    asyncio.run(asyncio.wait_for(run(), 5))
