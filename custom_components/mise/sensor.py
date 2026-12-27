"""Sensors for the number of tasks today and overdue."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)

from .coordinator import MiseConfigEntry, MiseCoordinator, MiseData, local_today
from .entity import MiseEntity, task_titles

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


@dataclass(frozen=True, kw_only=True)
class MiseSensorEntityDescription(SensorEntityDescription):
    """Describes a Mise task-count sensor."""

    tasks_fn: Callable[[MiseData], list[dict[str, Any]]]


# Pylint does not see the fields that the dataclass inherits.
# pylint: disable=unexpected-keyword-arg
SENSORS: tuple[MiseSensorEntityDescription, ...] = (
    MiseSensorEntityDescription(
        key="today",
        translation_key="today",
        state_class=SensorStateClass.MEASUREMENT,
        tasks_fn=lambda data: data.today,
    ),
    MiseSensorEntityDescription(
        key="overdue",
        translation_key="overdue",
        state_class=SensorStateClass.MEASUREMENT,
        tasks_fn=lambda data: data.overdue(local_today()),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001  # pylint: disable=unused-argument
    entry: MiseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Mise sensors."""
    async_add_entities(
        MiseTaskCountSensor(entry.runtime_data, description) for description in SENSORS
    )


class MiseTaskCountSensor(MiseEntity, SensorEntity):
    """Number of open tasks matching a condition, with their titles as attribute."""

    entity_description: MiseSensorEntityDescription

    def __init__(
        self, coordinator: MiseCoordinator, description: MiseSensorEntityDescription
    ) -> None:
        """Count the tasks of one description."""
        super().__init__(coordinator, f"sensor_{description.key}")
        self.entity_description = description

    def _tasks(self) -> list[dict[str, Any]]:
        return self.entity_description.tasks_fn(self.coordinator.data)

    @property
    def native_value(self) -> int:
        """Number of tasks."""
        return len(self._tasks())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Titles of the tasks."""
        return {"tasks": task_titles(self._tasks())}
