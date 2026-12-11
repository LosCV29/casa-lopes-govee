"""Casa Lopes Govee light."""

import asyncio
import logging
from typing import Any, override

import voluptuous as vol

from govee_local_api import GoveeDevice, GoveeLightFeatures

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
    filter_supported_color_modes,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import TRANSITION_OFF, TRANSITION_ON
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info
from .fade import MIN_BRIGHTNESS_PCT, ha_to_pct, plan_fade

_LOGGER = logging.getLogger(__name__)

_NONE_SCENE = "none"

SERVICE_BLUETOOTH_POWER = "bluetooth_power"
ATTR_ON = "on"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Govee light setup."""

    coordinator = config_entry.runtime_data

    @callback
    def add_device(device: GoveeDevice) -> None:
        async_add_entities([GoveeLight(coordinator, device)])

    async_add_entities(
        GoveeLight(coordinator, device) for device in coordinator.devices
    )

    coordinator.async_add_discovery_listener(add_device)

    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_BLUETOOTH_POWER,
        {vol.Required(ATTR_ON): cv.boolean},
        "async_bluetooth_power",
    )


class GoveeLight(CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity):
    """Govee Light."""

    _attr_translation_key = "govee_light"
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes: set[ColorMode]
    _fixed_color_mode: ColorMode | None = None
    _attr_effect_list: list[str] | None = None
    _attr_effect: str | None = None
    _attr_supported_features: LightEntityFeature = LightEntityFeature(0)
    _last_color_state: (
        tuple[
            ColorMode | str | None,
            int | None,
            tuple[int, int, int] | tuple[int | None] | None,
        ]
        | None
    ) = None
    _supports_brightness: bool = False
    # Running software fade, and the brightness a fade-in is heading for.
    _fade_task: asyncio.Task[None] | None = None
    _fade_end_pct: int | None = None
    # Brightness to go back to after a fade-out left the light at minimum.
    _resume_brightness_pct: int | None = None

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        """Govee Light constructor."""

        super().__init__(coordinator)
        self._device = device

        self._attr_unique_id = device.fingerprint

        capabilities = device.capabilities
        color_modes = {ColorMode.ONOFF}
        if capabilities:
            if GoveeLightFeatures.COLOR_RGB & capabilities.features:
                color_modes.add(ColorMode.RGB)
            if GoveeLightFeatures.COLOR_KELVIN_TEMPERATURE & capabilities.features:
                color_modes.add(ColorMode.COLOR_TEMP)
                self._attr_max_color_temp_kelvin = device.temperature_range.max_kelvin
                self._attr_min_color_temp_kelvin = device.temperature_range.min_kelvin
            if GoveeLightFeatures.BRIGHTNESS & capabilities.features:
                color_modes.add(ColorMode.BRIGHTNESS)
                self._supports_brightness = True

            if (
                GoveeLightFeatures.SCENES & capabilities.features
                and capabilities.scenes
            ):
                self._attr_supported_features |= LightEntityFeature.EFFECT
                self._attr_effect_list = [_NONE_SCENE, *capabilities.scenes.keys()]

        if self._supports_brightness:
            # The LAN API has no fade, so transitions are stepped by this entity.
            self._attr_supported_features |= LightEntityFeature.TRANSITION

        self._attr_supported_color_modes = filter_supported_color_modes(color_modes)
        if len(self._attr_supported_color_modes) == 1:
            # If the light supports only a single color mode, set it now
            self._fixed_color_mode = next(iter(self._attr_supported_color_modes))

        self._attr_device_info = govee_device_info(coordinator, device)

    @property
    @override
    def available(self) -> bool:
        """Return if the device is reachable.

        The underlying library updates ``lastseen`` whenever the device
        replies to a status request. The coordinator polls every
        ``SCAN_INTERVAL``, so if we have not heard back within
        ``DEVICE_TIMEOUT`` we consider the device offline.
        """
        if not super().available:
            return False
        # Off Wi-Fi but controllable over Bluetooth counts as available: power
        # and brightness keep working through the Bluetooth path. Models that
        # ignore Bluetooth commands go unavailable, as they cannot be driven.
        return self.coordinator.lan_reachable(
            self._device
        ) or self.coordinator.bluetooth_controllable(self._device)

    @property
    @override
    def is_on(self) -> bool:
        """Return true if device is on (brightness above 0)."""
        return self.coordinator.is_on(self._device)

    @property
    @override
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return int((self.coordinator.brightness_pct(self._device) / 100.0) * 255.0)

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        """Return the color temperature in Kelvin."""
        return self._device.temperature_color

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the rgb color."""
        return self._device.rgb_color

    @property
    @override
    def color_mode(self) -> ColorMode:
        """Return the color mode."""
        if self._fixed_color_mode:
            # The light supports only a single color mode, return it
            return self._fixed_color_mode

        # The light supports both color temperature and RGB, determine which
        # mode the light is in
        if (
            self._device.temperature_color is not None
            and self._device.temperature_color > 0
        ):
            return ColorMode.COLOR_TEMP
        return ColorMode.RGB

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the device on."""
        interrupted_target = self._cancel_fade()
        was_on = self.is_on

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
        if transition > 0 and self._supports_brightness:
            start_pct = self.coordinator.brightness_pct(self._device) if was_on else MIN_BRIGHTNESS_PCT
            end_pct = target_pct
            if end_pct is None and self.coordinator.brightness_pct(self._device) > MIN_BRIGHTNESS_PCT:
                end_pct = self.coordinator.brightness_pct(self._device)
            if end_pct is not None:
                fade_plan = plan_fade(start_pct, end_pct, transition)
                if fade_plan and not was_on:
                    # Start dark, so the light does not flash at its old level.
                    await self.coordinator.set_brightness(
                        self._device, start_pct, confirm=False
                    )

        if not fade_plan and target_pct is not None:
            await self.coordinator.set_brightness(self._device, target_pct)

        if ATTR_RGB_COLOR in kwargs:
            self._attr_color_mode = ColorMode.RGB
            self._attr_effect = None
            self._last_color_state = None
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            await self.coordinator.set_rgb_color(self._device, red, green, blue)
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_effect = None
            self._last_color_state = None
            temperature: float = kwargs[ATTR_COLOR_TEMP_KELVIN]
            await self.coordinator.set_temperature(self._device, int(temperature))
        elif ATTR_EFFECT in kwargs:
            effect = kwargs[ATTR_EFFECT]
            if effect and self._attr_effect_list and effect in self._attr_effect_list:
                if effect == _NONE_SCENE:
                    self._attr_effect = None
                    await self._restore_last_color_state()
                else:
                    self._attr_effect = effect
                    self._save_last_color_state()
                    await self.coordinator.set_scene(self._device, effect)

        if not self.is_on or not kwargs:
            await self.coordinator.turn_on(self._device)

        self._resume_brightness_pct = None
        if fade_plan:
            self._start_fade(fade_plan, then_off=False)

        self.coordinator.async_set_active_scene(self._device, self._attr_effect)

        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the device off."""
        interrupted_target = self._cancel_fade()
        transition = self._transition_seconds(kwargs, TRANSITION_OFF)
        current_pct = self.coordinator.brightness_pct(self._device)

        if self._resume_brightness_pct is None:
            if interrupted_target is not None:
                # Turned off in the middle of a fade-in: remember where it was going.
                self._resume_brightness_pct = interrupted_target
            elif (
                transition > 0
                and self._supports_brightness
                and self.is_on
                and current_pct > MIN_BRIGHTNESS_PCT
            ):
                self._resume_brightness_pct = current_pct

        if (
            transition > 0
            and self._supports_brightness
            and self.is_on
            and current_pct > MIN_BRIGHTNESS_PCT
        ):
            self._start_fade(
                plan_fade(current_pct, MIN_BRIGHTNESS_PCT, transition), then_off=True
            )
            return

        await self.coordinator.turn_off(self._device)
        self.async_write_ha_state()

    def _transition_seconds(self, kwargs: dict[str, Any], direction: str) -> float:
        """Return the transition for a call: its own, or the device default."""
        if not self.coordinator.lan_reachable(self._device):
            # A fade is many commands; over Bluetooth each one is a connection.
            return 0.0
        if ATTR_TRANSITION in kwargs:
            return max(0.0, float(kwargs[ATTR_TRANSITION]))
        return self.coordinator.default_transition(self._device, direction)

    async def async_bluetooth_power(self, on: bool) -> None:
        """Switch the light over Bluetooth even while it is on Wi-Fi."""
        self._cancel_fade()
        await self.coordinator.async_bluetooth_power(self._device, on)
        self.async_write_ha_state()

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
            # Only the level the fade ends on is confirmed with the light.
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
    async def async_added_to_hass(self) -> None:
        """Register update callback when entity is added."""
        await super().async_added_to_hass()
        self._device.set_update_callback(self._update_callback)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Unregister update callback when entity is removed."""
        self._cancel_fade()
        self._device.set_update_callback(None)
        await super().async_will_remove_from_hass()

    @callback
    def _update_callback(self, device: GoveeDevice) -> None:
        """Handle device state updates pushed by the library."""
        self.async_write_ha_state()

    def _save_last_color_state(self) -> None:
        color_mode = self.color_mode
        self._last_color_state = (
            color_mode,
            self.brightness,
            (self.color_temp_kelvin,)
            if color_mode == ColorMode.COLOR_TEMP
            else self.rgb_color,
        )

    async def _restore_last_color_state(self) -> None:
        if self._last_color_state:
            color_mode, brightness, color = self._last_color_state
            if color:
                if color_mode == ColorMode.RGB:
                    await self.coordinator.set_rgb_color(self._device, *color)
                elif color_mode == ColorMode.COLOR_TEMP:
                    await self.coordinator.set_temperature(self._device, *color)
            if brightness:
                await self.coordinator.set_brightness(
                    self._device, int((float(brightness) / 255.0) * 100.0)
                )
            self._last_color_state = None
