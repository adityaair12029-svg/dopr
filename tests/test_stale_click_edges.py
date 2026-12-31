"""The edges of the stale-click check (`stale` in server/dispatch.py): the
exact age limit, both ends of a drag, and the margin around the target."""

from io import BytesIO

import pytest
from PIL import Image

from freefall.commands import parse_line
from freefall.server.dispatch import stale
from freefall.types import Frame

SIZE = (200, 200)
OLD_S = 2.0  # past the age at which pixels are compared


def frame(box=None):
    """A white screen, or one with a black box (left, top, right, bottom) on it."""
    img = Image.new("RGB", SIZE, "white")
    if box:
        img.paste("black", box)
    buf = BytesIO()
    img.save(buf, "PNG")  # lossless: a JPEG would spread the change past the box
    return Frame(buf.getvalue(), *SIZE, 0.0)


def button(x, y):
    """Something the size of a small button, centred on x, y."""
    return (x - 8, y - 8, x + 9, y + 9)


def is_stale(line, box, age=OLD_S):
    return stale(parse_line(line), frame(), frame(box), age)


@pytest.mark.parametrize("age,want", [(1.499, False), (1.5, False), (1.5005, True), (1.502, True)])
def test_a_changed_target_is_trusted_up_to_the_age_limit(age, want):
    assert is_stale("click 100 100", button(100, 100), age) is want


@pytest.mark.parametrize("line", ["drag 60 60 140 120", "drag 140 120 60 60"], ids=["down-right", "up-left"])
@pytest.mark.parametrize("at", [(60, 60), (140, 120), (100, 90)], ids=["one-end", "other-end", "between"])
def test_a_change_at_either_end_of_a_drag_or_between_is_stale(line, at):
    assert is_stale(line, button(*at))


@pytest.mark.parametrize("box", [(149, 60, 180, 120), (60, 129, 140, 160)], ids=["right", "below"])
def test_a_change_past_the_ends_of_a_drag_is_not_stale(box):
    assert not is_stale("drag 60 60 140 120", box)


@pytest.mark.parametrize("dx,dy", [(-1, 0), (1, 0), (0, -1), (0, 1)], ids=["left", "right", "above", "below"])
def test_the_margin_is_eight_pixels_on_every_side(dx, dy):
    def pixel(d):
        x, y = 100 + d * dx, 100 + d * dy
        return (x, y, x + 1, y + 1)

    assert is_stale("click 100 100", pixel(8))
    assert not is_stale("click 100 100", pixel(9))
