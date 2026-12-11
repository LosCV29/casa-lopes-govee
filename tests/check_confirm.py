"""Offline check of command confirmation. Run: python tests/check_confirm.py"""

import asyncio
import importlib.util
from pathlib import Path
import sys

path = Path(__file__).parent.parent / "custom_components/casa_lopes_govee/confirm.py"
spec = importlib.util.spec_from_file_location("confirm", path)
confirm = importlib.util.module_from_spec(spec)
sys.modules["confirm"] = confirm
spec.loader.exec_module(confirm)


class FakeLight:
    """A light that loses the first `lose` commands and reports its real state."""

    def __init__(self, lose: int = 0, answers: bool = True) -> None:
        self.state = {"on": False, "brightness": 100, "rgb": (255, 255, 255), "kelvin": 0}
        self.lose = lose
        self.answers = answers
        self.sends = 0
        self.status_requests = 0

    def command(self, fields: dict) -> None:
        self.sends += 1
        if self.lose > 0:
            self.lose -= 1
            return
        self.state.update(fields)

    async def read_status(self, device, timeout):
        self.status_requests += 1
        return dict(self.state) if self.answers else None

    async def resend(self, device, missing):
        self.command(missing)


async def no_sleep(seconds: float) -> None:
    await asyncio.sleep(0)


def make(light: FakeLight) -> "confirm.CommandConfirmer":
    return confirm.CommandConfirmer(light.read_status, light.resend, sleep=no_sleep)


async def main() -> None:
    # 1. A command that arrived is confirmed on the first look and not sent again.
    light = FakeLight(); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    assert await c.async_run("a", light, "light") is True
    assert (light.sends, light.status_requests) == (1, 1), (light.sends, light.status_requests)
    assert not c.pending("a")

    # 2. A lost command is sent again once and then confirmed.
    light = FakeLight(lose=1); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    assert await c.async_run("a", light, "light") is True
    assert light.sends == 2 and light.state["on"] is True, light.sends
    assert c.resends == {"a": 1}, c.resends

    # 3. Only what is missing is sent again.
    light = FakeLight(); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    c.expect("a", brightness=40)  # this command never left
    sent: list[dict] = []
    original = light.resend
    async def spy(device, missing):
        sent.append(dict(missing)); await original(device, missing)
    c._resend = spy
    assert await c.async_run("a", light, "light") is True
    assert sent == [{"brightness": 40}], sent

    # 4. A light that never does it: three sends in total, then failure.
    light = FakeLight(lose=99); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    assert await c.async_run("a", light, "light") is False
    assert light.sends == confirm.CONFIRM_SENDS, light.sends
    assert c.resends == {"a": confirm.CONFIRM_SENDS - 1}, c.resends
    assert light.status_requests == confirm.CONFIRM_SENDS * confirm.CONFIRM_LOOKS
    assert not c.pending("a")

    # 5. A light that stops answering counts as unconfirmed.
    light = FakeLight(answers=False); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    assert await c.async_run("a", light, "light") is False

    # 6. A newer command replaces the older one while it is being confirmed.
    light = FakeLight(lose=1); c = make(light)
    light.command({"on": True}); c.expect("a", on=True)
    async def read_then_turn_off(device, timeout):
        if light.status_requests == 0:
            light.command({"on": False}); c.expect("a", on=False)
        return await FakeLight.read_status(light, device, timeout)
    c._read_status = read_then_turn_off
    assert await c.async_run("a", light, "light") is True
    assert light.state["on"] is False and light.sends == 2, (light.state, light.sends)

    # 7. Color modes replace each other, and forgotten fields are not checked.
    c = make(FakeLight())
    c.expect("a", rgb=(255, 0, 0)); c.expect("a", kelvin=4000)
    assert c._expected["a"] == {"kelvin": 4000}
    c.expect("a", rgb=(0, 255, 0))
    assert c._expected["a"] == {"rgb": (0, 255, 0)}
    c.expect("a", brightness=50); c.forget("a", "brightness", "rgb")
    assert not c.pending("a")
    c.forget("missing", "on")

    # 8. Lights are tracked separately.
    one, two = FakeLight(), FakeLight(lose=99); c = make(one)
    one.command({"on": True}); c.expect("one", on=True); c.expect("two", on=True)
    assert await c.async_run("one", one, "one") is True
    assert c.pending("two")

    print("ALL CONFIRM CHECKS PASS")


asyncio.run(main())
