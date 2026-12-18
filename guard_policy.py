"""Pure decision logic for PrivacyGuard.

The policy is deliberately simple and easy to unit-test:

* exactly one person  -> lower the cover (after it has been stable briefly)
* zero people         -> raise the cover immediately
* two or more people  -> raise the cover immediately
* camera/detector error -> treat as unknown and keep the cover raised
"""

from __future__ import annotations

from dataclasses import dataclass

SHOW = "show"
HIDE = "hide"


@dataclass(frozen=True)
class PolicyDecision:
    action: str  # SHOW or HIDE
    reason: str


class GuardPolicy:
    """State machine translating person-count observations into cover actions."""

    def __init__(self, restore_stable_seconds: float = 0.6, cover_on_unknown: bool = True) -> None:
        self.restore_stable_seconds = max(0.0, float(restore_stable_seconds))
        self.cover_on_unknown = bool(cover_on_unknown)
        self.covering = False
        self.reason = ""
        self.last_count: int | None = None
        self.single_since: float | None = None

    def start(self, now: float) -> PolicyDecision | None:
        """Initial decision, made before the first camera frame arrives."""
        if self.cover_on_unknown and not self.covering:
            self.covering = True
            self.reason = "unknown"
            return PolicyDecision(SHOW, self.reason)
        return None

    def update(self, now: float, count: int | None, error: str | None = None) -> PolicyDecision | None:
        """Consume one observation. Returns SHOW/HIDE only on a state transition."""
        if error is not None or count is None:
            self.last_count = None
            self.single_since = None
            if not self.covering:
                self.covering = True
                self.reason = "camera_error"
                return PolicyDecision(SHOW, self.reason)
            self.reason = "camera_error"
            return None

        count = int(count)
        self.last_count = count

        if count != 1:
            # Privacy-first: no confirmation, no debounce. Cover at once.
            self.single_since = None
            self.reason = f"people:{count}"
            if not self.covering:
                self.covering = True
                return PolicyDecision(SHOW, self.reason)
            return None

        # Exactly one person.
        if not self.covering:
            self.single_since = None
            return None

        if self.single_since is None:
            self.single_since = now
        if now - self.single_since >= self.restore_stable_seconds:
            self.covering = False
            self.reason = ""
            self.single_since = None
            return PolicyDecision(HIDE, "single_confirmed")
        return None
