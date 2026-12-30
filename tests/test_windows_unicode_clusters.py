"""Offline tests for multi-codepoint grapheme cluster dispatch on Windows."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from freefall.act.events import OSEvent
from freefall.act.windows import KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, WindowsBackend


class _FakeWindowsBackend(WindowsBackend):
    def __init__(self) -> None:
        self._user32 = SimpleNamespace()
        self.dispatched: list[list[tuple[int, int]]] = []

    def _dispatch(self, inputs) -> None:
        batch = [(inp.ki.wScan, inp.ki.dwFlags) for inp in inputs]
        self.dispatched.append(batch)


@pytest.mark.parametrize(
    ("text", "expected_calls"),
    [
        ("\U0001F600", 1),
        ("\U0001F468\u200D\U0001F4BB", 1),
        ("\U0001F1EF\U0001F1F4", 1),
        ("\U0001F44D\U0001F3FD", 1),
        ("e\u0301", 1),
    ],
)
def test_grapheme_cluster_dispatched_in_single_sendinput_call(
    text: str, expected_calls: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("freefall.act.windows.time.sleep", lambda _: None)
    backend = _FakeWindowsBackend()

    backend.post(OSEvent("unicode", text=text))

    assert len(backend.dispatched) == expected_calls
    expected_units = [
        int.from_bytes(text.encode("utf-16-le")[i : i + 2], "little")
        for i in range(0, len(text.encode("utf-16-le")), 2)
    ]
    expected_records = []
    for unit in expected_units:
        expected_records.append((unit, KEYEVENTF_UNICODE))
        expected_records.append((unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    assert backend.dispatched[0] == expected_records
