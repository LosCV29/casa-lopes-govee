"""What a cook adds on top of a thermometer's raw readings.

The thermometer broadcasts temperatures and nothing else that is decoded, so the
target, the cook clock, which probes count, the coldest probe, its rate of rise
and the estimated ready time all live here, in Home Assistant.

The probes report whole degrees Celsius, so a rate read from two neighbouring
readings would be useless. It is the slope of a straight line fitted through the
last RATE_WINDOW of readings, one a minute, and is None until RATE_MIN_SPAN of
them exist.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from .thermometer import GoveeThermometer

DEFAULT_TARGET_F = 175.0
SAMPLE_EVERY = timedelta(seconds=60)
RATE_WINDOW = timedelta(minutes=30)
RATE_MIN_SPAN = timedelta(minutes=15)
# Slower than this is a stall: no ready time is given rather than a wild one.
MIN_RISE_C_PER_HOUR = 1.0
MAX_READY_IN = timedelta(hours=24)
READY_STEP_SECONDS = 300


def fahrenheit_to_celsius(value: float) -> float:
    """Convert a temperature."""
    return (value - 32) / 1.8


class Cook:
    """The cook in progress, and what the probes in the meat say about it."""

    def __init__(self, thermometer: GoveeThermometer) -> None:
        """Initialize with no cook running and every probe counted."""
        self._thermometer = thermometer
        self.target_f = DEFAULT_TARGET_F
        self.started: datetime | None = None
        # Probes switched off by the user: plugged in, but not in the meat.
        self.left_out: set[int] = set()
        # Probes that have given a reading during this cook.
        self._seen: set[int] = set()
        self._samples: dict[int, deque[tuple[datetime, float]]] = {}

    # -- the clock -----------------------------------------------------------

    def start(self) -> None:
        """Start the clock. A cook already running keeps its start time."""
        if self.started is not None:
            return
        self.started = dt_util.utcnow().replace(microsecond=0)
        self._samples.clear()
        self._seen.clear()
        self.sample()

    def end(self) -> None:
        """Stop the clock."""
        self.started = None
        self._seen.clear()

    def minutes(self) -> int | None:
        """Return whole minutes since the start; None when no cook is running."""
        if self.started is None:
            return None
        return max(0, int((dt_util.utcnow() - self.started).total_seconds() // 60))

    # -- readings ------------------------------------------------------------

    def set_in_meat(self, probe: int, in_meat: bool) -> None:
        """Count a probe, or leave it out."""
        if in_meat:
            self.left_out.discard(probe)
        else:
            self.left_out.add(probe)
        # What it read before the change says nothing about the meat.
        self._samples.pop(probe, None)

    def sample(self) -> None:
        """Take the current readings in, at most one a minute per probe."""
        now = dt_util.utcnow()
        for probe in self._thermometer.probes:
            temperature = self._thermometer.temperature(probe)
            if temperature is None:
                continue
            if self.started is not None:
                self._seen.add(probe)
            samples = self._samples.setdefault(probe, deque())
            if not samples or now - samples[-1][0] >= SAMPLE_EVERY:
                samples.append((now, temperature))
            while samples and now - samples[0][0] > RATE_WINDOW:
                samples.popleft()

    def _in_meat(self) -> dict[int, float]:
        return {
            probe: temperature
            for probe in self._thermometer.probes
            if probe not in self.left_out
            and (temperature := self._thermometer.temperature(probe)) is not None
        }

    def coldest_probe(self) -> int | None:
        """Return the number of the coldest probe that counts."""
        readings = self._in_meat()
        return min(readings, key=readings.__getitem__) if readings else None

    def coldest_temperature(self) -> float | None:
        """Return the coldest reading that counts, in Celsius."""
        return min(self._in_meat().values(), default=None)

    def probes_counted(self) -> list[int]:
        """Return the probes that are read and count."""
        return list(self._in_meat())

    def _fit(self, probe: int) -> tuple[float, float] | None:
        """Return (Celsius per hour, fitted temperature now) for a probe."""
        now = dt_util.utcnow()
        samples = [s for s in self._samples.get(probe, ()) if now - s[0] <= RATE_WINDOW]
        if not samples or samples[-1][0] - samples[0][0] < RATE_MIN_SPAN:
            return None
        hours = [(when - now).total_seconds() / 3600 for when, _ in samples]
        mean_x = sum(hours) / len(hours)
        mean_y = sum(value for _, value in samples) / len(samples)
        slope = sum(
            (x - mean_x) * (value - mean_y)
            for x, (_, value) in zip(hours, samples, strict=True)
        ) / sum((x - mean_x) ** 2 for x in hours)
        return slope, mean_y - slope * mean_x

    def rate_f_per_hour(self) -> int | None:
        """Return how fast the coldest probe is rising, in Fahrenheit per hour."""
        probe = self.coldest_probe()
        if probe is None or (fit := self._fit(probe)) is None:
            return None
        return round(fit[0] * 1.8)

    def ready_at(self) -> datetime | None:
        """Return when the coldest probe should reach the target, roughly.

        None when it is there already, is hardly rising, or is not known yet.
        """
        probe = self.coldest_probe()
        coldest = self.coldest_temperature()
        target = fahrenheit_to_celsius(self.target_f)
        if probe is None or coldest is None or coldest >= target:
            return None
        if (fit := self._fit(probe)) is None or fit[0] < MIN_RISE_C_PER_HOUR:
            return None
        wait = timedelta(hours=max(0.0, target - fit[1]) / fit[0])
        if wait > MAX_READY_IN:
            return None
        stamp = (dt_util.utcnow() + wait).timestamp()
        return dt_util.utc_from_timestamp(
            round(stamp / READY_STEP_SECONDS) * READY_STEP_SECONDS
        )

    # -- trouble -------------------------------------------------------------

    def missing_probes(self) -> Collection[int]:
        """Return probes that were read during this cook and no longer are."""
        return sorted(
            probe
            for probe in self._seen - self.left_out
            if self._thermometer.temperature(probe) is None
        )

    def problem(self) -> str | None:
        """Return what is wrong with the readings of a running cook, if anything."""
        if self.started is None:
            return None
        if not self._thermometer.current:
            return "Thermometer is silent"
        if missing := self.missing_probes():
            return "No reading from probe " + ", ".join(map(str, missing))
        return None
