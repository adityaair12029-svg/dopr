"""The planner is asked what the user asked, also when the scrubber would
change it ("https://www.youtube.com/@name", "the Basic information page").
What is stored, and what everyone else reads, stays scrubbed.

Offline: fake provider, dry run, a synthetic frame."""

import asyncio
import io
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session
from freefall.tasks import TaskStore
from freefall.types import Frame

KEY = "sk-abcdef1234567890XYZ"


def screenshot():
    out = io.BytesIO()
    Image.new("RGB", (128, 96), "white").save(out, "JPEG")
    return out.getvalue()


def run_in_session(text, monkeypatch):
    """The prompt of every planner call, for a request typed in the app."""
    provider = FakeProvider(script='done "ok"\n')

    async def run():
        session = Session(Config(provider="fake", decider="fake"))
        session.emit = AsyncMock()
        brain = session.planning_brain

        def planning_brain(*args, **kwargs):
            b = brain(*args, **kwargs)
            b.provider = provider
            return b

        async def fresh(**_):
            session.ring.push(Frame(jpeg=screenshot(), width=128, height=96, t=session.clock.now()))

        monkeypatch.setattr(session, "planning_brain", planning_brain)
        monkeypatch.setattr(session, "fresh", fresh)
        try:
            await session.start(text, mode="dry-run", user=True)
            if session.list_job is not None:
                await asyncio.wait_for(session.list_job, 10)
            else:
                await asyncio.wait_for(session.job, 10)
        finally:
            await session.close()

    asyncio.run(run())
    return [call["messages"][1].content for call in provider.calls]


@pytest.mark.parametrize(
    "request_text",
    [
        "Go to https://www.youtube.com/@mkbhd and play the newest video",
        "In Settings open the Basic information page and tell me my name",
    ],
)
def test_the_app_planner_gets_the_request_as_written(monkeypatch, request_text):
    (prompt,) = run_in_session(request_text, monkeypatch)
    assert prompt.splitlines()[0] == f"Task: {request_text}"


def test_each_task_of_a_list_gets_its_request_as_written(monkeypatch):
    first, second = "read https://www.threads.net/@nasa today", "find a basic training plan for a 10k run"
    prompts = run_in_session(f"1. {first}\n2. {second}", monkeypatch)
    assert [p.splitlines()[0] for p in (prompts[0], prompts[-1])] == [f"Task: {first}", f"Task: {second}"]


def test_only_the_planner_reads_the_request_as_written(tmp_path):
    """Error messages, the guide history, saved routines and the clients read
    `title`; some cut or quote it first, where the scrubber no longer sees a key."""
    request, scrubbed = f"sign in with {KEY}", "sign in with [redacted]"
    path = tmp_path / "tasks.sqlite"
    with closing(TaskStore(path)) as store:
        added = store.add(request, activate=True)
        for task in (added, store.get(added.id), store.active(), *store.list(), *store.recent(1)):
            assert (task.title, store.request(task)) == (scrubbed, request)
        assert store.summary() == f"#{added.id} [active] {scrubbed}"  # in the prompt of every other task
    with closing(TaskStore(path)) as store:  # the next run reads what was written
        assert store.request(store.get(added.id)) == scrubbed
    assert all(KEY.encode() not in p.read_bytes() for p in tmp_path.iterdir())


def test_a_key_in_a_request_stays_out_of_what_a_session_reports():
    async def run():
        session = Session(Config())
        try:
            task = session.tasks.add(f"sign in with {KEY}", activate=True)
            session.tasks.note_for(task.id, f"signed in with {KEY}")  # the planner's own note
            told = session.describe(task)
            assert (told["title"], told["notes"]) == ("sign in with [redacted]", ["signed in with [redacted]"])
            assert KEY not in str(await session.call("tasks"))
            assert KEY not in str(session.tasks.db.execute("SELECT text FROM history").fetchall())

            other = session.tasks.add("read the page")
            session.tasks.note_for(other.id, "on the Basic information page")
            assert session.describe(other)["notes"] == ["on the Basic information page"]  # nothing hidden: as written
        finally:
            await session.close()

    asyncio.run(run())
