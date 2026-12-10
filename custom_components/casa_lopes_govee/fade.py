"""Brightness fade planning for Casa Lopes Govee.

The Govee LAN API has no fade command, so a transition is a series of plain
brightness commands. This module only plans the steps; it has no Home Assistant
imports so it can be tested on its own.
"""

# Govee Wi-Fi chips drop commands that arrive in fast bursts, so never send
# brightness steps closer together than this.
MIN_STEP_INTERVAL = 0.3

MIN_BRIGHTNESS_PCT = 1
MAX_BRIGHTNESS_PCT = 100


def clamp_pct(value: float) -> int:
    """Clamp a brightness percentage to what the device accepts."""
    return max(MIN_BRIGHTNESS_PCT, min(MAX_BRIGHTNESS_PCT, round(value)))


def ha_to_pct(brightness: float) -> int:
    """Convert a Home Assistant brightness (1..255) to a device percentage."""
    return clamp_pct(brightness / 255.0 * 100.0)


def plan_fade(
    start_pct: int,
    end_pct: int,
    duration: float,
    min_interval: float = MIN_STEP_INTERVAL,
) -> list[tuple[float, int]]:
    """Plan a fade as (seconds to wait before sending, brightness percent) steps.

    The last step is always exactly ``end_pct``. A duration too short for more
    than one command yields a single immediate step.
    """
    start_pct = clamp_pct(start_pct)
    end_pct = clamp_pct(end_pct)
    distance = abs(end_pct - start_pct)
    if distance == 0:
        return []
    if duration <= 0 or min_interval <= 0:
        return [(0.0, end_pct)]

    steps = max(1, min(distance, int(duration / min_interval)))
    interval = duration / steps
    plan: list[tuple[float, int]] = []
    last = start_pct
    waited = 0.0
    for index in range(1, steps + 1):
        waited += interval
        value = clamp_pct(start_pct + (end_pct - start_pct) * index / steps)
        if index == steps:
            value = end_pct
        if value == last:
            continue
        plan.append((waited, value))
        last = value
        waited = 0.0
    return plan
