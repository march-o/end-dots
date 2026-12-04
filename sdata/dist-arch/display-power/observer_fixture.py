"""Pure fixture reducer for enabled-output power cycles. No compositor or keyboard access."""
from dataclasses import dataclass


@dataclass(frozen=True)
class CycleEvent:
    kind: str
    cycle: int


class OutputPowerObserver:
    def __init__(self):
        self._generation = 0
        self._outputs = frozenset()
        self._off = set()
        self._last_cycle = 0
        self._cycle = None
        self._confirmed = False

    def topology(self, generation: int, outputs: list[str], *, complete: bool) -> CycleEvent | None:
        """Accept a newer topology and cancel the previous pending or confirmed cycle."""
        if generation <= self._generation:
            return None
        ended = self.cancel(self._generation)
        self._generation = generation
        names = frozenset(outputs)
        if complete and names and len(names) == len(outputs) and "" not in names:
            self._outputs = names
            self._last_cycle += 1
            self._cycle = self._last_cycle
        return ended

    def mode(self, generation: int, output: str, mode: str) -> CycleEvent | None:
        """Consume ordered observations from one topology generation."""
        if generation != self._generation or self._cycle is None:
            return None
        if output not in self._outputs or mode not in ("on", "off"):
            return self.cancel(generation)
        if mode == "on":
            if self._confirmed:
                return self.cancel(generation)
            self._off.discard(output)
            return None
        self._off.add(output)
        if not self._confirmed and self._off == self._outputs:
            self._confirmed = True
            return CycleEvent("confirmed_off", self._cycle)
        return None

    def cancel(self, generation: int) -> CycleEvent | None:
        """Invalidate a generation on observer loss or a first ON after confirmation."""
        if generation != self._generation or self._cycle is None:
            return None
        ended = CycleEvent("wake_or_cancel", self._cycle)
        self._outputs = frozenset()
        self._cycle = None
        self._confirmed = False
        self._off.clear()
        return ended
