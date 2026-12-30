"""Typed action, observation, target and evidence kernel.

This module is deliberately dependency-free. `commands.py` builds an `Action`
for every parsed line, and executors/verifiers exchange `Observation` and
`Evidence` values instead of re-deriving target semantics from loose strings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionFamily(str, Enum):
    POINTER = "pointer"
    REGION = "region"
    ELEMENT = "element"
    KEYBOARD = "keyboard"
    TEXT = "text"
    OPEN = "open"
    DIALOG = "dialog"
    TASK = "task"
    WAIT = "wait"
    GUIDE = "guide"
    DRAW = "draw"
    STATE = "state"


class TargetKind(str, Enum):
    NONE = "none"
    POINT = "point"
    RECT = "rect"
    PATH = "path"
    ELEMENT = "element"
    OPEN = "open"
    FOCUS = "focus"


class ObservationKind(str, Enum):
    SCREEN = "screen"
    ELEMENT_TABLE = "element_table"
    WINDOW_LIST = "window_list"
    PIXEL = "pixel"
    APP_STATE = "app_state"


class ResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    REJECTED = "rejected"


class EvidenceKind(str, Enum):
    TARGET = "target"
    PRECONDITION = "precondition"
    EXECUTION = "execution"
    EFFECT = "effect"


class EvidenceStatus(str, Enum):
    VERIFIED = "verified"
    CONTRADICTED = "contradicted"
    UNAVAILABLE = "unavailable"


_POINTER_VERBS = {"move", "click", "double", "drag", "scroll"}
_REGION_VERBS = {"inspect", "copy"}
_ELEMENT_VERBS = {"el_press", "el_type", "el_focus", "el_point", "el_named"}
_KEYBOARD_VERBS = {"press", "hold", "release"}
_TEXT_VERBS = {"type"}
_DIALOG_VERBS = {"say", "done", "note"}
_TASK_VERBS = {"task"}
_WAIT_VERBS = {"wait"}
_GUIDE_VERBS = {"point", "point_at"}


@dataclass(frozen=True)
class TargetRef:
    """The object an action is aimed at, in the action's coordinate space."""

    kind: TargetKind = TargetKind.NONE
    points: tuple[tuple[float, float], ...] = ()
    rect: tuple[float, float, float, float] | None = None
    element_id: int | None = None
    element: dict[str, Any] | None = None
    text: str | None = None
    label: str | None = None

    @property
    def point(self) -> tuple[float, float] | None:
        return self.points[0] if self.points else None

    def describe(self) -> str:
        if self.kind is TargetKind.POINT and self.point is not None:
            return f"point({self.point[0]:g},{self.point[1]:g})"
        if self.kind is TargetKind.PATH:
            return "path(" + "->".join(f"{x:g},{y:g}" for x, y in self.points) + ")"
        if self.kind is TargetKind.RECT and self.rect is not None:
            x, y, w, h = self.rect
            return f"rect({x:g},{y:g},{w:g},{h:g})"
        if self.kind is TargetKind.ELEMENT:
            return f"element(#{self.element_id})"
        if self.kind is TargetKind.OPEN:
            return f"open({self.text!r})"
        if self.kind is TargetKind.FOCUS:
            return "focused-target"
        return "none"


@dataclass(frozen=True)
class Action:
    verb: str
    raw: str
    index: int = 0
    family: ActionFamily = ActionFamily.STATE
    target: TargetRef = field(default_factory=TargetRef)
    payload: dict[str, Any] = field(default_factory=dict)
    mutating: bool = False
    source: str | None = None
    comment: str | None = None

    @classmethod
    def from_parts(
        cls,
        verb: str,
        args: dict[str, Any],
        raw: str,
        index: int = 0,
        *,
        mutating: bool = False,
        source: str | None = None,
        comment: str | None = None,
    ) -> "Action":
        target = _target_from(verb, args)
        family = _family_from(verb, target)
        return cls(
            verb=verb,
            raw=raw,
            index=index,
            family=family,
            target=target,
            payload=dict(args),
            mutating=mutating,
            source=source,
            comment=comment,
        )


def _target_from(verb: str, args: dict[str, Any]) -> TargetRef:
    element = args.get("element")
    if isinstance(element, dict) and "el" in args:
        element_id = args.get("el")
        return TargetRef(
            kind=TargetKind.ELEMENT,
            element_id=element_id if isinstance(element_id, int) else None,
            element=element,
            label=args.get("label") if isinstance(args.get("label"), str) else None,
        )
    if verb == "open":
        text = args.get("text")
        return TargetRef(kind=TargetKind.OPEN, text=text if isinstance(text, str) else None)
    if all(k in args for k in ("x", "y", "w", "h")):
        return TargetRef(
            kind=TargetKind.RECT,
            rect=(float(args["x"]), float(args["y"]), float(args["w"]), float(args["h"])),
        )
    if all(k in args for k in ("x1", "y1", "x2", "y2")):
        return TargetRef(
            kind=TargetKind.PATH,
            points=(
                (float(args["x1"]), float(args["y1"])),
                (float(args["x2"]), float(args["y2"])),
            ),
        )
    if "x" in args and "y" in args:
        return TargetRef(
            kind=TargetKind.POINT,
            points=((float(args["x"]), float(args["y"])),),
            label=args.get("label") if isinstance(args.get("label"), str) else None,
        )
    if verb in _KEYBOARD_VERBS or verb in _TEXT_VERBS:
        return TargetRef(kind=TargetKind.FOCUS)
    return TargetRef()


def _family_from(verb: str, target: TargetRef) -> ActionFamily:
    if target.kind is TargetKind.ELEMENT or verb in _ELEMENT_VERBS:
        return ActionFamily.ELEMENT
    if verb in _REGION_VERBS:
        return ActionFamily.REGION
    if verb in _POINTER_VERBS:
        return ActionFamily.POINTER
    if verb in _KEYBOARD_VERBS:
        return ActionFamily.KEYBOARD
    if verb in _TEXT_VERBS:
        return ActionFamily.TEXT
    if verb == "open":
        return ActionFamily.OPEN
    if verb in _DIALOG_VERBS:
        return ActionFamily.DIALOG
    if verb in _TASK_VERBS:
        return ActionFamily.TASK
    if verb in _WAIT_VERBS:
        return ActionFamily.WAIT
    if verb in _GUIDE_VERBS:
        return ActionFamily.GUIDE
    if target.kind in (TargetKind.POINT, TargetKind.RECT, TargetKind.PATH):
        return ActionFamily.DRAW
    return ActionFamily.STATE


@dataclass(frozen=True)
class Observation:
    """One piece of observed state, with provenance for evidence references."""

    kind: ObservationKind
    seq: int = 0
    t: float = 0.0
    data: Any = field(default=None, compare=False, repr=False)

    @classmethod
    def screen(cls, frame: Any) -> "Observation":
        return cls(
            kind=ObservationKind.SCREEN,
            seq=int(getattr(frame, "seq", 0) or 0),
            t=float(getattr(frame, "t", 0.0) or 0.0),
            data=frame,
        )

    @classmethod
    def element_table(cls, table: Any) -> "Observation":
        return cls(
            kind=ObservationKind.ELEMENT_TABLE,
            seq=int(getattr(table, "frame_seq", 0) or 0),
            t=float(getattr(table, "t", 0.0) or 0.0),
            data=table,
        )

    @classmethod
    def app_state(cls, data: Any, *, seq: int = 0, t: float = 0.0) -> "Observation":
        return cls(ObservationKind.APP_STATE, seq=seq, t=t, data=data)


@dataclass(frozen=True)
class Evidence:
    kind: EvidenceKind
    status: EvidenceStatus
    claim: str
    detail: str = ""
    observation_seq: int | None = None

    def describe(self) -> str:
        suffix = f" (seq {self.observation_seq})" if self.observation_seq is not None else ""
        return f"{self.status.value} {self.kind.value}: {self.claim}{suffix}" + (
            f" - {self.detail}" if self.detail else ""
        )


@dataclass(frozen=True)
class TargetResolution:
    target: TargetRef
    status: ResolutionStatus
    evidence: tuple[Evidence, ...] = ()
    reason: str | None = None
    detail: str = ""

    @property
    def rejected(self) -> bool:
        return self.status is ResolutionStatus.REJECTED

    @property
    def resolved(self) -> bool:
        return self.status is ResolutionStatus.RESOLVED


@dataclass
class EvidenceLedger:
    """Ordered evidence collected for an action turn."""

    entries: list[Evidence] = field(default_factory=list)

    def record(self, evidence: Evidence) -> None:
        self.entries.append(evidence)

    def extend(self, evidence: tuple[Evidence, ...] | list[Evidence]) -> None:
        self.entries.extend(evidence)

    def contradicted(self) -> list[Evidence]:
        return [e for e in self.entries if e.status is EvidenceStatus.CONTRADICTED]

    def unavailable(self) -> list[Evidence]:
        return [e for e in self.entries if e.status is EvidenceStatus.UNAVAILABLE]

    def verified(self) -> list[Evidence]:
        return [e for e in self.entries if e.status is EvidenceStatus.VERIFIED]
