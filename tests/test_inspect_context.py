"""Keep the planner's zooms and accessibility hints tied to the same region."""

import asyncio

import pytest

from freefall.providers.base import ProviderError
from freefall.commands import parse_line
from freefall.types import DisplayGeometry, Frame

from test_guide import guide_brain
from test_server import frame
from brain_host import as_brain_host


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    # The gates here (guide_brain) name macOS: the brain reads key names like a Mac
    # on every runner (tests/conftest.py).
    as_brain_host(monkeypatch, "macos")


def frame_jpeg(color):
    return frame(color=color)[13:]


@pytest.mark.parametrize("screens", [1, 2, 3])
def test_inspect_numbers_crops_after_the_actual_screen_frames(screens):
    brain, _ = guide_brain(["inspect 96 64 80 70\ninspect 4 5 10 8\n", 'say "OK"\n'])
    brain.cfg.frames_per_turn = 3
    frame = brain.ring.newest()
    # Different screenshots: byte-identical neighbours are sent once (test_distinct_frames.py).
    for i, color in zip(range(1, screens), ["gray", "silver"]):
        brain.ring.push(Frame(frame_jpeg(color), frame.width, frame.height, 0.1 + i))
    asyncio.run(brain.run("Explain the fields"))

    call = brain.provider.calls[1]
    context = call["messages"][1].content
    assert call["images"] == screens + 2
    assert f"image {screens} for screen coordinates" in context
    assert f"Image {screens + 1} shows inspect (96, 64, 128, 96)" in context
    assert f"Image {screens + 2} shows inspect (4, 5, 14, 13)" in context


@pytest.mark.parametrize(
    ("region", "center"),
    [
        ("96 64 80 70", (112, 80)),  # clipped right and bottom
        ("-8 -4 20 14", (6, 5)),  # clipped left and top
        ("4 5 1 1", (4.5, 5.5)),  # one pixel
    ],
)
def test_inspect_queries_the_center_of_the_visible_pixels(region, center):
    brain, _ = guide_brain([f"inspect {region}\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(1, -300, -50, 256, 192)
    seen = []
    brain.ax_chain = lambda x, y: seen.append((x, y)) or []
    asyncio.run(brain.run("Explain the field"))
    assert seen == [(-300 + 2 * center[0], -50 + 2 * center[1])]
    assert brain.provider.calls[1]["images"] == 2


@pytest.mark.parametrize("repeat", ["inspect 96 64 80 70", "inspect 96 64 32 32"])
def test_inspect_sends_each_visible_region_once_per_request(repeat):
    first = "inspect 96 64 80 70"
    other = "inspect 4 5 32 32"
    brain, recorder = guide_brain([f"{first}\n{other}\n{repeat}\n", f"{first}\n", 'say "OK"\n'])
    try:
        result = asyncio.run(brain.run("Explain the fields"))
        assert result.status == "done"
        assert recorder.seen[:3] == [first, other, repeat]
        calls = brain.provider.calls
        assert [call["images"] for call in calls] == [1, 3, 2]
        context = calls[1]["messages"][1].content
        assert context.count("shows inspect") == 2
        assert "Image 2 shows inspect (96, 64, 128, 96)" in context
        assert "Image 3 shows inspect (4, 5, 36, 37)" in context
        assert "Image 2 shows inspect (96, 64, 128, 96)" in calls[2]["messages"][1].content
    finally:
        brain.tasks.close()


def test_inspect_keeps_the_same_bounds_on_a_different_frame():
    brain, _ = guide_brain([])
    try:
        first = brain.ring.newest()
        second = Frame(frame(color="black")[13:], first.width, first.height, first.t)
        cmd = parse_line("inspect 4 5 10 8")
        brain._inspect(cmd, first)
        brain._inspect(cmd, second)
        assert len(brain.extra_images) == 2
        assert brain.extra_images[0].jpeg != brain.extra_images[1].jpeg
    finally:
        brain.tasks.close()


def test_inspect_deduplicates_each_region_on_its_own_source_frame():
    brain, _ = guide_brain([])
    try:
        first = brain.ring.newest()
        second = Frame(frame(color="black")[13:], first.width, first.height, first.t)
        a = parse_line("inspect 4 5 10 8")
        b = parse_line("inspect 40 20 30 22")
        brain._inspect(a, first)
        brain._inspect(b, second)
        brain._inspect(a, second)
        assert len(brain.extra_images) == 3
        brain._inspect(a, first)
        brain._inspect(b, second)
        assert len(brain.extra_images) == 3
        old, other, new = brain.extra_images
        assert old.label == new.label != other.label
        assert old.jpeg != new.jpeg
    finally:
        brain.tasks.close()


def test_outside_inspect_does_not_report_an_unrelated_edge_control():
    brain, _ = guide_brain(["inspect 180 120 20 10\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(1, 0, 0, 128, 96)
    seen = []
    brain.ax_chain = lambda x, y: seen.append((x, y)) or []
    asyncio.run(brain.run("Explain the field"))
    assert not seen
    call = brain.provider.calls[1]
    assert call["images"] == 1
    assert "outside the screenshot" in call["messages"][1].content


@pytest.mark.parametrize("change_on_call", [None, 1, 2], ids=["same-frame", "during-inspect", "during-error"])
def test_unreadable_reply_retries_with_zooms_only_on_the_same_frame(change_on_call):
    brain, _ = guide_brain([])
    brain.cfg.frames_per_turn = 2
    first = brain.ring.newest()
    brain.ring.push(Frame(frame(color="gray")[13:], first.width, first.height, first.t + 1))
    requests = []

    async def stream(messages, *, images, **kwargs):
        requests.append((list(images), messages[-1].content))
        if len(requests) == change_on_call:
            # A fresh frame can have the same timestamp as the one it replaces.
            old = brain.ring.newest()
            brain.ring.push(Frame(frame(color="black")[13:], old.width, old.height, old.t))
        if len(requests) == 1:
            yield "inspect 96 64 80 70\ninspect 4 5 10 8\n"
        elif len(requests) == 2:
            raise ProviderError("ollama error: tool call parsing failed")
        else:
            yield 'say "OK"\n'

    brain.provider.stream = stream
    result = asyncio.run(brain.run("Explain the fields"))
    assert result.status == "done" and result.turns == 2
    assert len(requests) == 3
    original, _ = requests[1]
    retried, context = requests[2]
    assert len(original) == 4
    assert "could not be read by the model server" in context
    if change_on_call is not None:
        assert retried == brain.ring.latest(2)
        assert "shows inspect" not in context
    else:
        assert retried == original
        assert context.count("Image 3 shows inspect (96, 64, 128, 96)") == 1
        assert context.count("Image 4 shows inspect (4, 5, 14, 13)") == 1
