"""`freefall run --voice`: a spoken stop word ends the running task, as at the
app's push to talk. No microphone, model or network."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from freefall import cli
from freefall.audio import VoicePipeline
from freefall.brain.loop import Brain, BrainConfig
from freefall.capture.ring import Frame, FrameRing
from freefall.clock import SessionClock
from freefall.config import Config
from freefall.decide.base import Answer
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from test_semantic_wait_and_ocr_fallback import _RecordingExecutor

RATE = 16_000
SPEECH = b"\x40\x1f" * (RATE * 300 // 1000)
CHUNK = RATE * 100 // 1000  # as a microphone sends it
END = b"\x00\x00" * (RATE * 3)
REQUEST = "open notes and write milk"
SPOTIFY = "stop the music in Spotify"  # begins with a stop word, and is a request


class Words:
    """Speech-to-text that answers with the next scripted transcript."""

    name = "fixture"

    def __init__(self, *texts):
        self.texts = list(texts)

    async def transcribe(self, pcm, rate):
        return self.texts.pop(0)


class Judge:
    """Says every question is true, except about the words in `no`."""

    name = "fixture"

    def __init__(self, *no):
        self.no = no

    async def decide(self, questions, *, text, images=()):
        p = 0.0 if text in self.no else 1.0
        return [Answer(name=q.name, kind=q.kind, probability=p) for q in questions]


class Broken:
    name = "fixture"

    async def decide(self, questions, *, text, images=()):
        raise RuntimeError("synthetic decider failure")


def start(monkeypatch, brain, words, decider, chunks):
    """The CLI's voice start on scripted audio; the first request, or None."""
    lines = []
    monkeypatch.setattr("freefall.audio.make_stt", lambda *_: words)
    monkeypatch.setattr("freefall.audio.stt.missing_key", lambda _: False)
    monkeypatch.setattr("freefall.audio.wav_chunks", lambda *_, **__: chunks)
    args = SimpleNamespace(voice_file="fixture.wav")
    cfg = Config(stt="whisper-local", stt_early="off", partial_every_s=60)
    return cli._voice_start(args, cfg, decider, brain, lines.append), lines


class Listener:
    """The parts of a brain the voice start uses."""

    def __init__(self):
        self.killswitch = KillSwitch()
        self.heard = []

    def add_utterance(self, text, joined=None):
        self.heard.append(text)


@pytest.mark.parametrize("word", ["Stop.", "arrête", "停止", "please stop"])
@pytest.mark.parametrize("decider", [None, Judge(), Broken()], ids=["no-decider", "addressed", "decider-fails"])
def test_a_spoken_stop_ends_the_run(monkeypatch, word, decider):
    # The words judged "not addressed", or judged by nobody, stop it too.
    if isinstance(decider, Judge):
        decider = Judge(word)

    class FirstOnly:
        """The request is judged addressed; the stop meets the decider under test."""

        name = "fixture"

        async def decide(self, questions, *, text, images=()):
            return await (Judge() if text == REQUEST else decider).decide(questions, text=text)

    async def run():
        brain = Listener()

        async def chunks():
            for pcm in (SPEECH, END, SPEECH, END):
                yield pcm, RATE

        started, _ = start(monkeypatch, brain, Words(REQUEST, word), decider and FirstOnly(), chunks())
        assert await asyncio.wait_for(started, 5) == REQUEST
        await asyncio.wait_for(brain._voice_task, 5)
        assert brain.killswitch.stopped and "stop" in brain.killswitch.reason
        assert brain.heard == [REQUEST]  # the stop is no new wording of the task

    asyncio.run(run())


def test_other_words_that_mention_stop_are_still_a_request(monkeypatch):
    async def run():
        brain = Listener()

        async def chunks():
            for pcm in (SPEECH, END, SPEECH, END):
                yield pcm, RATE

        started, _ = start(monkeypatch, brain, Words(REQUEST, SPOTIFY), None, chunks())
        assert await asyncio.wait_for(started, 5) == REQUEST
        await asyncio.wait_for(brain._voice_task, 5)
        assert not brain.killswitch.stopped and brain.heard == [REQUEST, SPOTIFY]

    asyncio.run(run())


@pytest.mark.parametrize("decider", [None, Judge()], ids=["no-decider", "addressed"])
@pytest.mark.parametrize("said, task", [("Stop.", None), (SPOTIFY, SPOTIFY)], ids=["stop", "stop-the-music"])
def test_while_idle_only_a_request_starts_a_task(monkeypatch, decider, said, task):
    async def run():
        brain = Listener()

        async def chunks():
            for pcm in (SPEECH, END):
                yield pcm, RATE

        started, _ = start(monkeypatch, brain, Words(said), decider, chunks())
        assert await asyncio.wait_for(started, 5) == task
        await asyncio.wait_for(brain._voice_task, 5)
        assert brain.heard == ([task] if task else []) and not brain.killswitch.stopped

    asyncio.run(run())


def test_a_stop_before_any_request_starts_nothing_and_keeps_listening(monkeypatch):
    async def run():
        brain = Listener()

        async def chunks():
            for pcm in (SPEECH, END, SPEECH, END):
                yield pcm, RATE

        started, lines = start(monkeypatch, brain, Words("Stop.", REQUEST), None, chunks())
        assert await asyncio.wait_for(started, 5) == REQUEST
        await asyncio.wait_for(brain._voice_task, 5)
        assert not brain.killswitch.stopped
        assert any("nothing is running" in line for line in lines)

    asyncio.run(run())


def test_a_stop_after_a_pause_in_the_same_request_drops_it():
    """The adaptive end keeps "open notes and write milk", a pause, "stop" in
    one utterance: its last part alone is the stop word."""

    async def run():
        finals, stops = [], []

        async def chunks():
            # 2 s of speech, a 1 s pause that does not end the request, "stop"
            for loud, n in ((True, 20), (False, 10), (True, 5), (False, 30)):
                for _ in range(n):
                    yield (b"\x40\x1f" if loud else b"\x00\x00") * CHUNK, RATE

        pipe = VoicePipeline(
            Words(f"{REQUEST} stop", REQUEST, "Stop."),
            Judge(),
            partial_every_s=60,
            on_intent=finals.append,
            on_final=finals.append,
            on_stop=stops.append,
        )
        await asyncio.wait_for(pipe.run(chunks()), 5)
        assert stops and not finals

    asyncio.run(run())


def test_a_stop_heard_early_does_not_start_a_task():
    """Four words are enough for a request to start before the user has
    finished; a stop phrase that long must wait for the final transcript."""

    async def run():
        fired, stops = [], []

        async def chunks():
            for _ in range(10):
                yield b"\x40\x1f" * CHUNK, RATE
                await asyncio.sleep(0.01)  # the partial runs while the user talks
            yield END, RATE

        pipe = VoicePipeline(
            Words(*["Freefall, stop it please."] * 12),
            Judge(),
            partial_every_s=0,
            on_intent=fired.append,
            on_final=fired.append,
            on_stop=stops.append,
        )
        events = await asyncio.wait_for(pipe.run(chunks()), 5)
        assert any(e.kind == "partial" for e in events)
        assert not fired and stops == ["Freefall, stop it please."]

    asyncio.run(run())


class Clicks(_RecordingExecutor):
    def __init__(self, killswitch):
        super().__init__()
        self.killswitch = killswitch
        self.clicked = asyncio.Event()

    async def execute(self, cmd, frame, **kw):
        self.clicked.set()
        return await super().execute(cmd, frame, **kw)


@pytest.mark.parametrize(
    "said, ran, status",
    [
        ("Stop.", ["click 10 10"], "stopped"),
        (SPOTIFY, ["click 10 10", "click 20 20", 'done "both clicked"'], "done"),
    ],
    ids=["stop", "stop-the-music"],
)
def test_only_a_stop_interrupts_the_running_brain(monkeypatch, said, ran, status):
    async def run():
        clock, ring, killswitch = SessionClock(), FrameRing(), KillSwitch()
        clicks = Clicks(killswitch)
        buf = BytesIO()
        Image.new("RGB", (800, 600), "white").save(buf, "JPEG")
        ring.push(Frame(jpeg=buf.getvalue(), width=800, height=600, t=clock.now(), seq=1))
        said_stop = asyncio.Event()

        class Planner:
            name = "fixture"

            async def stream(self, *args, **kwargs):
                yield "click 10 10\n"
                await said_stop.wait()
                await asyncio.sleep(0.1)
                yield "click 20 20\n"
                yield 'done "both clicked"\n'

        brain = Brain(
            provider=Planner(),
            decider=None,
            ring=ring,
            executor=clicks,
            gate=SafetyGate(decider=None),
            clock=clock,
            killswitch=killswitch,
            config=BrainConfig(max_turns=1, dry_run=True, read_back=False),
        )

        async def chunks():
            for pcm in (SPEECH, END):
                yield pcm, RATE
            await clicks.clicked.wait()
            for pcm in (SPEECH, END):
                yield pcm, RATE
            said_stop.set()

        started, _ = start(monkeypatch, brain, Words(REQUEST, said), None, chunks())
        task = await asyncio.wait_for(started, 5)
        result = await asyncio.wait_for(brain.run(task), 10)
        await asyncio.wait_for(brain._voice_task, 5)
        assert [r["raw"] for r in clicks.ran] == ran
        assert result.status == status
        assert (SPOTIFY in brain.transcript) == (said == SPOTIFY)  # the running task hears it

    asyncio.run(run())
