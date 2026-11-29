"""Polling coordinator for Idaho Power."""

from __future__ import annotations

import logging

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BillDates,
    IdahoPowerAuthError,
    IdahoPowerClient,
    IdahoPowerData,
    IdahoPowerError,
    IdahoPowerTwoFactorRequired,
    parse_bill_pdf,
)
from .const import CONF_COOKIES, DOMAIN, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

type IdahoPowerConfigEntry = ConfigEntry[IdahoPowerCoordinator]


def _cookie_key(cookies: list[dict]) -> set[tuple[str, str, str]]:
    return {(c["domain"], c["name"], c["value"]) for c in cookies or []}


class IdahoPowerCoordinator(DataUpdateCoordinator[IdahoPowerData]):
    """Fetches account data every few hours."""

    config_entry: IdahoPowerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: IdahoPowerConfigEntry, client: IdahoPowerClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_INTERVAL)
        self.client = client
        self._bill_dates: BillDates | None = None
        self._bill_dates_for: str | None = None  # last_bill_date the dates were read from
        self._bill_failed_for: str | None = None

    async def _async_update_data(self) -> IdahoPowerData:
        try:
            data = await self.client.async_get_data()
        except IdahoPowerTwoFactorRequired as err:
            raise ConfigEntryAuthFailed("Idaho Power needs a new authenticator code") from err
        except IdahoPowerAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (IdahoPowerError, aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Idaho Power update failed: {err}") from err
        self._save_cookies()
        await self._update_bill_dates(data)
        if self._bill_dates:
            data.service_start = self._bill_dates.service_start
            data.service_end = self._bill_dates.service_end
            data.next_read = self._bill_dates.next_read
        return data

    async def _update_bill_dates(self, data: IdahoPowerData) -> None:
        """Read the meter-read dates from the latest bill PDF, once per new bill."""
        bill = data.last_bill_date
        if not bill or not data.last_bill_url or bill in (self._bill_dates_for, self._bill_failed_for):
            return
        try:
            pdf = await self.client.async_download_bill(data.last_bill_url)
            dates = await self.hass.async_add_executor_job(parse_bill_pdf, pdf)
        except (IdahoPowerError, aiohttp.ClientError, TimeoutError, ValueError) as err:
            # Keep the other sensors working; try again after the next restart or bill.
            _LOGGER.warning("Couldn't read meter-read dates from the %s bill: %s", bill[:10], err)
            self._bill_failed_for = bill
            return
        _LOGGER.debug("Bill %s: service %s to %s, next read %s",
                      bill[:10], dates.service_start, dates.service_end, dates.next_read)
        self._bill_dates, self._bill_dates_for = dates, bill

    def _save_cookies(self) -> None:
        """Keep the stored 'remember this device' cookie current after each sign-in."""
        cookies = self.client.remembered_cookies()
        stored = self.config_entry.data.get(CONF_COOKIES, [])
        if cookies and _cookie_key(cookies) != _cookie_key(stored):
            _LOGGER.debug("Saving refreshed cookies %s", sorted(c["name"] for c in cookies))
            self.hass.config_entries.async_update_entry(
                self.config_entry, data={**self.config_entry.data, CONF_COOKIES: cookies})
