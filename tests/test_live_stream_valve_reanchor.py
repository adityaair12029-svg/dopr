"""Regression tests for Live `StreamValve` re-anchor, idle-pause timing, and
pre-roll egress fencing during `SAFETY_PAUSED` / `close()`.

All tests are offline: fake Live backend, synthetic PIL frames, no network,
and no real input.
"""

from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.live.agent import StreamState
from freefall.types import Frame

from test_live import local_session, silence, tone


def _screen(color: str, w: int = 128, h: int = 96) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


async def _wait_until(pred, timeout: float = 0.3) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(0.01)
    return True


def test_idle_resume_sends_reanchor_keyframe_immediately_on_static_screen():
    async def run():
        now = [0.0]
        s, _ = local_session()
        s.clock.now = lambda: now[0]
        await s.live_start()
        agent = s.live
        assert agent is not None
        try:
            agent.backend.prefers_crops = True
            agent.idle_pause_s = 2.0
            agent.last_activity_t = 0.0

            sent_frames: list[tuple[Frame, str]] = []
            paused_states: list[bool] = []

            async def record_frame(frame: Frame, note: str = "") -> bool:
                sent_frames.append((frame, note))
                return True

            async def record_paused(paused: bool) -> None:
                paused_states.append(paused)

            agent.backend.send_frame = record_frame
            agent.backend.set_paused = record_paused

            first = s.ring.push(Frame(_screen("red"), 128, 96, now[0]))
            assert await _wait_until(lambda: any(f.seq == first.seq for f, _ in sent_frames), timeout=1.5)
            before = len(sent_frames)

            # Enter IDLE_PAUSED via silent audio after idle_pause_s.
            now[0] = 3.0
            agent.feed_audio(silence(0.1))
            assert await _wait_until(lambda: agent.stream_state == StreamState.IDLE_PAUSED, timeout=0.5)
            assert paused_states == [True]

            # A frame arrives while paused and is skipped by `_frames` (advancing last_seq).
            changed = s.ring.push(Frame(_screen("yellow"), 128, 96, now[0] + 0.1))
            await asyncio.sleep(0.06)
            assert len(sent_frames) == before

            # Wake on voiced audio with NO new frame pushed afterward (static screen).
            now[0] = 4.0
            agent.feed_audio(tone(0.05))
            assert await _wait_until(lambda: len(sent_frames) == before + 1, timeout=0.3)
            frame, note = sent_frames[-1]
            assert frame.seq == changed.seq
            assert note == ""
            assert paused_states == [True, False]
            assert agent._reanchor_frame is False
        finally:
            await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("approved", [True, False])
def test_safety_pause_resume_sends_reanchor_keyframe_immediately_on_static_screen(approved):
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        assert agent is not None
        try:
            agent.backend.prefers_crops = True
            sent_frames: list[tuple[Frame, str]] = []

            async def record_frame(frame: Frame, note: str = "") -> bool:
                sent_frames.append((frame, note))
                return True

            agent.backend.send_frame = record_frame

            first = s.ring.push(Frame(_screen("red"), 128, 96, s.clock.now()))
            assert await _wait_until(lambda: any(f.seq == first.seq for f, _ in sent_frames), timeout=1.5)
            before = len(sent_frames)

            await agent.enter_safety_pause("confirm")
            changed = s.ring.push(Frame(_screen("green"), 128, 96, s.clock.now() + 0.1))
            await asyncio.sleep(0.06)
            assert len(sent_frames) == before

            # Resume without pushing any extra frame afterward (static screen).
            await agent.exit_safety_pause(approved=approved)
            assert await _wait_until(lambda: len(sent_frames) == before + 1, timeout=0.3)
            frame, note = sent_frames[-1]
            assert frame.seq == changed.seq
            assert note == ""
            assert agent._reanchor_frame is False
        finally:
            await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_idle_pause_closes_promptly_on_static_screen_without_audio():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        assert agent is not None
        try:
            sent_frames: list[Frame] = []

            async def record_frame(frame: Frame, note: str = "") -> bool:
                sent_frames.append(frame)
                return True

            agent.backend.send_frame = record_frame
            # Configure a short idle timeout before `_frames` enters its wait, with no audio and no new frames.
            agent.idle_pause_s = 0.25
            agent.last_activity_t = s.clock.now()
            agent.last_voice_t = -1e9
            agent.last_tool_t = -1e9
            agent.last_act_t = None

            s.ring.push(Frame(_screen("red"), 128, 96, s.clock.now()))
            assert await _wait_until(lambda: bool(sent_frames), timeout=1.5)
            agent.last_activity_t = s.clock.now()

            assert await _wait_until(lambda: agent.stream_state == StreamState.IDLE_PAUSED, timeout=1.0)
        finally:
            await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_preroll_flush_stops_if_safety_pause_intervenes():
    async def run():
        now = [0.0]
        s, _ = local_session()
        s.clock.now = lambda: now[0]
        await s.live_start()
        agent = s.live
        assert agent is not None
        try:
            agent.idle_pause_s = 2.0
            agent.last_activity_t = 0.0

            sent_audio: list[bytes] = []

            async def record_audio(pcm: bytes, rate: int) -> None:
                sent_audio.append(pcm)
                if len(sent_audio) == 1:
                    await agent.enter_safety_pause("confirm")

            agent.backend.send_audio = record_audio

            now[0] = 3.0
            agent.feed_audio(silence(0.1))
            assert await _wait_until(lambda: agent.stream_state == StreamState.IDLE_PAUSED, timeout=0.5)

            for _ in range(3):
                agent.feed_audio(silence(0.05))
            await asyncio.sleep(0.05)
            assert sent_audio == []

            now[0] = 4.0
            agent.feed_audio(tone(0.05))
            await asyncio.sleep(0.08)
            assert agent.stream_state == StreamState.SAFETY_PAUSED
            assert len(sent_audio) == 1
        finally:
            await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_resume_stream_is_noop_after_close():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        assert agent is not None
        paused_states: list[bool] = []

        async def record_paused(paused: bool) -> None:
            paused_states.append(paused)

        agent.backend.set_paused = record_paused
        await agent.enter_idle_pause("idle")
        await agent.close()
        paused_states.clear()

        await agent.resume_stream("voice")
        assert agent.stream_state == StreamState.IDLE_PAUSED
        assert paused_states == []

    asyncio.run(asyncio.wait_for(run(), 5))


def test_reanchor_skips_held_frame_without_spinning_and_sends_when_clear():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        assert agent is not None
        try:
            agent.backend.prefers_crops = True
            sent_frames: list[tuple[Frame, str]] = []

            async def record_frame(frame: Frame, note: str = "") -> bool:
                sent_frames.append((frame, note))
                return True

            agent.backend.send_frame = record_frame

            await agent.enter_idle_pause("idle")
            s.ring.push(Frame(_screen("yellow"), 128, 96, s.clock.now()))
            await asyncio.sleep(0.06)
            s.frames_held = ("privacy", s.clock.now())
            skipped_before = agent.metrics.frames_skipped

            await agent.resume_stream("voice")
            await asyncio.sleep(0.15)
            assert sent_frames == []
            assert agent.metrics.frames_skipped - skipped_before < 10

            s.frames_held = None
            fresh = s.ring.push(Frame(_screen("blue"), 128, 96, s.clock.now() + 0.2))
            assert await _wait_until(lambda: len(sent_frames) == 1, timeout=0.3)
            frame, note = sent_frames[0]
            assert frame.seq == fresh.seq
            assert note == ""
            assert agent._reanchor_frame is False
        finally:
            await s.live_stop()

    asyncio.run(asyncio.wait_for(run(), 5))
