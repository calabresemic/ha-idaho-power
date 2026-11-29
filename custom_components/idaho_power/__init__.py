"""Idaho Power account integration (unofficial, uses the My Account web API)."""

from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import IdahoPowerClient, new_cookie_jar
from .const import CONF_COOKIES
from .coordinator import IdahoPowerConfigEntry, IdahoPowerCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: IdahoPowerConfigEntry) -> bool:
    # Own cookie jar (sign-in keeps cookies on two hosts) on top of Home Assistant's shared
    # connector and DNS resolver. Home Assistant closes it; never close it here.
    session = async_create_clientsession(hass, cookie_jar=new_cookie_jar())
    client = IdahoPowerClient(session, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD],
                              entry.data.get(CONF_COOKIES))
    coordinator = IdahoPowerCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IdahoPowerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
