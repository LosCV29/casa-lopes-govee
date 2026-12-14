"""Config flow for Casa Lopes Govee.

One entry holds every light. A new entry starts with no lights; the lights are
listed in the entry data under ``lights`` as {light id: model}.
"""

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import CONF_LIGHTS, DOMAIN


class CasaLopesGoveeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the single Casa Lopes Govee entry."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the entry on confirmation; there is only ever one."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Casa Lopes Govee", data={CONF_LIGHTS: {}})
