"""Which probes of a Govee thermometer are in the meat."""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import GoveeConfigEntry
from .entity import GoveeThermometerEntity
from .thermometer import ThermometerListener


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one switch per probe."""
    async_add_entities(
        GoveeProbeInMeat(listener, probe)
        for listener in config_entry.runtime_data.thermometers
        for probe in listener.thermometer.probes
    )


class GoveeProbeInMeat(GoveeThermometerEntity, SwitchEntity, RestoreEntity):
    """On while a probe counts. Off leaves it out of the coldest probe.

    Kept in Home Assistant; an empty socket never counts, whatever this says.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "probe_in_meat"

    def __init__(self, listener: ThermometerListener, probe: int) -> None:
        """Initialize the switch."""
        super().__init__(listener, f"probe_{probe}_in_meat")
        self._probe = probe
        self._attr_translation_placeholders = {"probe": str(probe)}

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the choice."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state == STATE_OFF:
            self._set(False)

    @property
    @override
    def is_on(self) -> bool:
        """Return True while the probe counts."""
        return self._probe not in self._listener.cook.left_out

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Count the probe."""
        self._set(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Leave the probe out."""
        self._set(False)

    def _set(self, in_meat: bool) -> None:
        self._listener.cook.set_in_meat(self._probe, in_meat)
        self._listener.async_tell()
