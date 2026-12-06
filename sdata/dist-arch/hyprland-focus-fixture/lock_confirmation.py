"""Model one pre-armed lock observation. No desktop access or dispatch."""

from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True)
class Session:
    boot: UUID = field(repr=False)
    uid: int
    seat: str
    login_session: str = field(repr=False)
    compositor_instance: str = field(repr=False)
    compositor_pid: int
    compositor_started: int


@dataclass(frozen=True)
class Receipt:
    request: UUID = field(repr=False)
    outcome: str
    replayed: bool = False


class LockConfirmation:
    """Consume only evidence bound to the exact active session and request."""

    def __init__(self, request: UUID, session: Session, armed: int, deadline: int,
                 initially_locked: bool | None):
        if deadline <= armed:
            raise ValueError("the deadline must follow the observer sync")
        self.request = request
        self.session = session
        self.armed = armed
        self.deadline = deadline
        self.native = {True: "already_locked", False: "waiting", None: "unavailable"}[initially_locked]
        self.receipt = None
        self.dispatch = None
        self.transition = None
        self.prompt = "unobserved"

    def record_dispatch(self, active: Session | None, at: int) -> bool:
        if active != self.session:
            self.session_changed()
        if self.native != "waiting" or self.dispatch is not None or not self.armed < at < self.deadline:
            return False
        self.dispatch = at
        return True

    def record_receipt(self, receipt: Receipt) -> bool:
        if receipt.request != self.request or receipt.replayed or self.receipt is not None:
            return False
        if receipt.outcome not in {"accepted", "locked", "already_locked", "uncertain"}:
            raise ValueError("unknown lock request outcome")
        self.receipt = receipt.outcome
        return True

    def session_changed(self) -> None:
        self.native = "session_changed"
        self.prompt = "unobserved"

    def observe_lock_event(self, observer: Session, active: Session | None, at: int, *, initial: bool) -> bool:
        if initial or observer != self.session or self.native != "waiting":
            return False
        if active != self.session:
            self.session_changed()
            return False
        if self.dispatch is None or not self.dispatch < at < self.deadline:
            return False
        self.native = "locked"
        self.transition = at
        return True

    def observe_prompt(self, request: UUID, active: Session | None, at: int, *, usable: bool) -> bool:
        if request != self.request or self.native == "session_changed" or self.prompt != "unobserved":
            return False
        if active != self.session:
            self.session_changed()
            return False
        earliest = self.transition or self.dispatch
        if self.native == "already_locked":
            earliest = self.armed
        if earliest is None or not earliest < at < self.deadline:
            return False
        self.prompt = "owner_verified_usable" if usable else "owner_observed_unusable"
        return True

    def snapshot(self, now: int) -> dict:
        return {
            "route_outcome": self.receipt,
            "compositor_lock": "timed_out" if self.native == "waiting" and now >= self.deadline else self.native,
            "prompt": self.prompt,
        }
