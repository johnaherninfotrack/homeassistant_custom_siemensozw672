"""A value written from Home Assistant is shown straight away.

After a write the integration read the datapoint back and threw the answer
away, then asked the coordinator for a refresh. Home Assistant batches such a
request for 10 seconds and the refresh then polls every datapoint one by one,
so a changed value showed up several seconds late.
"""
from unittest.mock import AsyncMock, patch

from custom_components.siemens_ozw672.api import SiemensOzw672ConnectionError
from tests.test_setup import DATAPOINT, POLLED, _entry


def _reading(value):
    return {
        "Data": {"Type": "Numeric", "Value": value, "Unit": "°C"},
        "Result": {"Success": "true"},
    }


async def _coordinator(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    with patch(
        "custom_components.siemens_ozw672.SiemensOzw672ApiClient.async_get_data",
        new=AsyncMock(return_value=POLLED),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry.runtime_data


async def test_written_value_replaces_the_old_one_without_a_full_poll(hass):
    coordinator = await _coordinator(hass)
    other = {"2000": _reading("5.0")}
    coordinator.data = {**coordinator.data, **other}
    get_data = AsyncMock(return_value={"1960": _reading("20.5")})

    with (
        patch.object(coordinator.api, "async_write_data", new=AsyncMock()) as write,
        patch.object(coordinator.api, "async_get_data", new=get_data),
        patch.object(coordinator, "async_request_refresh", new=AsyncMock()) as refresh,
    ):
        await coordinator.async_write_and_show(DATAPOINT, "20.5")

    write.assert_awaited_once_with(DATAPOINT, "20.5")
    # Only the written datapoint was read, and nothing was queued for later.
    get_data.assert_awaited_once()
    refresh.assert_not_awaited()
    assert coordinator.data["1960"]["Data"]["Value"] == "20.5"
    assert coordinator.data["2000"] == other["2000"]


async def test_entities_are_told_about_the_new_value(hass):
    coordinator = await _coordinator(hass)
    seen = []
    coordinator.async_add_listener(lambda: seen.append(coordinator.data["1960"]))

    with (
        patch.object(coordinator.api, "async_write_data", new=AsyncMock()),
        patch.object(
            coordinator.api,
            "async_get_data",
            new=AsyncMock(return_value={"1960": _reading("20.5")}),
        ),
    ):
        await coordinator.async_write_and_show(DATAPOINT, "20.5")

    assert seen and seen[-1]["Data"]["Value"] == "20.5"


async def test_failed_read_back_falls_back_to_a_refresh(hass):
    """The write already succeeded, so a failed read-back is not an error."""
    coordinator = await _coordinator(hass)

    with (
        patch.object(coordinator.api, "async_write_data", new=AsyncMock()),
        patch.object(
            coordinator.api,
            "async_get_data",
            new=AsyncMock(side_effect=SiemensOzw672ConnectionError("down")),
        ),
        patch.object(coordinator, "async_request_refresh", new=AsyncMock()) as refresh,
    ):
        await coordinator.async_write_and_show(DATAPOINT, "20.5")

    refresh.assert_awaited_once()
