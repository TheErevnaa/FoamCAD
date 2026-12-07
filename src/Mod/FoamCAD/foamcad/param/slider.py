# SPDX-License-Identifier: LGPL-2.1-or-later
"""Slider arithmetic for ranged parameters (PLAN-028 B1). Pure: no document, no Qt.

A slider over Minimum..Maximum stops on round values: the step is the coarsest 1, 2 or 5 x 10^n that still gives
at least `POSITIONS` positions, the inner stops are whole multiples of it, and the two ends are exactly Minimum and
Maximum (they need not be multiples of the step). An integer parameter gets a spin box instead (step 1), and a
parameter without a usable range, driven by a formula, or not numeric gets no slider and a reason saying why.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

#: The least number of positions a slider gives between its two ends (both ends included).
POSITIONS = 200

#: Range preview: how many steps from Minimum to Maximum when none is given (N steps = N + 1 frames).
PREVIEW_STEPS = 10

_EPS = 1e-9


def round_step(span: float, positions: int = POSITIONS) -> float:
    """The coarsest 1, 2 or 5 x 10^n with ``span / step >= positions``. ``span`` must be > 0."""
    if not (span > 0 and math.isfinite(span)):
        raise ValueError(f"a slider needs a positive, finite span; got {span!r}")
    if positions < 1:
        raise ValueError(f"positions must be at least 1; got {positions!r}")
    limit = span / positions  # the step may not be coarser than this
    exponent = math.floor(math.log10(limit))
    # log10 can land one decade off near an exact power of ten: look at the neighbours too
    fits = [_nice(m, e) for e in (exponent - 1, exponent, exponent + 1) for m in (1, 2, 5)
            if _nice(m, e) <= limit * (1 + _EPS)]
    return max(fits)


def _nice(mantissa: int, exponent: int) -> float:
    """mantissa x 10^exponent without the binary noise of 0.1 * 3."""
    return float(f"{mantissa}e{exponent}")


@dataclass(frozen=True)
class SliderScale:
    """Positions 0..count-1 of a slider over [minimum, maximum]: 0 is Minimum, count-1 is Maximum, the ones between
    are the round multiples of `step` strictly inside the range."""

    minimum: float
    maximum: float
    step: float
    first: int  # the multiple of `step` at position 1
    inner: int  # how many round positions lie strictly between the ends

    @property
    def count(self) -> int:
        return self.inner + 2

    @property
    def decimals(self) -> int:
        """Decimal places that show every position exactly (the ends may need more; see `text`)."""
        return max(0, -int(math.floor(math.log10(self.step) + _EPS)))

    def value_at(self, index: int) -> float:
        index = int(index)
        if index <= 0:
            return self.minimum
        if index >= self.count - 1:
            return self.maximum
        return round((self.first + index - 1) * self.step, self.decimals)

    def index_of(self, value: float) -> int:
        """The position nearest `value` (clamped to the ends)."""
        value = float(value)
        if value <= self.minimum:
            return 0
        if value >= self.maximum:
            return self.count - 1
        guess = round(value / self.step) - self.first + 1
        near = {0, self.count - 1} | {i for i in (guess - 1, guess, guess + 1) if 0 < i < self.count - 1}
        return min(near, key=lambda i: (abs(self.value_at(i) - value), i))


def slider_scale(minimum: float, maximum: float, positions: int = POSITIONS) -> SliderScale:
    """The `SliderScale` over [minimum, maximum] (minimum < maximum, both finite)."""
    minimum, maximum = float(minimum), float(maximum)
    if not (math.isfinite(minimum) and math.isfinite(maximum)) or not minimum < maximum:
        raise ValueError(f"a slider needs Minimum < Maximum, both finite; got {minimum!r} .. {maximum!r}")
    step = round_step(maximum - minimum, positions)
    first = math.floor(minimum / step + _EPS) + 1  # the first multiple strictly above Minimum
    last = math.ceil(maximum / step - _EPS) - 1    # the last one strictly below Maximum
    return SliderScale(minimum, maximum, step, first, max(0, last - first + 1))


def preview_values(minimum: float, maximum: float, steps: int = PREVIEW_STEPS, integer: bool = False) -> list:
    """Range preview: Minimum..Maximum in `steps` equal steps (`steps + 1` values, both ends exact). An integer
    parameter takes whole values only, each once."""
    steps = int(steps)
    if steps < 1:
        raise ValueError(f"a range preview needs at least 1 step; got {steps!r}")
    minimum, maximum = float(minimum), float(maximum)
    if not (math.isfinite(minimum) and math.isfinite(maximum)) or not minimum < maximum:
        raise ValueError(f"a range preview needs Minimum < Maximum, both finite; got {minimum!r} .. {maximum!r}")
    values = [minimum + (maximum - minimum) * i / steps for i in range(steps + 1)]
    values[0], values[-1] = minimum, maximum
    if integer:
        return list(dict.fromkeys(int(round(v)) for v in values))
    return values


#: What `control_for` returns: the control a row gets, and why it gets no slider.
SLIDER, SPIN, NONE = "slider", "spin", "none"


def control_for(row: dict) -> tuple[str, str]:
    """``(SLIDER | SPIN | NONE, reason)`` for a Parameters row (`Facade.parameters()` shape). The reason is the
    tooltip of a row without a slider, "" otherwise."""
    kind = str(row.get("type", "continuous"))
    if row.get("formula"):
        return NONE, f"driven by the formula {row.get('formula')!r}: move the parameters it reads instead"
    if kind in ("boolean", "categorical"):
        return NONE, f"a {kind} parameter has no range to slide over"
    if kind == "discrete":
        return NONE, "a discrete parameter takes only its listed choices; type one of them"
    minimum, maximum = row.get("minimum"), row.get("maximum")
    if minimum is None or maximum is None:
        missing = " and ".join(n for n, v in (("Minimum", minimum), ("Maximum", maximum)) if v is None)
        return NONE, f"no slider: set {missing} (Edit Definition, or the Min / Max cells) to get one"
    try:
        minimum, maximum = float(minimum), float(maximum)
    except (TypeError, ValueError):
        return NONE, "no slider: Minimum or Maximum is not a number"
    if not (math.isfinite(minimum) and math.isfinite(maximum)):
        return NONE, "no slider: Minimum and Maximum must both be finite"
    if not minimum < maximum:
        return NONE, f"no slider: Minimum ({minimum:g}) is not below Maximum ({maximum:g})"
    if kind == "integer":
        if math.ceil(minimum) > math.floor(maximum):
            return NONE, f"no whole value lies in {minimum:g} .. {maximum:g}"
        return SPIN, ""
    return SLIDER, ""


def ranged(rows) -> list:
    """The rows that get a slider or a spin box, in their order (the Sliders view)."""
    return [row for row in rows if control_for(row)[0] != NONE]


#: Live regenerate while dragging: at most one preview request per this many seconds (about 10 Hz).
TICK_INTERVAL_S = 0.1


class DragState:
    """One slider drag (or one keyboard step), as pure bookkeeping: what to preview now, what to commit on release.

    The newest value wins: `move` returns the value to preview at once when the last request is at least
    `interval` old, and keeps it otherwise for `flush` (the throttle timer). Esc (`cancel`) gives back the value
    the drag started from and ends the drag: later moves are ignored and `release` commits nothing.
    """

    def __init__(self, start, interval: float = TICK_INTERVAL_S):
        self.start = start
        self.interval = float(interval)
        self.latest = start       # the newest value the slider showed
        self.waiting = None       # a value not yet previewed (the throttle held it back)
        self.sent_at = None       # when the last preview request went out
        self.last_good = start    # the newest value the model accepted
        self.refusal = ""         # why the newest answered value was refused ("" if it was not)
        self.cancelled = False
        self.ticks = 0

    def move(self, value, now: float):
        if self.cancelled:
            return None
        self.latest = value
        if self.sent_at is not None and now - self.sent_at < self.interval:
            self.waiting = value
            return None
        return self._send(value, now)

    def flush(self, now: float):
        """The held value, once its turn came (None when nothing waits or it is not yet due)."""
        if self.cancelled or self.waiting is None:
            return None
        if self.sent_at is not None and now - self.sent_at < self.interval:
            return None
        return self._send(self.waiting, now)

    def due_in(self, now: float) -> float:
        """Seconds until a held value may go out (0 when it may go now)."""
        if self.sent_at is None:
            return 0.0
        return max(0.0, self.interval - (now - self.sent_at))

    def _send(self, value, now):
        self.waiting = None
        self.sent_at = now
        self.ticks += 1
        return value

    def answered(self, value, ok: bool, reason: str = "") -> None:
        if ok:
            self.last_good, self.refusal = value, ""
        else:
            self.refusal = reason or "refused"

    def cancel(self):
        self.cancelled = True
        self.waiting = None
        return self.start

    def release(self):
        """The value to commit as one undo step, or None (cancelled, or back where it started)."""
        self.waiting = None
        if self.cancelled or self.latest == self.start:
            return None
        return self.latest
