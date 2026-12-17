"""Tests for the siemens_ozw672 options flow.

Home Assistant made OptionsFlow.config_entry a read-only property, so the previous
pattern of assigning `self.config_entry = config_entry` in __init__ raised

    AttributeError: property 'config_entry' of 'SiemensOzw672OptionsFlowHandler'
    object has no setter

which made the options dialog impossible to open.
"""
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.siemens_ozw672.api import (
    SiemensOzw672AuthError,
    SiemensOzw672ConnectionError,
)
from custom_components.siemens_ozw672.const import (
    CONF_HTTPRETRIES,
    CONF_HTTPTIMEOUT,
    CONF_SCANINTERVAL,
    CONF_USE_DEVICE_LONGNAME,
    DEFAULT_HTTPRETRIES,
    DEFAULT_HTTPTIMEOUT,
    DEFAULT_SCANINTERVAL,
    DOMAIN,
)

EXISTING_OPTIONS = {
    CONF_HTTPTIMEOUT: 30,
    CONF_HTTPRETRIES: 4,
    CONF_SCANINTERVAL: 120,
    CONF_USE_DEVICE_LONGNAME: True,
    "switch": True,
    "select": True,
    "number": True,
    "binary_sensor": True,
    "sensor": True,
}

CONNECTION = {
    "protocol": "http",
    "hostname": "192.0.2.10",
    "username": "someone",
    "password": "hunter2",
}
ENTRY_DATA = {**CONNECTION, "deviceid": "00FD3100033C:008600004EBF", "datapoints": []}
CLIENT = "custom_components.siemens_ozw672.config_flow.SiemensOzw672ApiClient"


def _add_entry(hass, options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=dict(ENTRY_DATA),
        options=options,
        entry_id="test_options_entry",
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_flow_opens(hass):
    """The options dialog opens instead of raising AttributeError."""
    entry = _add_entry(hass, EXISTING_OPTIONS)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"


async def test_options_flow_saves_changes(hass):
    """Submitting the form writes the new options back to the entry."""
    entry = _add_entry(hass, EXISTING_OPTIONS)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    new_options = {**CONNECTION, **EXISTING_OPTIONS, CONF_SCANINTERVAL: 300}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=new_options
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SCANINTERVAL] == 300
    # The connection details are entry data, never copied into the options.
    assert "hostname" not in result["data"]
    assert "password" not in result["data"]


async def test_options_flow_shows_the_stored_connection(hass):
    """The address and login can be seen, and changed, under Configure."""
    entry = _add_entry(hass, EXISTING_OPTIONS)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    schema = {str(key): key for key in result["data_schema"].schema}
    assert schema["protocol"].default() == CONNECTION["protocol"]
    for field in ("hostname", "username", "password"):
        assert schema[field].description["suggested_value"] == CONNECTION[field]


async def _change_connection(hass, entry, new_connection):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={**new_connection, **EXISTING_OPTIONS}
    )


async def test_options_flow_changes_the_address_and_login(hass):
    """A new IP address and password are saved into the entry's data."""
    entry = _add_entry(hass, EXISTING_OPTIONS)
    new = {**CONNECTION, "hostname": "192.0.2.99", "password": "new-password"}

    with (
        patch(f"{CLIENT}.async_get_sessionid", new=AsyncMock(return_value=True)),
        patch(
            f"{CLIENT}.async_get_sysinfo",
            new=AsyncMock(return_value={"SerialNr": "00FD3100033C"}),
        ),
    ):
        result = await _change_connection(hass, entry, new)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data["hostname"] == "192.0.2.99"
    assert entry.data["password"] == "new-password"
    assert entry.data["deviceid"] == ENTRY_DATA["deviceid"]


async def test_options_flow_does_not_contact_the_device_when_unchanged(hass):
    """Saving an unrelated option works while the OZW672 is switched off."""
    entry = _add_entry(hass, EXISTING_OPTIONS)

    with patch(
        f"{CLIENT}.async_get_sessionid", new=AsyncMock(side_effect=AssertionError)
    ):
        result = await _change_connection(hass, entry, CONNECTION)

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    "login, sysinfo, error",
    [
        (SiemensOzw672AuthError("no"), None, "auth"),
        (SiemensOzw672ConnectionError("down"), None, "cannot_connect"),
        (True, {"SerialNr": "SOMEOTHERUNIT"}, "wrong_device"),
    ],
)
async def test_options_flow_rejects_a_connection_that_does_not_work(
    hass, login, sysinfo, error
):
    """A bad login, an unreachable device or another OZW672 is not saved."""
    entry = _add_entry(hass, EXISTING_OPTIONS)
    new = {**CONNECTION, "hostname": "192.0.2.99", "password": "typo"}
    login_mock = (
        AsyncMock(side_effect=login)
        if isinstance(login, Exception)
        else AsyncMock(return_value=login)
    )

    with (
        patch(f"{CLIENT}.async_get_sessionid", new=login_mock),
        patch(f"{CLIENT}.async_get_sysinfo", new=AsyncMock(return_value=sysinfo)),
    ):
        result = await _change_connection(hass, entry, new)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert entry.data["hostname"] == CONNECTION["hostname"]
    assert entry.data["password"] == CONNECTION["password"]
    # What was typed is offered again instead of the stored values.
    schema = {str(key): key for key in result["data_schema"].schema}
    assert schema["hostname"].description["suggested_value"] == "192.0.2.99"


async def test_options_flow_with_no_existing_options(hass):
    """An entry saved before options existed falls back to the defaults.

    This is the path that reads self.config_entry, so it also guards the property
    access that previously happened in __init__.
    """
    entry = _add_entry(hass, {})

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    schema_defaults = {
        str(key): key.default()
        for key in result["data_schema"].schema
        if key.default is not vol.UNDEFINED
    }
    assert schema_defaults[CONF_HTTPTIMEOUT] == DEFAULT_HTTPTIMEOUT
    assert schema_defaults[CONF_HTTPRETRIES] == DEFAULT_HTTPRETRIES
    assert schema_defaults[CONF_SCANINTERVAL] == DEFAULT_SCANINTERVAL
