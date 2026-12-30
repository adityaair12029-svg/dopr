"""Resolve typed action targets against current observations.

The resolver is the Python-side half of the grounding layer. It never guesses
an app or window behind an element. It either reports why a target is refused
(``off_screen``, ``stale_table``, ``stale_target``, ``disabled``, ...) or
returns the surviving target with its evidence.
"""

from __future__ import annotations

from typing import Any, Sequence

from .act.mapping import Mapping
from .kernel import (
    Evidence,
    EvidenceKind,
    EvidenceStatus,
    Observation,
    ObservationKind,
    ResolutionStatus,
    TargetKind,
    TargetRef,
    TargetResolution,
    Action,
)


_ELEMENT_IDENTITY_FIELDS = ("role", "title", "label", "placeholder", "help", "id", "x", "y", "w", "h")
_DISABLED_ALLOWED_VERBS = {"el_focus", "el_point"}


class TargetResolver:
    """Resolve an action target from screen and accessibility observations."""

    def resolve(
        self,
        action: Action,
        observations: Sequence[Observation] = (),
    ) -> TargetResolution:
        target = action.target
        screen = next((o for o in observations if o.kind is ObservationKind.SCREEN), None)
        table = next((o for o in observations if o.kind is ObservationKind.ELEMENT_TABLE), None)

        if target.kind is TargetKind.ELEMENT:
            return self._resolve_element(action, target, table)
        if target.kind in (TargetKind.POINT, TargetKind.RECT, TargetKind.PATH):
            return self._resolve_geometry(target, screen)
        if target.kind is TargetKind.OPEN:
            if not target.text or not target.text.strip():
                return self._reject(target, "empty_open_target", "open target has no text")
            return TargetResolution(
                target=target,
                status=ResolutionStatus.RESOLVED,
                evidence=(
                    Evidence(
                        EvidenceKind.TARGET,
                        EvidenceStatus.VERIFIED,
                        "open_target_present",
                        target.text,
                    ),
                ),
            )
        if target.kind is TargetKind.FOCUS:
            return TargetResolution(
                target=target,
                status=ResolutionStatus.RESOLVED,
                evidence=(
                    Evidence(
                        EvidenceKind.TARGET,
                        EvidenceStatus.UNAVAILABLE,
                        "focused_target_resolved_at_execution",
                        "the client resolves the focused control immediately before typing or keys",
                    ),
                ),
            )
        return TargetResolution(target=target, status=ResolutionStatus.RESOLVED)

    def _resolve_geometry(self, target: TargetRef, screen: Observation | None) -> TargetResolution:
        if screen is None:
            return TargetResolution(
                target=target,
                status=ResolutionStatus.RESOLVED,
                evidence=(
                    Evidence(
                        EvidenceKind.PRECONDITION,
                        EvidenceStatus.UNAVAILABLE,
                        "screen_geometry_unavailable",
                        "no screen observation was supplied",
                    ),
                ),
            )
        frame = screen.data
        width = getattr(frame, "width", None)
        height = getattr(frame, "height", None)
        if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
            return TargetResolution(
                target=target,
                status=ResolutionStatus.RESOLVED,
                evidence=(
                    Evidence(
                        EvidenceKind.PRECONDITION,
                        EvidenceStatus.UNAVAILABLE,
                        "screen_geometry_unavailable",
                        "frame has no usable pixel size",
                        screen.seq,
                    ),
                ),
            )

        points = list(target.points)
        if target.kind is TargetKind.RECT and target.rect is not None:
            x, y, w, h = target.rect
            if w <= 0 or h <= 0:
                return self._reject(target, "invalid_rect", "rectangle must have positive width and height")
            points.append((x, y))
        for x, y in points:
            if not (0 <= x < width and 0 <= y < height):
                return self._reject(
                    target,
                    "off_screen",
                    f"point ({x:g},{y:g}) is outside the {width}x{height} frame",
                )

        try:
            mapping = Mapping.for_frame(frame)
        except Exception:
            mapping = None
        mapped: list[str] = []
        if mapping is not None:
            for x, y in points:
                gx, gy = mapping.to_global(x, y)
                mapped.append(f"({x:g},{y:g})->({gx:g},{gy:g})")
        detail = "global " + ", ".join(mapped) if mapped else f"inside {width}x{height}"
        return TargetResolution(
            target=target,
            status=ResolutionStatus.RESOLVED,
            evidence=(
                Evidence(
                    EvidenceKind.PRECONDITION,
                    EvidenceStatus.VERIFIED,
                    "target_in_frame",
                    detail,
                    screen.seq,
                ),
            ),
        )

    def _resolve_element(
        self, action: Action, target: TargetRef, table_obs: Observation | None
    ) -> TargetResolution:
        if target.element_id is None or target.element is None:
            return self._reject(target, "no_element", "element target has no element id or snapshot")
        if target.element.get("enabled") is False and action.verb not in _DISABLED_ALLOWED_VERBS:
            return self._reject(target, "disabled", f"element #{target.element_id} is disabled")

        if table_obs is None:
            return TargetResolution(
                target=target,
                status=ResolutionStatus.RESOLVED,
                evidence=(
                    Evidence(
                        EvidenceKind.TARGET,
                        EvidenceStatus.UNAVAILABLE,
                        "element_table_unavailable",
                        "the client re-reads the element before acting",
                    ),
                ),
            )
        table = table_obs.data
        expected_table = action.payload.get("table")
        current_table = getattr(table, "table", None)
        if expected_table is not None and current_table is not None and expected_table != current_table:
            return self._reject(
                target,
                "stale_table",
                f"action names table {expected_table!r}, current table is {current_table!r}",
            )
        get = getattr(table, "get", None)
        current = get(target.element_id) if callable(get) else None
        if not isinstance(current, dict):
            return self._reject(
                target, "stale_target", f"element #{target.element_id} is not in the current table"
            )
        if current.get("enabled") is False and action.verb not in _DISABLED_ALLOWED_VERBS:
            return self._reject(target, "disabled", f"element #{target.element_id} is disabled")
        mismatched = [
            field
            for field in _ELEMENT_IDENTITY_FIELDS
            if target.element.get(field) != current.get(field)
        ]
        if mismatched:
            return self._reject(
                target,
                "stale_target",
                f"element #{target.element_id} changed since the table was read ({', '.join(mismatched)})",
            )
        return TargetResolution(
            target=target,
            status=ResolutionStatus.RESOLVED,
            evidence=(
                Evidence(
                    EvidenceKind.TARGET,
                    EvidenceStatus.VERIFIED,
                    "element_current",
                    f"#{target.element_id} {current.get('role', 'element')}",
                    table_obs.seq,
                ),
            ),
        )

    @staticmethod
    def _reject(target: TargetRef, reason: str, detail: str) -> TargetResolution:
        return TargetResolution(
            target=target,
            status=ResolutionStatus.REJECTED,
            reason=reason,
            detail=detail,
            evidence=(
                Evidence(
                    EvidenceKind.TARGET,
                    EvidenceStatus.CONTRADICTED,
                    reason,
                    detail,
                ),
            ),
        )
