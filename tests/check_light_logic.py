"""Offline check of the light's transition logic against real Home Assistant classes.

Run with a Python that has Home Assistant and govee-local-api installed:

    python tests/check_light_logic.py <folder that contains casa_lopes_govee>

It uses a fake device and coordinator, so nothing is sent on the network.
"""

import asyncio
from datetime import datetime, timezone
import sys

sys.path.insert(0, sys.argv[1])

from govee_local_api.light_capabilities import GOVEE_LIGHT_CAPABILITIES  # noqa: E402

from homeassistant.components.light import LightEntityFeature  # noqa: E402

from casa_lopes_govee import number, sensor  # noqa: E402, F401
from casa_lopes_govee.const import TRANSITION_OFF, TRANSITION_ON  # noqa: E402
from casa_lopes_govee.coordinator import CasaLopesGoveeController  # noqa: E402
from casa_lopes_govee.light import GoveeLight  # noqa: E402


class FakeDevice:
    sku = "H7087"
    fingerprint = "AA:BB:CC:DD:EE:FF:00:11"
    ip = "192.0.2.10"
    capabilities = GOVEE_LIGHT_CAPABILITIES["H7087"]
    temperature_range = capabilities.temperature_range
    rgb_color = (0, 0, 0)
    temperature_color = 6000

    def __init__(self) -> None:
        self.on = False
        self.brightness = 100
        self.lastseen = datetime.now(timezone.utc)

    def set_update_callback(self, callback):
        return None


class FakeEntry:
    def async_create_background_task(self, hass, coro, name):
        return asyncio.ensure_future(coro)


class FakeCoordinator:
    """Records every command and applies it to the fake device."""

    last_update_success = True

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.config_entry = FakeEntry()
        self.defaults = {TRANSITION_ON: 0.0, TRANSITION_OFF: 0.0}

    def scan_info(self, device):
        return {"wifiVersionSoft": "1.01.09", "wifiVersionHard": "1.07.00"}

    def default_transition(self, device, direction):
        return self.defaults[direction]

    async def turn_on(self, device):
        self.calls.append(("on",))
        device.on = True

    async def turn_off(self, device):
        self.calls.append(("off",))
        device.on = False

    async def set_brightness(self, device, brightness):
        self.calls.append(("brightness", brightness))
        device.brightness = brightness


def make_light() -> tuple[GoveeLight, FakeCoordinator, FakeDevice]:
    coordinator, device = FakeCoordinator(), FakeDevice()
    light = GoveeLight(coordinator, device)
    light.hass = object()
    light.async_write_ha_state = lambda: None
    return light, coordinator, device


async def finish_fade(light: GoveeLight) -> None:
    if light._fade_task:
        await light._fade_task


async def main() -> None:
    light, coordinator, device = make_light()
    assert light.supported_features & LightEntityFeature.TRANSITION
    assert light.supported_features & LightEntityFeature.EFFECT
    assert light.device_info.sw_version == "1.01.09"

    # 1. Off -> on at 100% with a transition: starts dark, fades up.
    await light.async_turn_on(brightness=255, transition=0.9)
    assert coordinator.calls[:2] == [("brightness", 1), ("on",)], coordinator.calls
    await finish_fade(light)
    steps = [c[1] for c in coordinator.calls[2:]]
    assert steps == sorted(steps) and steps[-1] == 100 and len(steps) == 3, steps
    print("1 fade on:", coordinator.calls)

    # 2. On -> off with a transition: fades down, switches off, remembers 100%.
    coordinator.calls.clear()
    await light.async_turn_off(transition=0.9)
    assert device.on, "must still be on while fading out"
    await finish_fade(light)
    assert coordinator.calls[-1] == ("off",) and coordinator.calls[-2] == ("brightness", 1)
    assert light._resume_brightness_pct == 100 and not device.on
    print("2 fade off:", coordinator.calls)

    # 3. Plain turn on afterwards goes back to 100%, not the 1% it was left at.
    coordinator.calls.clear()
    await light.async_turn_on()
    assert coordinator.calls == [("brightness", 100), ("on",)], coordinator.calls
    assert light._resume_brightness_pct is None
    print("3 resume:", coordinator.calls)

    # 4. Brightness without a transition is a single command.
    coordinator.calls.clear()
    await light.async_turn_on(brightness=128)
    assert coordinator.calls == [("brightness", 50)], coordinator.calls

    # 5. Plain off without a transition is a single command, nothing remembered.
    coordinator.calls.clear()
    await light.async_turn_off()
    assert coordinator.calls == [("off",)] and light._resume_brightness_pct is None

    # 6. Turned off in the middle of a fade-in, then on: ends at the fade's target.
    coordinator.calls.clear()
    await light.async_turn_on(brightness=255, transition=3)
    await asyncio.sleep(0.4)
    await light.async_turn_off()
    assert light._resume_brightness_pct == 100 and not device.on
    await light.async_turn_on()
    assert coordinator.calls[-2:] == [("brightness", 100), ("on",)], coordinator.calls
    print("6 interrupted fade-in then off/on:", coordinator.calls)

    # 7. Device defaults apply when the call gives no transition.
    coordinator.defaults[TRANSITION_OFF] = 0.6
    coordinator.calls.clear()
    await light.async_turn_off()
    await finish_fade(light)
    assert coordinator.calls[-1] == ("off",) and len(coordinator.calls) == 3, coordinator.calls
    coordinator.defaults[TRANSITION_ON] = 0.6
    coordinator.calls.clear()
    await light.async_turn_on()
    await finish_fade(light)
    assert coordinator.calls[:2] == [("brightness", 1), ("on",)]
    assert coordinator.calls[-1] == ("brightness", 100), coordinator.calls
    print("7 default transitions:", coordinator.calls)

    # 8. An explicit transition of 0 overrides the default.
    coordinator.calls.clear()
    await light.async_turn_off(transition=0)
    assert coordinator.calls == [("off",)], coordinator.calls

    # 9. The controller subclass keeps the scan reply's firmware fields.
    assert "_handle_scan_response" in CasaLopesGoveeController.__dict__

    print("ALL LIGHT LOGIC CHECKS PASS")


asyncio.run(main())
