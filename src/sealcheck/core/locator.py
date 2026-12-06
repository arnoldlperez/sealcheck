"""Physical location of a capture's envelope (FR-21, CH-12, report §7.3).

Envelopes go into the outbound tray in capture order and are banded in bundles of 25. Bundle
membership is recorded at banding, so a location stays right when an envelope is removed later.
Position counts from the first envelope placed (the bottom of a stacked bundle).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

BUNDLE_SIZE = 25


@dataclass(frozen=True)
class TrayEnvelope:
    """One capture's envelope. `bundle_no` is None until its bundle is banded."""

    capture_no: int
    bundle_no: int | None = None
    set_aside: bool = False
    opened: bool = False

    @property
    def in_tray(self) -> bool:
        return not (self.set_aside or self.opened)


@dataclass(frozen=True)
class Location:
    """Where to find an envelope. `place` is bundle, open bundle, set-aside tray, or opened."""

    place: str
    bundle_no: int | None = None
    position: int | None = None

    def describe(self) -> str:
        if self.place == "bundle":
            return f"bundle {self.bundle_no}, envelope {self.position}"
        if self.place == "open bundle":
            return f"unbanded envelopes, envelope {self.position}"
        return self.place


def locate(capture_no: int, envelopes: Sequence[TrayEnvelope]) -> Location:
    """Locate one capture among the batch's envelopes (given in capture order)."""
    target = next((e for e in envelopes if e.capture_no == capture_no), None)
    if target is None:
        raise KeyError(f"no envelope for capture {capture_no}")
    if target.opened:
        return Location("opened")
    if target.set_aside:
        return Location("set-aside tray")
    same_bundle = [e for e in envelopes if e.in_tray and e.bundle_no == target.bundle_no]
    position = [e.capture_no for e in same_bundle].index(capture_no) + 1
    if target.bundle_no is None:
        return Location("open bundle", None, position)
    return Location("bundle", target.bundle_no, position)


def due_for_banding(envelopes: Sequence[TrayEnvelope]) -> list[int]:
    """The unbanded captures in the tray, once there are BUNDLE_SIZE of them; else empty."""
    unbanded = [e.capture_no for e in envelopes if e.in_tray and e.bundle_no is None]
    return unbanded[:BUNDLE_SIZE] if len(unbanded) >= BUNDLE_SIZE else []
