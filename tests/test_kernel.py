"""Typed command targets and executor evidence."""

import asyncio
from dataclasses import replace

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.commands import Command, parse_line
from freefall.clock import SessionClock
from freefall.kernel import (
    Action,
    ActionFamily,
    Evidence,
    EvidenceKind,
    EvidenceLedger,
    EvidenceStatus,
    Observation,
    ResolutionStatus,
    TargetKind,
)
from freefall.targeting import TargetResolver
from freefall.types import DisplayGeometry, Frame


class FakeTable:
    def __init__(self, elements, *, table="table-1", seq=1, t=1.0):
        self.elements = elements
        self.table = table
        self.frame_seq = seq
        self.t = t

    def get(self, n):
        return self.elements.get(n)


ELEMENT = {
    "role": "AXButton",
    "title": "Save",
    "x": 10,
    "y": 20,
    "w": 40,
    "h": 20,
    "enabled": True,
}


def frame(width=1280, height=831, seq=1, t=2.0):
    return Frame(b"", width, height, t, seq=seq, display=DisplayGeometry(1, 0, 0, 1512, 982))


def test_parsed_commands_carry_typed_targets():
    click = parse_line("click 10 20")
    assert isinstance(click, Command) and isinstance(click.action, Action)
    assert click.action.family is ActionFamily.POINTER
    assert click.action.target.kind is TargetKind.POINT
    assert click.action.target.point == (10.0, 20.0)
    assert click.action.mutating

    drag = parse_line("drag 1 2 3 4")
    assert drag.action.target.kind is TargetKind.PATH
    assert drag.action.target.points == ((1.0, 2.0), (3.0, 4.0))

    inspect = parse_line("inspect 1 2 30 40")
    assert inspect.action.family is ActionFamily.REGION
    assert inspect.action.target.kind is TargetKind.RECT
    assert inspect.action.target.rect == (1.0, 2.0, 30.0, 40.0)

    typed = parse_line('type "hello"')
    assert typed.action.family is ActionFamily.TEXT
    assert typed.action.target.kind is TargetKind.FOCUS
    assert typed.action.payload["text"] == "hello"
    assert typed.action.mutating

    opened = parse_line('open "Safari"')
    assert opened.action.family is ActionFamily.OPEN
    assert opened.action.target.kind is TargetKind.OPEN
    assert opened.action.target.text == "Safari"

    said = parse_line('say "hi"')
    assert said.action.family is ActionFamily.DIALOG
    assert said.action.target.kind is TargetKind.NONE
    assert not said.action.mutating


def test_replacement_rebuilds_the_typed_action():
    cmd = parse_line("click 10 10", width=1280, height=800)
    assert isinstance(cmd, Command)
    moved = replace(cmd, args={**cmd.args, "x": 55, "y": 66})
    assert moved.action.target.point == (55.0, 66.0)


def test_element_command_gets_element_target_and_resolves_against_table():
    table = FakeTable({1: dict(ELEMENT)})
    cmd = parse_line("press #1", elements=table)
    assert isinstance(cmd, Command)
    assert cmd.action.family is ActionFamily.ELEMENT
    assert cmd.action.target.kind is TargetKind.ELEMENT
    assert cmd.action.target.element_id == 1
    assert cmd.action.target.element == ELEMENT

    resolution = TargetResolver().resolve(cmd.action, [Observation.element_table(table)])
    assert resolution.status is ResolutionStatus.RESOLVED
    assert resolution.evidence[0].status is EvidenceStatus.VERIFIED
    assert resolution.evidence[0].claim == "element_current"


def test_resolver_rejects_stale_table_and_stale_element():
    table = FakeTable({1: dict(ELEMENT)}, table="table-1")
    cmd = parse_line("press #1", elements=table)
    assert isinstance(cmd, Command)
    resolver = TargetResolver()

    other = FakeTable({1: dict(ELEMENT)}, table="table-2")
    stale_table = resolver.resolve(cmd.action, [Observation.element_table(other)])
    assert stale_table.status is ResolutionStatus.REJECTED
    assert stale_table.reason == "stale_table"

    changed = dict(ELEMENT, title="Delete")
    current = FakeTable({1: changed}, table="table-1")
    stale_target = resolver.resolve(cmd.action, [Observation.element_table(current)])
    assert stale_target.status is ResolutionStatus.REJECTED
    assert stale_target.reason == "stale_target"
    assert "title" in stale_target.detail


def test_resolver_rejects_disabled_element():
    action = Action.from_parts(
        "el_press",
        {"el": 1, "element": dict(ELEMENT, enabled=False), "table": "t"},
        "press #1",
        mutating=True,
    )
    resolution = TargetResolver().resolve(action, [])
    assert resolution.status is ResolutionStatus.REJECTED
    assert resolution.reason == "disabled"


def test_disabled_element_is_allowed_for_focus_and_point():
    table = FakeTable({1: dict(ELEMENT, enabled=False)})
    resolver = TargetResolver()
    for line in ("focus #1", "point #1"):
        cmd = parse_line(line, elements=table)
        assert isinstance(cmd, Command)
        resolution = resolver.resolve(cmd.action, [Observation.element_table(table)])
        assert resolution.status is ResolutionStatus.RESOLVED, line
        assert resolution.evidence[0].status is EvidenceStatus.VERIFIED


def test_resolver_detects_a_new_identity_field():
    before = {k: v for k, v in ELEMENT.items() if k != "title"}
    action = Action.from_parts(
        "el_press",
        {"el": 1, "element": dict(before), "table": "table-1"},
        "press #1",
        mutating=True,
    )
    table = FakeTable({1: dict(before, title="Delete")}, table="table-1")
    resolution = TargetResolver().resolve(action, [Observation.element_table(table)])
    assert resolution.status is ResolutionStatus.REJECTED
    assert resolution.reason == "stale_target"
    assert "title" in resolution.detail


def test_resolver_maps_valid_frame_point_and_rejects_off_screen():
    resolver = TargetResolver()
    screen = Observation.screen(frame(100, 80))
    ok = resolver.resolve(parse_line("click 10 20").action, [screen])
    assert ok.status is ResolutionStatus.RESOLVED
    assert ok.evidence[0].status is EvidenceStatus.VERIFIED
    assert "global" in ok.evidence[0].detail

    outside = resolver.resolve(parse_line("click 150 10").action, [screen])
    assert outside.status is ResolutionStatus.REJECTED
    assert outside.reason == "off_screen"
    assert outside.evidence[0].status is EvidenceStatus.CONTRADICTED


def test_observations_preserve_frame_and_table_metadata():
    screen = Observation.screen(frame(320, 200, seq=7, t=3.5))
    assert screen.kind.value == "screen" and screen.seq == 7 and screen.t == 3.5
    table = FakeTable({}, seq=9, t=4.5)
    observed = Observation.element_table(table)
    assert observed.kind.value == "element_table" and observed.seq == 9 and observed.t == 4.5


def test_evidence_ledger_groups_by_status():
    ledger = EvidenceLedger()
    ledger.record(Evidence(EvidenceKind.TARGET, EvidenceStatus.VERIFIED, "ok"))
    ledger.extend(
        [
            Evidence(EvidenceKind.PRECONDITION, EvidenceStatus.CONTRADICTED, "bad"),
            Evidence(EvidenceKind.EFFECT, EvidenceStatus.UNAVAILABLE, "unknown"),
        ]
    )
    assert len(ledger.verified()) == 1
    assert len(ledger.contradicted()) == 1
    assert len(ledger.unavailable()) == 1


def test_executor_records_resolution_and_rejects_off_screen():
    async def go():
        backend = DryRunBackend()
        executor = Executor(backend, SessionClock())
        cmd = parse_line("click 10 10")
        assert isinstance(cmd, Command)
        result = await executor.execute(cmd, frame(1280, 831))
        assert result.error is None
        assert result.action is cmd.action
        assert result.target is cmd.action.target
        assert result.resolution is not None and result.resolution.resolved
        assert any(e.claim == "target_in_frame" for e in result.evidence)
        assert result.evidence[-1].claim == "events_planned"
        assert len(backend.posted) == 3

        outside = parse_line("click 150 10")
        assert isinstance(outside, Command)
        rejected = await executor.execute(outside, frame(100, 80))
        assert rejected.error is not None and rejected.error.startswith("off_screen")
        assert rejected.resolution is not None and rejected.resolution.rejected
        assert rejected.events == []

    asyncio.run(go())
