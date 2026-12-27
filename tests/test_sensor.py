"""Tests for the Mise sensors."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.mark.usefixtures("setup_integration")
async def test_today_and_overdue(hass: HomeAssistant) -> None:
    """Today counts the Today view; overdue counts past dates and deadlines."""
    today = hass.states.get("sensor.mise_today")
    assert today is not None
    assert today.state == "1"
    assert today.attributes["tasks"] == ["Call Jan"]
    assert today.attributes["unit_of_measurement"] == "tasks"

    overdue = hass.states.get("sensor.mise_overdue")
    assert overdue is not None
    assert overdue.state == "1"
    assert overdue.attributes["tasks"] == ["Tax return"]
