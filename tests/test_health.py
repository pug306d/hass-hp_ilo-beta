"""Tests for the health sensors."""

import copy

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hp_ilo.sensor import DOMAIN

from .const import MOCK_CONFIG_FULL, MOCK_ILO_EMBEDDED_HEALTH
from .test_redfish import BASE, _mock_ilo, _setup, ribcl_fixture  # noqa: F401

UID = MOCK_CONFIG_FULL["unique_id"]
STORAGE_URL = f"{BASE}/redfish/v1/Systems/1/SmartStorage/"

# Trimmed from a StoreEasy 1650 (Gen9) with iLO 4 v2.82.
SYSTEM = {
    "Model": "StoreEasy 1650 Storage",
    "PowerState": "On",
    "Status": {"Health": "OK", "State": "Enabled"},
    "MemorySummary": {"Status": {"HealthRollUp": "OK"}, "TotalSystemMemoryGiB": 384},
    "ProcessorSummary": {"Count": 2, "Status": {"HealthRollUp": "OK"}},
}
POWER = {
    "PowerControl": [{"PowerCapacityWatts": 1600, "PowerConsumedWatts": 348}],
    "PowerSupplies": [
        {"LastPowerOutputWatts": 194, "Status": {"Health": "OK", "State": "Enabled"}},
        {"LastPowerOutputWatts": 154, "Status": {"Health": "OK", "State": "Enabled"}},
    ],
}
SMART_STORAGE = {"Name": "HpSmartStorage", "Status": {"Health": "OK"}}


def _health(hass):
    """Return the states of the health sensors by part."""
    prefix = f"{UID}_health_"
    return {
        entity.unique_id.removeprefix(prefix): hass.states.get(entity.entity_id).state
        for entity in er.async_get(hass).entities.values()
        if entity.platform == DOMAIN and entity.unique_id.startswith(prefix)
    }


def _mock_gen9(aioclient_mock, system=SYSTEM, power=POWER, storage=SMART_STORAGE):
    aioclient_mock.get(STORAGE_URL, json=storage)
    _mock_ilo(aioclient_mock, system=system, power=power)


async def test_healthy_server(hass, aioclient_mock, ribcl):
    """All parts of a real server."""
    _mock_gen9(aioclient_mock)
    await _setup(hass)

    assert _health(hass) == {
        "server": "OK",
        "fans": "OK",
        "memory": "OK",
        "power_supplies": "OK",
        "processor": "OK",
        "storage": "OK",
        "temperature": "OK",
    }


async def test_failed_parts(hass, aioclient_mock, ribcl):
    """The worst part decides, whatever comes after it."""
    system = copy.deepcopy(SYSTEM)
    system["Status"]["Health"] = "Critical"
    # Newer iLOs spell it "HealthRollup"
    system["MemorySummary"]["Status"] = {"HealthRollup": "Warning"}
    power = copy.deepcopy(POWER)
    power["PowerSupplies"][0]["Status"]["Health"] = "Critical"
    _mock_gen9(aioclient_mock, system=system, power=power)
    await _setup(hass)

    health = _health(hass)
    assert health["server"] == "Critical"
    assert health["power_supplies"] == "Critical"
    assert health["memory"] == "Warning"
    assert health["fans"] == "OK"


async def test_missing_health(hass, aioclient_mock, ribcl):
    """Parts without a health get no sensor, and a health that goes is unknown."""
    _mock_ilo(aioclient_mock)
    entry = await _setup(hass)
    assert _health(hass) == {"fans": "OK", "temperature": "OK"}

    coordinator = hass.data[DOMAIN][entry.entry_id]
    coordinator.data.health.clear()
    coordinator.async_update_listeners()
    assert _health(hass) == {"fans": STATE_UNKNOWN, "temperature": STATE_UNKNOWN}


@pytest.mark.parametrize(
    ("status", "expected"),
    [("OK", "OK"), ("Degraded", "Warning"), ("Failed", "Critical")],
)
async def test_ribcl(hass, mock_hpilo, status, expected):
    """RIBCL words are translated, and the server gets the worst of its parts."""
    health = copy.deepcopy(MOCK_ILO_EMBEDDED_HEALTH)
    health["health_at_a_glance"]["fans"]["status"] = status
    mock_hpilo.get_embedded_health.return_value = health
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG_FULL, unique_id=UID)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _health(hass) == {
        "server": expected,
        "fans": expected,
        "memory": "OK",
        "power_supplies": "OK",
        "processor": "OK",
        "storage": "OK",
        "temperature": "OK",
    }
