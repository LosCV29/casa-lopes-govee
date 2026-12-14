"""Offline check of the held Bluetooth session against a simulated light.

The simulated light speaks the real protocol (handshake, sealed frames, state
queries), so the session code runs exactly as it does against real hardware.
Nothing is sent over the air. Run with a Python that has Home Assistant:

    python tests/check_session.py <folder that contains casa_lopes_govee>
"""

import asyncio
import os
import sys

sys.path.insert(0, sys.argv[1])

from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from casa_lopes_govee import ble, session  # noqa: E402
from casa_lopes_govee.session import GoveeLight, LightSession  # noqa: E402

# Short timings, so the check runs in seconds.
session.HEARTBEAT_INTERVAL = 0.05
session.SILENCE_LIMIT = 0.4
session.CONFIRM_WAIT = 0.5
session.WRITE_GAP = 0.0
session.RECONNECT_MIN = 0.05
session.RECONNECT_MAX = 0.1


class SimulatedLight:
    """Stands in for the Bluetooth client and the light behind it."""

    def __init__(self, sealed: bool) -> None:
        self.sealed = sealed
        self.on = True
        self.brightness = 100
        self.mute = False  # answers nothing
        self.ignore_commands = False  # acknowledges nothing, changes nothing
        self.key: bytes | None = None
        self.notify = None
        self.lost = None
        self.plain_frames_ignored = 0
        self.disconnected = False

    async def start_notify(self, uuid, callback):
        assert uuid == ble.NOTIFY_UUID
        self.notify = callback

    async def disconnect(self):
        self.disconnected = True

    def _reply(self, plain: bytes, key: bytes | None) -> None:
        data = ble.seal(key, plain) if key else plain
        asyncio.get_running_loop().call_soon(self.notify, None, bytearray(data))

    async def write_gatt_char(self, uuid, data, response):
        assert uuid == ble.WRITE_UUID and response is False and len(data) == 20
        if self.mute:
            return
        if self.sealed and self.key is None:
            plain = ble.unseal(ble._HANDSHAKE_KEY, data)
            if not ble.checksum_ok(plain) or plain[0] != 0xE7:
                self.plain_frames_ignored += 1  # a real light ignores these
                return
            if plain[1] == 0x01:
                self._pending_key = os.urandom(16)
                self._reply(ble.frame(0xE7, 0x01, *self._pending_key), ble._HANDSHAKE_KEY)
            elif plain[1] == 0x02:
                self._reply(ble.frame(0xE7, 0x02, *os.urandom(17)), ble._HANDSHAKE_KEY)
                self.key = self._pending_key
            return
        plain = ble.unseal(self.key, data) if self.key else data
        if not ble.checksum_ok(plain):
            self.plain_frames_ignored += 1
            return
        kind, what, value = plain[0], plain[1], plain[2]
        if kind == 0xAA and what == 0x01:
            self._reply(ble.frame(0xAA, 0x01, int(self.on)), self.key)
        elif kind == 0xAA and what == 0x04:
            self._reply(ble.frame(0xAA, 0x04, self.brightness), self.key)
        elif kind == 0xAA and what == 0x06:
            self._reply(ble.frame(0xAA, 0x06, *b"1.00.17"), self.key)
        elif kind == 0x33 and not self.ignore_commands:
            if what == 0x01:
                self.on = bool(value)
                self._reply(ble.frame(0xEE, 0x30, 0x01, value), self.key)
            elif what == 0x04:
                self.brightness = value
            elif what == 0x05:
                self.color = plain[2:14]
            self._reply(ble.frame(0x33, what), self.key)


class Rig:
    """One session wired to simulated lights, a new one per connection."""

    def __init__(self, sku: str) -> None:
        self.sealed = sku in session.BLUETOOTH_ENCRYPTED_MODELS
        self.light = GoveeLight(fingerprint="AA:BB:C0:FF:EE:00:11:22", sku=sku)
        self.changes = 0
        self.sims: list[SimulatedLight] = []
        self.heard = True
        self.session = LightSession(None, self.light, self._changed)

    def _changed(self) -> None:
        self.changes += 1

    async def connect(self, client_class, device, name, disconnected_callback, max_attempts):
        sim = SimulatedLight(self.sealed)
        sim.lost = disconnected_callback
        self.sims.append(sim)
        return sim

    @property
    def sim(self) -> SimulatedLight:
        return self.sims[-1]

    def start(self) -> None:
        session.establish_connection = self.connect
        session.bluetooth.async_ble_device_from_address = (
            lambda hass, address, connectable: object() if self.heard else None
        )
        self.session.start(lambda hass, coro, name: asyncio.ensure_future(coro))

    async def until(self, condition, what: str, timeout: float = 3.0) -> None:
        async with asyncio.timeout(timeout):
            while not condition():
                await asyncio.sleep(0.01)
        print("  ok:", what)


async def expect_error(awaitable, text: str) -> None:
    try:
        await awaitable
    except HomeAssistantError as err:
        assert text in str(err), err
        print("  ok: raised:", err)
    else:
        raise AssertionError(f"expected an error containing {text!r}")


async def check(sku: str) -> None:
    print(f"== {sku}")
    rig = Rig(sku)
    assert rig.light.address == "C0:FF:EE:00:11:22"
    await expect_error(rig.session.async_set("on", False), "not connected")

    # 1. Connects, and only counts as connected once the light reported power.
    rig.start()
    await rig.until(lambda: rig.light.connected, "link up")
    assert rig.light.on is True and rig.light.brightness == 100, rig.light
    await rig.until(lambda: rig.light.firmware == "1.00.17", "firmware read")
    assert (rig.sim.key is not None) == rig.sealed
    assert rig.sim.plain_frames_ignored == 0

    # 2. Commands change the light and are read back.
    await rig.session.async_set("on", False)
    assert rig.sim.on is False and rig.light.on is False
    await rig.session.async_set("brightness", 50)
    assert rig.sim.brightness == 50 and rig.light.brightness == 50
    await rig.session.async_set("on", True)
    assert rig.sim.on is True and rig.light.on is True
    print("  ok: power and brightness commands confirmed")

    # 3. An unconfirmed write (a fade step) does not wait for the light.
    await rig.session.async_set("brightness", 60, confirm=False)
    assert rig.light.brightness == 60
    await rig.until(lambda: rig.sim.brightness == 60, "fade step written")

    # 4. A change made behind our back shows up at a heartbeat.
    rig.sim.brightness = 20
    rig.sim.on = False
    await rig.until(
        lambda: rig.light.brightness == 20 and rig.light.on is False,
        "outside change seen",
    )
    rig.sim.on = True
    await rig.until(lambda: rig.light.on is True, "outside change seen again")

    # 5. A light that ignores a command makes the command raise.
    rig.sim.ignore_commands = True
    await expect_error(rig.session.async_set("on", False), "did not confirm")
    assert rig.light.on is True, "state must stay what the light reports"
    rig.sim.ignore_commands = False

    # 5b. Color: sent in the model's layout and acknowledged, or it raises.
    if rig.light.color_layout:
        await rig.session.async_set_color((255, 0, 0))
        assert rig.light.rgb == (255, 0, 0) and rig.light.kelvin is None
        assert rig.sim.color.hex() == "1501ff0000000000000007" + "00", rig.sim.color.hex()
        await rig.session.async_set_color((255, 200, 150), 2700)
        assert rig.light.rgb is None and rig.light.kelvin == 2700
        assert rig.sim.color.hex() == "1501ffffff0a8cffc8960700", rig.sim.color.hex()
        rig.sim.ignore_commands = True
        await expect_error(rig.session.async_set_color((0, 0, 255)), "did not acknowledge")
        assert rig.light.kelvin == 2700, "state must stay at the last acknowledged color"
        rig.sim.ignore_commands = False
        print("  ok: color and white acknowledged")
    else:
        await expect_error(rig.session.async_set_color((255, 0, 0)), "does not take color")

    # 6. A dropped link is reported and reopened, with a new session key.
    first = rig.sim
    first.lost(first)
    await rig.until(lambda: not rig.light.connected, "drop reported")
    await rig.until(lambda: rig.light.connected and rig.sim is not first, "reopened")
    assert first.disconnected
    if rig.sealed:
        assert rig.sim.key is not None and rig.sim.key != first.key
    await rig.session.async_set("brightness", 70)
    assert rig.sim.brightness == 70

    # 7. A light that goes silent is treated as gone, then found again.
    silent = rig.sim
    silent.mute = True
    await rig.until(lambda: not rig.light.connected, "silence detected")
    await rig.until(lambda: rig.light.connected and rig.sim is not silent, "reopened")

    # 8. Out of range: no link, and commands raise; back in range it reconnects.
    rig.heard = False
    rig.sim.lost(rig.sim)
    await rig.until(lambda: not rig.light.connected, "out of range")
    await asyncio.sleep(0.3)
    assert not rig.light.connected
    await expect_error(rig.session.async_set("on", True), "not connected")
    rig.heard = True
    await rig.until(lambda: rig.light.connected, "back in range")

    # 9. Stopping closes the link and stops reopening it.
    last = rig.sim
    count = len(rig.sims)
    await rig.session.async_stop()
    assert last.disconnected and not rig.light.connected
    await asyncio.sleep(0.3)
    assert len(rig.sims) == count
    print("  ok: stopped;", rig.changes, "changes reported,", count, "connections")


async def main() -> None:
    await check("H7087")  # sealed
    await check("H61E6")  # plain
    print("ALL SESSION CHECKS PASS")


asyncio.run(main())
