"""Offline check of the cook: target, clock, coldest probe, rate, ready time.

Run with a Python that has Home Assistant installed:

    python tests/check_cook.py <folder that contains casa_lopes_govee>

Feeds whole-degree Celsius readings, as the real probes give, through the real
listener with a clock moved by hand, and adds the real entities to a Home
Assistant core. Nothing is heard or sent over Bluetooth here.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import logging
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])

from homeassistant.config_entries import ConfigEntries  # noqa: E402
from homeassistant.core import HomeAssistant, State  # noqa: E402
from homeassistant.helpers import (  # noqa: E402
    device_registry as dr,
    entity_registry as er,
    frame,
    restore_state as rs,
)
from homeassistant.helpers.entity_platform import EntityPlatform  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from casa_lopes_govee import binary_sensor, button, number, sensor, switch  # noqa: E402
from casa_lopes_govee.thermometer import (  # noqa: E402
    GoveeThermometer,
    ThermometerFrame,
    ThermometerListener,
)

START = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
clock = [START]
dt_util.utcnow = lambda time_zone=UTC: clock[0]


def f(celsius: float) -> float:
    return celsius * 1.8 + 32


def hear(listener, temps: dict[int, float | None]) -> None:
    listener.async_apply(ThermometerFrame(battery=90, temperatures=temps))


def cook_check(hass) -> None:
    thermometer = GoveeThermometer(address="AA:BB:CC:DD:EE:FF", sku="H5055")
    listener = ThermometerListener(hass, thermometer)
    cook = listener.cook
    assert cook.coldest_temperature() is None and cook.problem() is None

    # 1. The coldest probe leaves out empty sockets and probes switched off.
    hear(listener, {1: 10, 2: 8, 3: 5, 4: None, 5: 12, 6: 21})
    assert (cook.coldest_probe(), cook.coldest_temperature()) == (3, 5)
    cook.set_in_meat(3, False)
    assert (cook.coldest_probe(), cook.probes_counted()) == (2, [1, 2, 5, 6])
    cook.set_in_meat(3, True)
    print("1 coldest probe")

    # Only three probes stay in for the roast.
    hear(listener, {4: None, 5: None, 6: None})

    # 2. A steady 18 F/h roast: rate and ready time from whole-degree readings.
    cook.start()
    assert cook.minutes() == 0
    begun = clock[0]
    cook.target_f = 175
    really_ready = begun + timedelta(hours=((175 - 32) / 1.8 - 5) / 10)
    worst_rate = worst_ready = 0
    for minute in range(1, 8 * 60):
        clock[0] = begun + timedelta(minutes=minute)
        true = 5 + 10 * minute / 60
        hear(listener, {1: int(true) + 4, 2: int(true) + 3, 3: int(true)})
        if minute < 15:
            assert cook.rate_f_per_hour() is None and cook.ready_at() is None
        elif minute >= 31 and int(true) < 79:
            worst_rate = max(worst_rate, abs(cook.rate_f_per_hour() - 18))
            if minute > 240:
                off = abs((cook.ready_at() - really_ready).total_seconds()) / 60
                worst_ready = max(worst_ready, off)
    print(f"2 steady roast: rate within {worst_rate} F/h, "
          f"ready time within {worst_ready:.0f} min after hour 4")
    assert worst_rate <= 3 and worst_ready <= 40
    assert cook.minutes() == 8 * 60 - 1
    assert f(cook.coldest_temperature()) >= 175 and cook.ready_at() is None
    cook.start()
    assert cook.started == begun, "a second press must not reset the clock"

    # 3. Stall: no rise, no ready time.
    cook.target_f = 200
    for _ in range(40):
        clock[0] += timedelta(minutes=1)
        hear(listener, {1: 90, 2: 90, 3: 84})
    assert cook.rate_f_per_hour() == 0 and cook.ready_at() is None
    print("3 stall gives rate 0 and no ready time")

    # 4. Problems: a probe lost, left out on purpose, silence, end.
    assert cook.problem() is None, cook.problem()
    hear(listener, {3: None})
    assert cook.problem() == "No reading from probe 3"
    cook.set_in_meat(3, False)
    assert cook.problem() is None
    listener._async_went_silent(None)
    assert cook.problem() == "Thermometer is silent"
    hear(listener, {1: 90})
    assert cook.problem() == "No reading from probe 2"
    hear(listener, {2: 90})
    assert cook.problem() is None
    listener._async_went_silent(None)
    cook.end()
    assert cook.problem() is None and cook.minutes() is None
    print("4 problems")
    listener.stop()


async def add_all(hass, listener) -> list:
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(devices=[], thermometers=[listener])
    )
    entities = []
    for module in (sensor, switch, number, button, binary_sensor):
        name = module.__name__.rsplit(".", 1)[1]
        batch = []
        await module.async_setup_entry(hass, entry, lambda new, b=batch: b.extend(new))
        for entity in batch:
            # A device needs a real config entry, which this check has not got.
            entity._attr_device_info = None
        platform = EntityPlatform(
            hass=hass,
            logger=logging.getLogger("check"),
            domain=name,
            platform_name="casa_lopes_govee",
            platform=None,
            scan_interval=timedelta(seconds=30),
            entity_namespace=None,
        )
        platform.async_prepare()
        await platform.async_add_entities(batch)
        entities += batch
    await hass.async_block_till_done()
    return entities


async def main() -> None:
    hass = HomeAssistant(tempfile.mkdtemp())
    frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    dr.async_setup(hass)
    await asyncio.gather(
        hass.config_entries.async_initialize(),
        dr.async_load(hass),
        er.async_load(hass),
    )
    await rs.async_load(hass)
    cook_check(hass)

    # 5. Real entities write real states; a running cook survives a restart.
    begun = clock[0] - timedelta(minutes=95)
    uid = "AA:BB:CC:DD:EE:FF"
    registry = er.async_get(hass)
    ids = {
        key: registry.async_get_or_create(
            domain, "casa_lopes_govee", f"{uid}_{key}", suggested_object_id=f"mt_{key}"
        ).entity_id
        for domain, key in (
            ("sensor", "cook_started"),
            ("number", "target_temperature"),
            ("switch", "probe_4_in_meat"),
        )
    }
    data = rs.async_get(hass)
    for entity_id, state, extra in (
        (ids["cook_started"], begun.isoformat(), {
            "native_value": {"__type": "<class 'datetime.datetime'>",
                             "isoformat": begun.isoformat()},
            "native_unit_of_measurement": None}),
        (ids["target_temperature"], "165", {
            "native_max_value": 210, "native_min_value": 100, "native_step": 1,
            "native_unit_of_measurement": "°F", "native_value": 165.0}),
        (ids["probe_4_in_meat"], "off", None),
    ):
        data.last_states_by_entity_registry_id[
            registry.async_get(entity_id).id
        ] = rs.StoredState(
            State(entity_id, state),
            rs.RestoredExtraData(extra) if extra else None,
            clock[0],
        )
    listener = ThermometerListener(
        hass, GoveeThermometer(address="AA:BB:CC:DD:EE:FF", sku="H5055")
    )
    entities = await add_all(hass, listener)
    assert all(hass.states.get(e.entity_id) for e in entities)
    assert len({e.unique_id for e in entities}) == len(entities) == 23, len(entities)
    cook = listener.cook
    assert cook.started == begun and cook.target_f == 165 and cook.left_out == {4}
    hear(listener, {1: 70, 2: 71, 3: 72, 4: 20})
    by_key = {e.unique_id.removeprefix(uid + "_"): e for e in entities}
    get = lambda key: hass.states.get(by_key[key].entity_id)  # noqa: E731
    assert get("cook_time").state == "95", get("cook_time")
    assert get("coldest_probe").attributes["probe"] == 1
    assert get("cook_problem").state == "off"
    await by_key["end_cook"].async_press()
    assert get("cook_time").state == "unknown"
    await by_key["start_cook"].async_press()
    assert get("cook_time").state == "0"
    await by_key["probe_4_in_meat"].async_turn_on()
    assert get("coldest_probe").attributes["probe"] == 4
    print("5 entities, restore, buttons, switches")

    # 6. Every translation key used has a name.
    names = json.loads(
        (Path(sys.argv[1]) / "casa_lopes_govee/translations/en.json").read_text("utf-8")
    )["entity"]
    for entity in entities:
        if entity.translation_key:
            domain = entity.entity_id.split(".")[0]
            assert names[domain][entity.translation_key]["name"], entity
    print("6 names")
    listener.stop()
    await hass.async_stop(force=True)
    print("ALL COOK CHECKS PASS")


asyncio.run(main())
