"""Fixture-only status for an already accepted restart. No I/O or dispatch."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID


@dataclass(frozen=True)
class Host:
    ssh_alias: str
    hostname: str
    machine_id: UUID = field(repr=False)


@dataclass(frozen=True)
class Acceptance:
    host: Host
    request_id: UUID = field(repr=False)
    previous_boot: UUID = field(repr=False)
    at: datetime


@dataclass(frozen=True)
class Observation:
    host: Host
    boot: UUID = field(repr=False)
    at: datetime
    started_at: datetime
    graphical_ready: bool | None = None
    owner_confirmed_picture: bool = False


class RestartStatus:
    """Track milestones from the registered, host-key-verified read path."""

    def __init__(self, acceptance: Acceptance, initial_wait: timedelta):
        if initial_wait <= timedelta(0):
            raise ValueError("the initial wait must be positive")
        self._acceptance = acceptance
        self._initial_wait = initial_wait
        self._last_observed_at = acceptance.at
        self._last_probe = "unobserved"
        self._new_boot = None
        self._boot_started_at = None
        self._first_boot_started_at = None
        self._graphical_ready = False
        self._picture_verified = False

    def reconcile_acceptance(self, acceptance: Acceptance) -> str:
        """A repeated receipt has no effect, including on the wait deadline."""
        if acceptance == self._acceptance:
            return "duplicate_ignored"
        raise ValueError("receipt does not match the tracked restart")

    def observe(self, observation: Observation) -> None:
        if observation.at <= self._last_observed_at:
            return
        self._last_observed_at = observation.at

        if observation.host != self._acceptance.host:
            self._last_probe = "wrong_host"
            return
        if observation.boot == self._acceptance.previous_boot:
            self._last_probe = "old_boot"
            return
        if not self._acceptance.at <= observation.started_at <= observation.at:
            self._last_probe = "inconsistent_boot_time"
            return

        if observation.boot != self._new_boot:
            if self._boot_started_at is not None and observation.started_at <= self._boot_started_at:
                self._last_probe = "stale_boot"
                return
            self._new_boot = observation.boot
            self._boot_started_at = observation.started_at
            if self._first_boot_started_at is None:
                self._first_boot_started_at = observation.started_at
            self._graphical_ready = False
            self._picture_verified = False
        elif observation.started_at != self._boot_started_at:
            self._last_probe = "inconsistent_boot_time"
            return

        self._last_probe = "new_boot"
        if observation.graphical_ready is not None:
            self._graphical_ready = observation.graphical_ready
        if observation.owner_confirmed_picture:
            self._picture_verified = True

    def snapshot(self, now: datetime) -> dict:
        if now < self._last_observed_at:
            raise ValueError("status time precedes the latest evidence")
        first_boot = self._first_boot_started_at
        delay = first_boot - self._acceptance.at if first_boot is not None else None
        return {
            "acceptance": "accepted",
            "new_boot_verified": self._new_boot is not None,
            "graphical_ready": self._graphical_ready,
            "physical_picture_verified": self._picture_verified,
            "initial_wait_elapsed": now - self._acceptance.at >= self._initial_wait,
            "last_probe": self._last_probe,
            "acceptance_to_boot_seconds": delay.total_seconds() if delay is not None else None,
        }
