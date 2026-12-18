"""Casa Lopes Govee light: power, brightness, color, effects and stepped fades."""

import asyncio
import logging
from typing import Any, override

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import color as color_util
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import MAX_KELVIN, MIN_KELVIN, TRANSITION_OFF, TRANSITION_ON
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import govee_device_info
from .fade import MIN_BRIGHTNESS_PCT, ha_to_pct, plan_fade
from .session import GoveeLight as GoveeDevice

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one light entity per configured light."""

    coordinator = config_entry.runtime_data
    async_add_entities(
        GoveeLight(coordinator, device) for device in coordinator.devices
    )


class GoveeLight(
    CoordinatorEntity[GoveeBluetoothCoordinator], LightEntity, RestoreEntity
):
    """A Govee light driven over a held Bluetooth connection."""

    _attr_translation_key = "govee_light"
    _attr_has_entity_name = True
    _attr_name = None
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    # There is no fade command, so transitions are stepped by this entity.
    _attr_supported_features = LightEntityFeature.TRANSITION
    # Running software fade, and the brightness a fade-in is heading for.
    _fade_task: asyncio.Task[None] | None = None
    _fade_end_pct: int | None = None
    # Brightness to go back to after a fade-out left the light at minimum.
    _resume_brightness_pct: int | None = None

    def __init__(
        self, coordinator: GoveeBluetoothCoordinator, device: GoveeDevice
    ) -> None:
        """Initialize the light."""
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = device.fingerprint
        self._attr_device_info = govee_device_info(device)
        # Models with no known color frames are brightness only.
        self._attr_supported_color_modes = (
            {ColorMode.RGB, ColorMode.COLOR_TEMP}
            if device.color_layout
            else {ColorMode.BRIGHTNESS}
        )
        # Models with a scenes file can play effects.
        if effects := coordinator.effect_names(device):
            self._attr_effect_list = effects
            self._attr_supported_features = (
                LightEntityFeature.TRANSITION | LightEntityFeature.EFFECT
            )

    @override
    async def async_added_to_hass(self) -> None:
        """Take color and effect back from the last state; neither is reported."""
        await super().async_added_to_hass()
        device = self._device
        if device.rgb or device.kelvin or device.effect:
            return
        if (last := await self.async_get_last_state()) is None:
            return
        if (effect := last.attributes.get(ATTR_EFFECT)) in (self.effect_list or []):
            device.effect = effect
        elif not device.color_layout:
            return
        elif last.attributes.get("color_mode") == ColorMode.COLOR_TEMP:
            device.kelvin = last.attributes.get(ATTR_COLOR_TEMP_KELVIN)
        elif rgb := last.attributes.get(ATTR_RGB_COLOR):
            device.rgb = (int(rgb[0]), int(rgb[1]), int(rgb[2]))

    @property
    @override
    def color_mode(self) -> ColorMode:
        """Return the mode of the color last set from here."""
        if not self._device.color_layout:
            return ColorMode.BRIGHTNESS
        return ColorMode.COLOR_TEMP if self._device.kelvin else ColorMode.RGB

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the color last set from here."""
        return self._device.rgb

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        """Return the white temperature last set from here."""
        return self._device.kelvin

    @property
    @override
    def effect(self) -> str | None:
        """Return the effect last started from here."""
        return self._device.effect

    @property
    @override
    def available(self) -> bool:
        """Return True while the Bluetooth link to the light is up."""
        return super().available and self.coordinator.connected(self._device)

    @property
    @override
    def is_on(self) -> bool:
        """Return True if the light reports it is on."""
        return self.coordinator.is_on(self._device)

    @property
    @override
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return int((self.coordinator.brightness_pct(self._device) / 100.0) * 255.0)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on, at a brightness and with a fade if asked."""
        interrupted_target = self._cancel_fade()
        was_on = self.is_on
        current_pct = self.coordinator.brightness_pct(self._device)

        target_pct: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            target_pct = ha_to_pct(float(kwargs[ATTR_BRIGHTNESS]))
        elif not was_on and (
            turn_on_pct := self.coordinator.turn_on_brightness(self._device)
        ):
            # The light has a set level to come on at; the call gave none.
            target_pct = turn_on_pct
        elif interrupted_target is not None:
            # A fade-in was still running; finish at the level it was heading for.
            target_pct = interrupted_target
        elif not was_on and self._resume_brightness_pct is not None:
            # A fade-out left the light at minimum; go back to where it was.
            target_pct = self._resume_brightness_pct

        fade_plan: list[tuple[float, int]] = []
        transition = self._transition_seconds(kwargs, TRANSITION_ON)
        if transition > 0:
            start_pct = current_pct if was_on else MIN_BRIGHTNESS_PCT
            end_pct = target_pct
            if end_pct is None and current_pct > MIN_BRIGHTNESS_PCT:
                end_pct = current_pct
            if end_pct is not None:
                fade_plan = plan_fade(start_pct, end_pct, transition)
                if fade_plan and not was_on:
                    # Start dark, so the light does not flash at its old level.
                    await self.coordinator.set_brightness(
                        self._device, start_pct, confirm=False
                    )

        if not fade_plan and target_pct is not None:
            await self.coordinator.set_brightness(self._device, target_pct)

        if not self.is_on or not kwargs:
            await self.coordinator.turn_on(self._device)

        if ATTR_EFFECT in kwargs:
            await self.coordinator.set_effect(self._device, kwargs[ATTR_EFFECT])
        elif ATTR_RGB_COLOR in kwargs:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            await self.coordinator.set_color(self._device, (red, green, blue))
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            kelvin = int(kwargs[ATTR_COLOR_TEMP_KELVIN])
            red, green, blue = color_util.color_temperature_to_rgb(kelvin)
            await self.coordinator.set_color(
                self._device, (round(red), round(green), round(blue)), kelvin
            )

        self._resume_brightness_pct = None
        if fade_plan:
            self._start_fade(fade_plan, then_off=False)

        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off, with a fade if asked."""
        interrupted_target = self._cancel_fade()
        transition = self._transition_seconds(kwargs, TRANSITION_OFF)
        current_pct = self.coordinator.brightness_pct(self._device)
        fades = transition > 0 and self.is_on and current_pct > MIN_BRIGHTNESS_PCT

        if self._resume_brightness_pct is None:
            if interrupted_target is not None:
                # Turned off in the middle of a fade-in: remember where it was going.
                self._resume_brightness_pct = interrupted_target
            elif fades:
                self._resume_brightness_pct = current_pct

        if fades:
            self._start_fade(
                plan_fade(current_pct, MIN_BRIGHTNESS_PCT, transition), then_off=True
            )
            return

        await self.coordinator.turn_off(self._device)
        self.async_write_ha_state()

    def _transition_seconds(self, kwargs: dict[str, Any], direction: str) -> float:
        """Return the transition for a call: its own, or the light's default."""
        if ATTR_TRANSITION in kwargs:
            return max(0.0, float(kwargs[ATTR_TRANSITION]))
        return self.coordinator.default_transition(self._device, direction)

    def _cancel_fade(self) -> int | None:
        """Stop a running fade and return the level a fade-in was heading for."""
        task, self._fade_task = self._fade_task, None
        end_pct, self._fade_end_pct = self._fade_end_pct, None
        if task is None or task.done():
            return None
        task.cancel()
        return end_pct

    def _start_fade(self, plan: list[tuple[float, int]], *, then_off: bool) -> None:
        """Run a planned fade in the background."""
        self._fade_end_pct = None if then_off or not plan else plan[-1][1]
        self._fade_task = self.coordinator.config_entry.async_create_background_task(
            self.hass,
            self._async_run_fade(plan, then_off),
            name=f"Casa Lopes Govee fade {self._device.fingerprint}",
        )

    async def _async_run_fade(
        self, plan: list[tuple[float, int]], then_off: bool
    ) -> None:
        """Send the brightness steps of a fade, then switch off if asked."""
        for step, (delay, brightness_pct) in enumerate(plan, start=1):
            await asyncio.sleep(delay)
            # Only the level the fade ends on is read back from the light.
            await self.coordinator.set_brightness(
                self._device, brightness_pct, confirm=step == len(plan)
            )
            self.async_write_ha_state()
        if then_off:
            await self.coordinator.turn_off(self._device)
            self.async_write_ha_state()
        self._fade_task = None
        self._fade_end_pct = None

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop a running fade when the entity is removed."""
        self._cancel_fade()
        await super().async_will_remove_from_hass()
