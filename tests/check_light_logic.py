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

from casa_lopes_govee import (  # noqa: E402, F401
    binary_sensor,
    ble,
    button,
    number,
    select,
    sensor,
)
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
        self.confirmed: list[bool] = []
        self.config_entry = FakeEntry()
        self.defaults = {TRANSITION_ON: 0.0, TRANSITION_OFF: 0.0}
        self.turn_on_pct = 0
        self.scene: str | None = None
        self.pressed: list[str] = []

    def turn_on_brightness(self, device):
        return self.turn_on_pct

    def async_set_active_scene(self, device, scene):
        self.scene = scene

    def active_scene(self, device):
        return self.scene

    def last_seen(self, device):
        return device.lastseen.replace(second=0, microsecond=0)

    def response_time_ms(self, device):
        return 90

    def commands_resent(self, device):
        return 2

    def connection(self, device):
        return "wifi"

    async def async_refresh_status(self, device):
        self.pressed.append("refresh")

    async def async_identify(self, device):
        self.pressed.append("identify")

    def scan_info(self, device):
        return {
            "wifiVersionSoft": "1.01.09",
            "wifiVersionHard": "1.07.00",
            "bleVersionSoft": "1.00.23",
            "bleVersionHard": "3.05.00",
        }

    async def set_rgb_color(self, device, red, green, blue):
        self.calls.append(("rgb", red, green, blue))

    async def set_temperature(self, device, temperature):
        self.calls.append(("kelvin", temperature))

    async def set_scene(self, device, scene):
        self.calls.append(("scene", scene))

    def default_transition(self, device, direction):
        return self.defaults[direction]

    lan = True
    bluetooth = True

    def lan_reachable(self, device):
        return self.lan

    def bluetooth_controllable(self, device):
        return self.bluetooth

    def is_on(self, device):
        return device.on

    def brightness_pct(self, device):
        return device.brightness

    async def async_bluetooth_power(self, device, on):
        self.calls.append(("bluetooth_power", on))
        device.on = on

    async def turn_on(self, device):
        self.calls.append(("on",))
        device.on = True

    async def turn_off(self, device):
        self.calls.append(("off",))
        device.on = False

    async def set_brightness(self, device, brightness, *, confirm=True):
        self.calls.append(("brightness", brightness))
        self.confirmed.append(confirm)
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

    # 10. Off Wi-Fi: still available while Bluetooth hears it, and no fades.
    coordinator.lan = False
    assert light.available
    coordinator.calls.clear()
    await light.async_turn_on()
    await light.async_turn_off(transition=5)
    assert coordinator.calls == [("on",), ("off",)], coordinator.calls
    coordinator.bluetooth = False
    assert not light.available
    coordinator.lan = coordinator.bluetooth = True

    # 11. The forced Bluetooth action goes to the Bluetooth path.
    coordinator.calls.clear()
    await light.async_bluetooth_power(True)
    assert coordinator.calls == [("bluetooth_power", True)]

    # 12. Bluetooth frames match what was captured from a real H61E6.
    assert ble.power_frame(True).hex() == "3301010000000000000000000000000000000033"
    assert ble.power_frame(False).hex() == "3301000000000000000000000000000000000032"
    assert ble.frame(0xAA, 0x01).hex() == "aa010000000000000000000000000000000000ab"
    assert ble.ble_address("1A:33:E8:6E:80:C6:31:26") == "E8:6E:80:C6:31:26"
    assert ble.parse_state([
        bytes.fromhex("aa010100000000000000000000000000000000aa"),
        bytes.fromhex("aa046400000000000000000000000000000000ca"),
        bytes.fromhex("ee300101010000000000000000000000000000df"),
    ]) == {"on": True, "brightness": 100}
    print("10-12 bluetooth path checks pass")

    # 9. The controller subclass keeps the scan reply's firmware fields.
    assert "_handle_scan_response" in CasaLopesGoveeController.__dict__

    # 13. Only the last step of a fade is confirmed with the light.
    light, coordinator, device = make_light()
    device.on, device.brightness = True, 100
    coordinator.calls.clear(); coordinator.confirmed.clear()
    await light.async_turn_off(transition=1.5)
    await finish_fade(light)
    assert len(coordinator.confirmed) >= 2, coordinator.confirmed
    assert coordinator.confirmed[-1] is True and not any(coordinator.confirmed[:-1]), coordinator.confirmed
    assert coordinator.calls[-1] == ("off",), coordinator.calls
    print("13 fade confirms only its last step")

    # 15. Turn-on brightness: applies from off when the call gives none, and
    #     never overrides a brightness the call does give or a light already on.
    light, coordinator, device = make_light()
    coordinator.turn_on_pct = 80
    await light.async_turn_on()
    assert coordinator.calls == [("brightness", 80), ("on",)], coordinator.calls
    coordinator.calls.clear(); device.on = False
    await light.async_turn_on(brightness=128)
    assert coordinator.calls[0] == ("brightness", 50), coordinator.calls
    coordinator.calls.clear()  # light is now on
    await light.async_turn_on()
    assert ("brightness", 80) not in coordinator.calls, coordinator.calls
    coordinator.turn_on_pct = 0; coordinator.calls.clear(); device.on = False
    await light.async_turn_on()
    assert coordinator.calls == [("on",)], coordinator.calls
    print("15 turn-on brightness")

    # 16. The new entities build against real Home Assistant classes and read
    #     the right values.
    values = {
        d.key: sensor.GoveeDiagnosticSensor(coordinator, device, d).native_value
        for d in sensor.SENSORS
    }
    assert values["response_time"] == 90 and values["commands_resent"] == 2, values
    assert values["last_seen"].second == 0 and values["last_seen"].tzinfo is not None
    assert values["wifi_hardware"] and values["bluetooth_hardware"], values
    assert len(sensor.SENSORS) == 9, len(sensor.SENSORS)
    connectivity = binary_sensor.GoveeConnectivitySensor(coordinator, device)
    coordinator.lan = True
    assert connectivity.is_on is True
    coordinator.lan = False
    assert connectivity.is_on is False
    coordinator.lan = True
    for description in button.BUTTONS:
        await button.GoveeButton(coordinator, device, description).async_press()
    assert coordinator.pressed == ["refresh", "identify"], coordinator.pressed
    scenes = select.GoveeSceneSelect(coordinator, device)
    assert scenes.options[0] == "none" and len(scenes.options) == 1 + len(device.capabilities.scenes)
    assert scenes.current_option == "none"
    coordinator.scene = scenes.options[1]
    assert scenes.current_option == scenes.options[1]
    brightness_number = number.GoveeTurnOnBrightnessNumber(coordinator, device)
    assert brightness_number.native_value == 0 and brightness_number.native_max_value == 100
    print("16 new entities:", sorted(values), "+ connectivity, 2 buttons, scene select, turn-on brightness")

    # 17. The light records its scene for the dropdown.
    light, coordinator, device = make_light()
    await light.async_turn_on(effect=light.effect_list[1])
    assert coordinator.scene == light.effect_list[1], coordinator.scene
    await light.async_turn_on(rgb_color=(255, 0, 0))
    assert coordinator.scene is None, coordinator.scene
    print("17 scene tracking")

    # 14. A status reply reaches whoever asked, as the state the light reported.
    assert "_handle_status_update_response" in CasaLopesGoveeController.__dict__
    assert "async_read_status" in CasaLopesGoveeController.__dict__

    print("ALL LIGHT LOGIC CHECKS PASS")


asyncio.run(main())
