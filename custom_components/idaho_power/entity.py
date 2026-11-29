"""Base entity for Idaho Power."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import IdahoPowerCoordinator


class IdahoPowerEntity(CoordinatorEntity[IdahoPowerCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: IdahoPowerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        acct = coordinator.data.account_number
        self._attr_unique_id = f"{acct}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(acct))},
            name="Idaho Power",
            manufacturer="Idaho Power",
            model=coordinator.data.address,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://tools.idahopower.com/MyAccount",
        )
