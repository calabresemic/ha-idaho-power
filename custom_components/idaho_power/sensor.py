"""Sensors for Idaho Power."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import IdahoPowerData
from .coordinator import IdahoPowerConfigEntry
from .entity import IdahoPowerEntity

PARALLEL_UPDATES = 0


def _date(value: str | None) -> date | None:
    return datetime.fromisoformat(value).date() if value else None


@dataclass(frozen=True, kw_only=True)
class IdahoPowerSensorDescription(SensorEntityDescription):
    value_fn: Callable[[IdahoPowerData], Any]


def _money(key: str, attr: str, **kw: Any) -> IdahoPowerSensorDescription:
    return IdahoPowerSensorDescription(
        key=key, device_class=SensorDeviceClass.MONETARY, native_unit_of_measurement="USD",
        suggested_display_precision=2, value_fn=lambda d: getattr(d, attr), **kw)


def _day(key: str, attr: str, **kw: Any) -> IdahoPowerSensorDescription:
    return IdahoPowerSensorDescription(
        key=key, device_class=SensorDeviceClass.DATE, value_fn=lambda d: _date(getattr(d, attr)), **kw)


SENSORS: tuple[IdahoPowerSensorDescription, ...] = (
    _money("bill_to_date", "bill_to_date"),
    _money("next_bill_low", "next_bill_low"),
    _money("next_bill_high", "next_bill_high"),
    _money("balance_due", "balance_due"),
    _day("due_date", "due_date"),
    _money("last_bill", "last_bill"),
    _day("last_bill_date", "last_bill_date"),
    _money("last_year_bill", "last_year_bill"),
    _money("last_payment", "last_payment"),
    _day("last_payment_date", "last_payment_date"),
    # Meter-read dates from the latest bill PDF (already date objects)
    IdahoPowerSensorDescription(key="service_start", device_class=SensorDeviceClass.DATE,
                                value_fn=lambda d: d.service_start),
    IdahoPowerSensorDescription(key="service_end", device_class=SensorDeviceClass.DATE,
                                value_fn=lambda d: d.service_end),
    IdahoPowerSensorDescription(key="next_read", device_class=SensorDeviceClass.DATE,
                                icon="mdi:calendar-clock", value_fn=lambda d: d.next_read),
)


async def async_setup_entry(hass: HomeAssistant, entry: IdahoPowerConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(IdahoPowerSensor(entry.runtime_data, d) for d in SENSORS)


class IdahoPowerSensor(IdahoPowerEntity, SensorEntity):
    entity_description: IdahoPowerSensorDescription

    def __init__(self, coordinator, description: IdahoPowerSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)
