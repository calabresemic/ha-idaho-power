"""Config flow for Idaho Power: password, then the authenticator code if Idaho Power asks for it."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import (
    IdahoPowerAuthError,
    IdahoPowerClient,
    IdahoPowerData,
    IdahoPowerError,
    IdahoPowerTwoFactorRequired,
    new_cookie_jar,
)
from .const import CONF_COOKIES, DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"
USER_SCHEMA = vol.Schema({vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): str})
CODE_SCHEMA = vol.Schema({vol.Required(CONF_CODE): str})


class IdahoPowerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._client: IdahoPowerClient | None = None
        self._remembered: list = []
        self._username = ""
        self._password = ""

    # ------------------------------------------------------------ helpers
    async def _close(self) -> None:
        # Keep any "remember this device" cookie already earned, so a retry doesn't need a new code.
        # The session itself belongs to Home Assistant (shared connector); it is never closed here.
        if self._client is not None:
            self._remembered = self._client.remembered_cookies() or self._remembered
        self._client = None

    async def _attempt(self, step) -> tuple[IdahoPowerData | None, str | None]:
        """Run a sign-in step. Returns (data, None), (None, 'code') or (None, error_key)."""
        try:
            await step()
            return await self._client.async_get_data(), None
        except IdahoPowerTwoFactorRequired:
            return None, "code"
        except IdahoPowerAuthError as err:
            _LOGGER.warning("Idaho Power sign-in rejected: %s", err)
            return None, "invalid_code" if self._client.needs_code else "invalid_auth"
        except (IdahoPowerError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Idaho Power sign-in failed: %s", err)
            return None, "cannot_connect"

    async def _start_login(self, remembered: list | None = None) -> tuple[IdahoPowerData | None, str | None]:
        await self._close()
        session = async_create_clientsession(self.hass, cookie_jar=new_cookie_jar())
        self._client = IdahoPowerClient(session, self._username, self._password,
                                        remembered if remembered is not None else self._remembered)
        return await self._attempt(self._client.login)

    async def _finish(self, data: IdahoPowerData) -> ConfigFlowResult:
        entry_data = {CONF_USERNAME: self._username, CONF_PASSWORD: self._password,
                      CONF_COOKIES: self._client.remembered_cookies()}
        await self._close()
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=entry_data)
        await self.async_set_unique_id(str(data.account_number))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"Idaho Power {data.account_number}", data=entry_data)

    # -------------------------------------------------------------- steps
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._username, self._password = user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            data, result = await self._start_login()
            if data:
                return await self._finish(data)
            if result == "code":
                return await self.async_step_code()
            errors["base"] = result
            await self._close()
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None and self._client is not None:
            data, result = await self._attempt(lambda: self._client.submit_code(user_input[CONF_CODE]))
            if data:
                return await self._finish(data)
            errors["base"] = "invalid_code" if result in ("code", "invalid_code") else result
            if result not in ("code", "invalid_code"):
                # Anything else means the sign-in itself went wrong; start over from the password.
                await self._close()
                return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)
        return self.async_show_form(step_id="code", data_schema=CODE_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._username = entry_data[CONF_USERNAME]
        self._password = entry_data[CONF_PASSWORD]
        self._remembered = list(entry_data.get(CONF_COOKIES) or [])
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_PASSWORD):
                self._password = user_input[CONF_PASSWORD]
            data, result = await self._start_login()
            if data:
                return await self._finish(data)
            if result == "code":
                return await self.async_step_code()
            errors["base"] = result
            await self._close()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): str}),
            description_placeholders={"username": self._username},
            errors=errors,
        )
