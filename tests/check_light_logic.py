"""Offline check of the light's logic against real Home Assistant classes.

Run with a Python that has Home Assistant installed:

    python tests/check_light_logic.py <folder that contains casa_lopes_govee>

It uses a fake light and coordinator, so nothing is sent over Bluetooth.
"""

import asyncio
from datetime import datetime, timezone
import sys

sys.path.insert(0, sys.argv[1])

from homeassistant.components.light import ColorMode, LightEntityFeature  # noqa: E402

from casa_lopes_govee import binary_sensor, ble, button, number, sensor  # noqa: E402
from casa_lopes_govee.const import (  # noqa: E402
    BLUETOOTH_CONTROL_MODELS,
    BLUETOOTH_ENCRYPTED_MODELS,
    CONNECTIONS,
    REMOVED_ENTITY_SUFFIXES,
    TRANSITION_OFF,
    TRANSITION_ON,
)
from casa_lopes_govee.light import GoveeLight  # noqa: E402
from casa_lopes_govee.session import GoveeLight as Light  # noqa: E402


def FakeDevice() -> Light:
    return Light(
        fingerprint="AA:BB:CC:DD:EE:FF:00:11",
        sku="H7087",
        on=False,
        brightness=100,
        firmware="1.00.23",
        last_seen=datetime.now(timezone.utc).replace(second=0, microsecond=0),
        connected=True,
    )


class FakeEntry:
    def async_create_background_task(self, hass, coro, name):
        return asyncio.ensure_future(coro)


class FakeCoordinator:
    """Records every command and applies it to the fake light."""

    last_update_success = True

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.confirmed: list[bool] = []
        self.config_entry = FakeEntry()
        self.defaults = {TRANSITION_ON: 0.0, TRANSITION_OFF: 0.0}
        self.turn_on_pct = 0
        self.pressed: list[str] = []
        self.effects: list[str] = []

    def effect_names(self, device):
        return self.effects

    async def set_effect(self, device, name):
        self.calls.append(("effect", name))
        device.effect, device.rgb, device.kelvin = name, None, None

    def turn_on_brightness(self, device):
        return self.turn_on_pct

    def last_seen(self, device):
        return device.last_seen

    def connected(self, device):
        return device.connected

    def connection(self, device):
        return "bluetooth" if device.connected else "offline"

    async def async_refresh_status(self, device):
        self.pressed.append("refresh")

    async def async_identify(self, device):
        self.pressed.append("identify")

    def default_transition(self, device, direction):
        return self.defaults[direction]

    def is_on(self, device):
        return bool(device.on)

    def brightness_pct(self, device):
        return device.brightness

    async def turn_on(self, device):
        self.calls.append(("on",))
        device.on = True

    async def turn_off(self, device):
        self.calls.append(("off",))
        device.on = False

    async def set_color(self, device, rgb, kelvin=None):
        self.calls.append(("color", rgb, kelvin))
        device.rgb, device.kelvin = (None if kelvin else rgb), kelvin
        device.effect = None

    async def set_brightness(self, device, brightness, *, confirm=True):
        self.calls.append(("brightness", brightness))
        self.confirmed.append(confirm)
        device.brightness = brightness


def make_light(effects: tuple[str, ...] = ()) -> tuple[GoveeLight, FakeCoordinator, Light]:
    coordinator, device = FakeCoordinator(), FakeDevice()
    coordinator.effects = list(effects)
    light = GoveeLight(coordinator, device)
    light.hass = object()
    light.async_write_ha_state = lambda: None
    return light, coordinator, device


async def finish_fade(light: GoveeLight) -> None:
    if light._fade_task:
        await light._fade_task


async def main() -> None:
    light, coordinator, device = make_light()
    assert light.supported_features == LightEntityFeature.TRANSITION
    assert light.supported_color_modes == {ColorMode.RGB, ColorMode.COLOR_TEMP}
    assert light.color_mode == ColorMode.RGB and light.rgb_color is None
    assert light.unique_id == device.fingerprint
    assert light.device_info.identifiers == {("casa_lopes_govee", device.fingerprint)}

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

    # 10. Available only while the Bluetooth link is up; fades work on the link.
    assert light.available
    device.connected = False
    assert not light.available
    device.connected = True

    # 12. Bluetooth frames match what was captured from a real H61E6.
    assert ble.power_frame(True).hex() == "3301010000000000000000000000000000000033"
    assert ble.power_frame(False).hex() == "3301000000000000000000000000000000000032"
    assert ble.frame(0xAA, 0x01).hex() == "aa010000000000000000000000000000000000ab"
    assert ble.ble_address("1A:33:AA:BB:CC:DD:EE:FF") == "AA:BB:CC:DD:EE:FF"
    assert ble.parse_state([
        bytes.fromhex("aa010100000000000000000000000000000000aa"),
        bytes.fromhex("aa046400000000000000000000000000000000ca"),
        bytes.fromhex("ee300101010000000000000000000000000000df"),
    ]) == {"on": True, "brightness": 100}
    assert ble.parse_state([bytes.fromhex("ee300100000000000000000000000000000000df")]) == {"on": False}
    assert ble.parse_firmware(ble.frame(0xAA, 0x06, *b"1.00.17")) == "1.00.17"
    assert ble.parse_firmware(ble.frame(0xAA, 0x06)) is None
    assert ble.parse_firmware(ble.frame(0xAA, 0x01, 1)) is None
    print("10-12 bluetooth frame checks pass")

    # 12b. Sealed frames match a capture of the Govee app driving a real H7087.
    # The light's answer to handshake frame 1 carries the session key.
    key = ble.session_key(
        bytes.fromhex("6b24f5253124cb4b00d76ea70507257ee4014041")
    )
    assert key is not None and key.hex() == "672eb21d75247003637a0e4931308cef", key
    # Power on, power off and the brightness query, as the app sent them.
    assert ble.seal(key, ble.power_frame(False)).hex() == (
        "aa53e88c62a31eb958124c55c3650298ded92280"
    )
    assert ble.seal(key, ble.power_frame(True)).hex() == (
        "014c5f3413f8d08adf9dad00cabfd4dcded92281"
    )
    assert ble.seal(key, ble.brightness_frame(100)).hex() == (
        "3bac9b8ec386b7594f3fb26b809930ccded922e1"
    )
    # The light's sealed replies open to plain frames with a good checksum.
    plain = ble.unseal(key, bytes.fromhex("4280a70e78e6f4954ffb8df3a413a2fbded92285"))
    assert plain.hex() == "3304000000000000000000000000000000000037", plain.hex()
    assert ble.checksum_ok(plain) and not ble.checksum_ok(plain[:-1] + b"\x00")
    # A frame that is not a handshake answer gives no key.
    assert ble.session_key(bytes(20)) is None
    # Handshake frames are random but well formed, and sealing round-trips.
    first = ble.handshake_frame(1)
    assert first[:2] == b"\xe7\x01" and ble.checksum_ok(first)
    assert first != ble.handshake_frame(1)
    assert ble.unseal(key, ble.seal(key, first)) == first
    assert BLUETOOTH_ENCRYPTED_MODELS == {"H6840", "H706A", "H7087", "H70B6"}
    assert BLUETOOTH_CONTROL_MODELS == {"H61E6", "H6840", "H706A", "H7087", "H70B6"}
    print("12b sealed bluetooth session checks pass")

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

    # 16. The other entities build against real Home Assistant classes and
    #     read the right values.
    values = {
        d.key: sensor.GoveeDiagnosticSensor(coordinator, device, d).native_value
        for d in sensor.SENSORS
    }
    assert values["connection"] == "bluetooth" and values["bluetooth_firmware"] == "1.00.23", values
    assert values["last_seen"].second == 0 and values["last_seen"].tzinfo is not None
    assert sorted(values) == ["bluetooth_firmware", "connection", "last_seen"], values
    assert CONNECTIONS == ["bluetooth", "offline"]
    connectivity = binary_sensor.GoveeConnectivitySensor(coordinator, device)
    assert connectivity.is_on is True
    device.connected = False
    assert connectivity.is_on is False
    assert sensor.GoveeDiagnosticSensor(coordinator, device, sensor.SENSORS[0]).native_value == "offline"
    buttons = [button.GoveeButton(coordinator, device, d) for d in button.BUTTONS]
    assert not any(b.available for b in buttons)
    device.connected = True
    assert all(b.available for b in buttons)
    for b in buttons:
        await b.async_press()
    assert coordinator.pressed == ["refresh", "identify"], coordinator.pressed
    brightness_number = number.GoveeTurnOnBrightnessNumber(coordinator, device)
    assert brightness_number.native_value == 0 and brightness_number.native_max_value == 100
    assert brightness_number.unique_id == f"{device.fingerprint}_turn_on_brightness"
    # Unique ids of the entities that stay must not look like removed ones.
    kept = [light.unique_id, connectivity.unique_id, brightness_number.unique_id,
            *(b.unique_id for b in buttons),
            *(f"{device.fingerprint}_{d.key}" for d in sensor.SENSORS),
            f"{device.fingerprint}_on_transition_time", f"{device.fingerprint}_off_transition_time"]
    assert not any(uid.endswith(REMOVED_ENTITY_SUFFIXES) for uid in kept), kept
    assert f"{device.fingerprint}_wifi_firmware".endswith(REMOVED_ENTITY_SUFFIXES)
    print("16 entities:", sorted(values), "+ connectivity, 2 buttons, numbers")

    # 17. Color frames match what the Govee app sent in the capture.
    whole, segments = "whole", "segments"
    captured = [  # (frame built here, start of the captured frame, its last byte)
        (ble.color_frame(whole, (255, 0, 0)), "33050dff0000", 0xC4),
        (ble.color_frame(whole, (255, 127, 0)), "33050dff7f00", 0xBB),
        (ble.color_frame(whole, (0, 0, 255)), "33050d0000ff", 0xC4),
        (ble.color_frame(whole, (0xD9, 0xE1, 0xFF), 9000), "33050dd9e1ff2328d9e1ff", 0x30),
        (ble.color_frame(segments, (255, 0, 0), 0, 7), "33051501ff00000000000000070000", 0xDA),
        (ble.color_frame(segments, (0, 0, 255), 0, 7), "330515010000ff0000000000070000", 0xDA),
        (ble.color_frame(segments, (255, 255, 255), 0, 7), "33051501ffffff0000000000070000", 0xDA),
    ]
    for built, start, last in captured:
        expected = bytes.fromhex(start).ljust(19, b"\x00") + bytes([last])
        assert built == expected, (built.hex(), expected.hex())
    white = ble.color_frame(segments, (255, 200, 150), 2700, 7)
    assert white[:14].hex() == "33051501ffffff0a8cffc8960700" and ble.checksum_ok(white)
    assert ble.acknowledged(ble.frame(0x33, 0x05)) == 0x05
    assert ble.acknowledged(ble.frame(0xAA, 0x05)) is None

    # 18. Color and white calls on the light; a model without color frames
    #     stays brightness only.
    light, coordinator, device = make_light()
    device.on = True
    await light.async_turn_on(rgb_color=(255, 0, 0))
    assert coordinator.calls == [("color", (255, 0, 0), None)], coordinator.calls
    assert light.color_mode == ColorMode.RGB and light.rgb_color == (255, 0, 0)
    await light.async_turn_on(color_temp_kelvin=3000)
    assert coordinator.calls[-1][0] == "color" and coordinator.calls[-1][2] == 3000
    assert light.color_mode == ColorMode.COLOR_TEMP and light.color_temp_kelvin == 3000
    assert light.rgb_color is None
    device.on = False
    coordinator.calls.clear()
    await light.async_turn_on(rgb_color=(0, 255, 0), brightness=255)
    assert coordinator.calls == [("brightness", 100), ("on",), ("color", (0, 255, 0), None)], coordinator.calls
    plain = Light(fingerprint="AA:BB:CC:DD:EE:FF:00:12", sku="H61E6", on=True, brightness=100, connected=True)
    strip = GoveeLight(FakeCoordinator(), plain)
    assert strip.supported_color_modes == {ColorMode.BRIGHTNESS}
    assert strip.color_mode == ColorMode.BRIGHTNESS
    print("17-18 color frames and color calls pass")

    # 19. Effects: listed only for a model that has them; a color ends one.
    assert light.effect_list is None and light.effect is None
    light, coordinator, device = make_light(("xmas", "Christmas"))
    assert light.supported_features == (
        LightEntityFeature.TRANSITION | LightEntityFeature.EFFECT
    )
    assert light.effect_list == ["xmas", "Christmas"] and light.effect is None
    await light.async_turn_on(effect="xmas")
    assert coordinator.calls == [("on",), ("effect", "xmas")], coordinator.calls
    assert light.effect == "xmas" and light.rgb_color is None
    await light.async_turn_on(rgb_color=(255, 0, 0))
    assert coordinator.calls[-1] == ("color", (255, 0, 0), None)
    assert light.effect is None and light.rgb_color == (255, 0, 0)
    await light.async_turn_on(effect="Christmas", brightness=128)
    assert coordinator.calls[-2:] == [("brightness", 50), ("effect", "Christmas")]
    print("19 effects: listed, played, ended by a color")

    print("ALL LIGHT LOGIC CHECKS PASS")


asyncio.run(main())
