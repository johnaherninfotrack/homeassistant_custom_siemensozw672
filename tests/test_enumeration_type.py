"""An enumeration only becomes a switch or binary sensor if it has two choices.

The type used to be decided from the polled value: anything currently reading
"On" or "Off" became a switch. A three-way mode such as Off/On/Eco is "Off" at
the moment it is discovered, so it was created as a switch that could never
select Eco. The description is now always read for enumerations and the number
of choices decides.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.siemens_ozw672.api import SiemensOzw672ApiClient

OFF_ON = [{"Text": "Off", "Value": "0"}, {"Text": "On", "Value": "1"}]
OFF_ON_ECO = OFF_ON + [{"Text": "Eco", "Value": "2"}]
CZECH = [{"Text": "Vypnuto", "Value": "0"}, {"Text": "Zapnuto", "Value": "1"}]
ONE_TWO = [{"Text": "Day", "Value": "1"}, {"Text": "Night", "Value": "2"}]


def _client(enums):
    client = SiemensOzw672ApiClient(
        "192.0.2.10", "http", "user", "pw", MagicMock(), 5, 1
    )
    client.api_wrapper = AsyncMock(
        side_effect=lambda *a, **k: {
            "Description": {"Type": "Enumeration", "Enums": [dict(e) for e in enums]},
            "Result": {"Success": "true"},
        }
    )
    return client


async def _classify(client, writeable, value):
    dp = {"Id": "1438", "WriteAccess": writeable}
    data = {"1438": {"Data": {"Type": "Enumeration", "Value": value}}}
    return (await client.async_get_data_descr([dp], data))["1438"]["Description"]


@pytest.mark.parametrize(
    "enums, writeable, value, hatype",
    [
        # The reported bug: a three-way mode that currently reads "Off".
        (OFF_ON_ECO, "true", "Off", "select"),
        (OFF_ON_ECO, "true", "On", "select"),
        (OFF_ON, "true", "Off", "switch"),
        (OFF_ON, "true", "On", "switch"),
        # Not tied to the English labels.
        (CZECH, "true", "Zapnuto", "switch"),
        # Two choices, but not 0/1: the switch would write the wrong value.
        (ONE_TWO, "true", "Day", "select"),
        (OFF_ON_ECO, "false", "Off", "sensor"),
        (OFF_ON, "false", "Off", "binarysensor"),
        (CZECH, "false", "Vypnuto", "binarysensor"),
    ],
)
async def test_enumeration_type_follows_the_number_of_choices(
    enums, writeable, value, hatype
):
    description = await _classify(_client(enums), writeable, value)

    assert description["HAType"] == hatype


async def test_read_only_enumeration_description_is_always_read():
    client = _client(OFF_ON)

    await _classify(client, "false", "Off")

    client.api_wrapper.assert_awaited_once()


async def test_read_only_sensor_does_not_keep_its_choices():
    description = await _classify(_client(OFF_ON_ECO), "false", "Off")

    assert description["Enums"] == []


async def test_read_only_number_is_still_not_queried():
    client = _client(OFF_ON)
    dp = {"Id": "1960", "WriteAccess": "false"}
    data = {"1960": {"Data": {"Type": "Numeric", "Value": "1.0", "Unit": "°C"}}}

    await client.async_get_data_descr([dp], data)

    client.api_wrapper.assert_not_awaited()
