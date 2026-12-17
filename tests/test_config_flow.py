"""Config flow tests.

The central behaviour here is that a device which is already configured cannot
be added twice. Adding datapoints goes through Reconfigure, which updates the
existing entry in place so entity unique IDs - and therefore history - survive.

Before this, async_set_unique_id() was called but never paired with
_abort_if_unique_id_configured(), and the flow then called async_create_entry()
unconditionally. Re-running setup to add a datapoint created a second entry
sharing a unique ID, re-registering every entity under a new config entry ID
(#33, #35, #37).
"""
import copy
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.siemens_ozw672.api import (
    SiemensOzw672ApiClient,
    SiemensOzw672AuthError,
    SiemensOzw672ConnectionError,
)
from custom_components.siemens_ozw672.const import (
    CONF_MINOR_VERSION,
    CONF_VERSION,
    DEFAULT_OPTIONS,
    DOMAIN,
)
from tests.test_setup import ENTRY_DATA

USER_INPUT = {
    "protocol": "https",
    "hostname": "192.0.2.10",
    "username": "someone",
    "password": "hunter2",
}


def _existing_entry(hass):
    # Shaped like an entry the config flow really stored: it keeps the options
    # it was created with under "options" in its data. A deep copy, because the
    # flow works on the datapoint list it is given.
    options = {
        **DEFAULT_OPTIONS,
        "prefix_with_function": False,
        "prefix_with_opline": False,
        "use_device_longname": False,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=ENTRY_DATA["devicename"],
        data={**copy.deepcopy(ENTRY_DATA), "options": dict(options)},
        options=options,
        unique_id=ENTRY_DATA["deviceid"],
        entry_id="existing_entry",
        version=CONF_VERSION,
        minor_version=CONF_MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    return entry


async def test_user_step_shows_form(hass):
    """The flow opens on the credentials form with no errors."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}


async def test_bad_credentials_show_an_error_and_stay_on_the_form(hass):
    """A rejected login re-shows the form rather than aborting."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with patch(
        "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._test_credentials",
        new=AsyncMock(return_value="auth"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "auth"}

    # The values the user typed are kept so they only have to fix what's wrong.
    schema = {str(key): key for key in result["data_schema"].schema}
    assert schema["protocol"].default() == USER_INPUT["protocol"]
    for field in ("hostname", "username", "password"):
        assert schema[field].description["suggested_value"] == USER_INPUT[field]


@pytest.mark.parametrize(
    "failure, error",
    [
        (SiemensOzw672AuthError("refused"), "auth"),
        (SiemensOzw672ConnectionError("no answer"), "cannot_connect"),
        # Not even an answer in the OZW672 format.
        (ValueError("not json"), "cannot_connect"),
    ],
)
async def test_only_a_refused_login_is_reported_as_wrong_password(hass, failure, error):
    """An unreachable device used to be reported as "Username/Password is wrong".

    _test_credentials turned every exception into the same False, so a device
    that was switched off, disconnected or had its web server disabled looked
    like a bad password.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with patch(
        "custom_components.siemens_ozw672.config_flow.SiemensOzw672ApiClient.async_get_sessionid",
        new=AsyncMock(side_effect=failure),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


@pytest.mark.parametrize(
    "failure",
    [
        ValueError("Attempt to decode JSON with unexpected mimetype: text/html"),
        aiohttp.ClientConnectionError("Connection refused"),
        TimeoutError(),
    ],
)
async def test_login_that_gets_no_ozw672_reply_is_a_connection_error(failure):
    """A web server that is off, or is not the OZW672 API, is not an auth error."""
    response = MagicMock()
    response.json = AsyncMock(side_effect=failure)
    session = MagicMock()
    session.get = AsyncMock(
        side_effect=failure if not isinstance(failure, ValueError) else None,
        return_value=response,
    )
    client = SiemensOzw672ApiClient("192.0.2.10", "http", "u", "p", session, 1, 1)

    with pytest.raises(SiemensOzw672ConnectionError):
        await client.async_get_sessionid()


async def test_unreachable_device_reports_cannot_connect(hass):
    """Credentials accepted but discovery failing is not reported as bad auth."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with (
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._test_credentials",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._get_menutree",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._get_devices",
            new=AsyncMock(return_value=None),
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


DISCOVERED_DEVICE = {
    "Id": "1327",
    "Text": {"Long": "0.1 RVS43.345/109"},
    "Name": "RVS43.345/109",
    "LongName": "0.1 RVS43.345/109",
}

ALL_DEVICES = [
    {
        "Name": "RVS43.345/109",
        "Addr": "0.1",
        "Type": "RVS43.345/109",
        "SerialNr": "008600004EBF",
    }
]

SYSINFO = {"SerialNr": "00FD3100033C"}


def _discovery_patches():
    """Patch out every device call the first two flow steps make."""
    return (
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._test_credentials",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._get_menutree",
            new=AsyncMock(return_value={"MenuItems": [DISCOVERED_DEVICE]}),
        ),
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._get_devices",
            new=AsyncMock(return_value=ALL_DEVICES),
        ),
        patch(
            "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._get_sysinfo",
            new=AsyncMock(return_value=SYSINFO),
        ),
    )


async def test_adding_an_already_configured_device_aborts(hass):
    """The regression behind #35, and the reason HA 2026.3 warned.

    async_set_unique_id() was called but never paired with
    _abort_if_unique_id_configured(), so re-running "Add Integration" for a
    device that was already set up created a second entry sharing its unique
    ID - re-registering every entity and orphaning its history.
    """
    import json

    entry = _existing_entry(hass)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1

    p1, p2, p3, p4 = _discovery_patches()
    with p1, p2, p3, p4:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT
        )
        assert result["step_id"] == "device"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                "devicename": json.dumps(DISCOVERED_DEVICE),
                "use_device_longname": False,
                "prefix_with_function": False,
                "prefix_with_opline": False,
            },
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # Crucially: still exactly one entry, and it is the original.
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert hass.config_entries.async_entries(DOMAIN)[0].entry_id == entry.entry_id


async def test_reconfigure_offers_adding_or_removing_datapoints(hass):
    """Reconfigure asks what to change, bound to the existing entry."""
    entry = _existing_entry(hass)

    result = await entry.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.MENU
    assert set(result["menu_options"]) == {"user", "remove_datapoints"}


async def test_reconfigure_adding_datapoints_uses_the_stored_login(hass):
    """The address and login are not asked for again.

    They are already stored, so adding datapoints goes straight on to the
    device screen, using the stored values to reach the OZW672.
    """
    entry = _existing_entry(hass)
    p1, p2, p3, p4 = _discovery_patches()

    with p1 as test_credentials, p2, p3, p4:
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"next_step_id": "user"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "device"
    test_credentials.assert_awaited_once()
    assert test_credentials.await_args.args[:4] == (
        ENTRY_DATA["hostname"],
        ENTRY_DATA["protocol"],
        ENTRY_DATA["username"],
        ENTRY_DATA["password"],
    )


async def test_reconfigure_asks_again_only_if_the_stored_login_fails(hass):
    """A login that no longer works falls back to the form, filled in."""
    entry = _existing_entry(hass)

    with patch(
        "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler._test_credentials",
        new=AsyncMock(return_value="auth"),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"next_step_id": "user"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "auth"}
    schema = {str(key): key for key in result["data_schema"].schema}
    assert schema["hostname"].description["suggested_value"] == ENTRY_DATA["hostname"]


async def test_reconfigure_without_datapoints_goes_straight_to_adding(hass):
    """With nothing to remove there is nothing to choose between."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**copy.deepcopy(ENTRY_DATA), "datapoints": []},
        unique_id=ENTRY_DATA["deviceid"],
        version=CONF_VERSION,
        minor_version=CONF_MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    p1, p2, p3, p4 = _discovery_patches()

    with p1, p2, p3, p4:
        result = await entry.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "device"


async def test_reconfigure_removes_selected_datapoints_and_their_entities(hass):
    """A wrongly-created entity can be deleted: HA has no Delete for live ones."""
    from homeassistant.helpers import entity_registry as er

    second = copy.deepcopy(ENTRY_DATA["datapoints"][0])
    second.update({"Id": "1961", "OpLine": "40", "Name": "Wrong one"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            **copy.deepcopy(ENTRY_DATA),
            "datapoints": [copy.deepcopy(ENTRY_DATA["datapoints"][0]), second],
        },
        options={
            "scaninterval": 60,
            "httptimeout": 30,
            "httpretries": 2,
            "use_device_longname": False,
        },
        unique_id=ENTRY_DATA["deviceid"],
        entry_id="test_remove_entry",
        version=CONF_VERSION,
        minor_version=CONF_MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    reading = {
        "Data": {"Type": "Numeric", "Value": "1.0", "Unit": "°C"},
        "Result": {"Success": "true"},
    }

    with patch(
        "custom_components.siemens_ozw672.SiemensOzw672ApiClient.async_get_data",
        new=AsyncMock(return_value={"1960": reading, "1961": reading}),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 2

        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"next_step_id": "remove_datapoints"}
        )
        assert result["step_id"] == "remove_datapoints"
        field = next(k for k in result["data_schema"].schema if str(k) == "remove_datapoints")
        offered = result["data_schema"].schema[field].config["options"]
        assert {o["value"] for o in offered} == {"1960", "1961"}

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"remove_datapoints": ["1961"]}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert [dp["Id"] for dp in entry.data["datapoints"]] == ["1960"]
    remaining = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert [e.unique_id for e in remaining] == ["test_remove_entry_39"]


async def test_reconfigure_of_a_loaded_entry_reloads_it_through_the_update_listener(
    hass, caplog
):
    """Adding a datapoint reloads the entry once, via its update listener.

    The flow used to call async_update_reload_and_abort on an entry that already
    has an update listener, which Home Assistant reports as a bug in the
    integration ("has an update listener and should use it for scheduling a
    reload"). The listener itself also never reloaded anything.
    """
    import json

    from homeassistant.config_entries import ConfigEntryState

    new_dp = {
        "Id": "1961",
        "WriteAccess": "false",
        "Text": {"Id": "40", "Long": "Added later"},
    }
    descr = {"HAType": "sensor", "Type": "Numeric", "Unit": "°C", "Name": "Added later"}
    value = {"Data": {"Type": "Numeric", "Value": "1.0", "Unit": "°C"}, "Result": {"Success": "true"}}
    polled = {"1960": value, "1961": value}

    dhw_menu = {"Id": "1437", "Text": {"Long": "DHW"}}

    def menutree(menu_id):
        if menu_id == "1437":
            return {"MenuItems": [], "DatapointItems": [new_dp]}
        if menu_id == "1327":
            return {"MenuItems": [dhw_menu], "DatapointItems": []}
        return {"MenuItems": [DISCOVERED_DEVICE]}

    entry = _existing_entry(hass)
    flow_cls = "custom_components.siemens_ozw672.config_flow.SiemensOzw672FlowHandler"
    with (
        patch(
            "custom_components.siemens_ozw672.SiemensOzw672ApiClient.async_get_data",
            new=AsyncMock(return_value=polled),
        ),
        patch(f"{flow_cls}._test_credentials", new=AsyncMock(return_value=None)),
        patch(f"{flow_cls}._get_menutree", new=AsyncMock(side_effect=menutree)),
        patch(f"{flow_cls}._get_devices", new=AsyncMock(return_value=ALL_DEVICES)),
        patch(f"{flow_cls}._get_sysinfo", new=AsyncMock(return_value=SYSINFO)),
        patch(f"{flow_cls}._get_data", new=AsyncMock(return_value={"1961": value})),
        patch(
            f"{flow_cls}._get_data_descr",
            new=AsyncMock(return_value={"1961": {"Description": descr}}),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.update_listeners
        first_coordinator = entry.runtime_data

        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"next_step_id": "user"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                "devicename": json.dumps(DISCOVERED_DEVICE),
                "use_device_longname": False,
                "prefix_with_function": False,
                "prefix_with_opline": False,
            },
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={"menuitems": [json.dumps(dhw_menu)]},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"datapoints": [json.dumps(new_dp)]}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert "update listener" not in caplog.text
    assert [dp["Id"] for dp in entry.data["datapoints"]] == ["1960", "1961"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not first_coordinator, "entry was not reloaded"
    sensors = [s for s in hass.states.async_all() if s.entity_id.startswith("sensor.")]
    assert len(sensors) == 2


async def test_long_name_option_renames_the_device_on_reload(hass):
    """Switching the long-name option reloads the entry under the new name."""
    from homeassistant.helpers import device_registry as dr

    entry = _existing_entry(hass)
    with patch(
        "custom_components.siemens_ozw672.SiemensOzw672ApiClient.async_get_data",
        new=AsyncMock(
            return_value={
                "1960": {
                    "Data": {"Type": "Numeric", "Value": "1.0", "Unit": "°C"},
                    "Result": {"Success": "true"},
                }
            }
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "use_device_longname": True}
        )
        await hass.async_block_till_done()

    assert entry.title == ENTRY_DATA["devicelongname"]
    devices = dr.async_get(hass).devices.get_devices_for_config_entry_id(entry.entry_id)
    assert devices[0].name == ENTRY_DATA["devicelongname"]


async def test_only_one_entry_exists_after_reconfigure_flow_starts(hass):
    """Reconfigure must not add a second entry for the same device.

    Guards the specific regression behind #33/#35/#37: two entries sharing a
    unique ID, which re-registers every entity under a new config entry ID.
    """
    entry = _existing_entry(hass)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1

    await entry.start_reconfigure_flow(hass)

    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert hass.config_entries.async_entries(DOMAIN)[0].entry_id == entry.entry_id
