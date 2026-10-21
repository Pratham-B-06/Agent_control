"""Injectable virtual clock. No wall-clock time ever decides a result (SPEC 4, 12)."""


class VirtualClock:
    def __init__(self, start: int = 0):
        self._t = start

    @property
    def now(self) -> int:
        return self._t

    def set(self, t: int) -> None:
        # Monotonic: the scenario schedule never moves time backward.
        if t < self._t:
            raise ValueError(f"clock cannot go backward: {t} < {self._t}")
        self._t = t

    def reset(self, start: int = 0) -> None:
        self._t = start
