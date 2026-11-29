"""Binary sensors for Idaho Power."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IdahoPowerConfigEntry, IdahoPowerCoordinator
from .entity import IdahoPowerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: IdahoPowerConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([PastDue(c), AutoPay(c)])


class PastDue(IdahoPowerEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: IdahoPowerCoordinator) -> None:
        super().__init__(coordinator, "past_due")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.is_past_due

    @property
    def extra_state_attributes(self) -> dict[str, float | None]:
        return {"past_due_amount": self.coordinator.data.past_due_amount}


class AutoPay(IdahoPowerEntity, BinarySensorEntity):
    _attr_icon = "mdi:bank-transfer"

    def __init__(self, coordinator: IdahoPowerCoordinator) -> None:
        super().__init__(coordinator, "autopay")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.autopay
