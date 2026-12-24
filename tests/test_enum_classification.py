"""Tests for classifying read-only Enumeration datapoints (issue #46).

A multi-state status that happened to read 'Off' during discovery was set up as
a binary sensor. The full list of states now decides.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.siemens_ozw672.api import SiemensOzw672ApiClient


def _description(*texts):
    return {
        "Description": {
            "Type": "Enumeration",
            "Name": "Status",
            "Enums": [{"Text": text, "Value": str(i)} for i, text in enumerate(texts)],
        },
        "Result": {"Success": "true"},
    }


async def _classify(value, description, force=False):
    client = SiemensOzw672ApiClient("192.0.2.10", "https", "u", "p", MagicMock(), 30, 1)
    data = {"1886": {"Data": {"Type": "Enumeration", "Value": value, "Unit": ""}}}
    with patch.object(client, "api_wrapper", new=AsyncMock(return_value=description)):
        result = await client.async_get_data_descr(
            [{"Id": "1886", "WriteAccess": "false"}], data, force
        )
    return result["1886"]["Description"]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    "value, texts, expected",
    [
        ("Off", ("---", "Off", "Heating mode comfort"), "sensor"),
        ("On", ("Off", "On", "Eco"), "sensor"),
        ("Off", ("Off", "On"), "binarysensor"),
        ("On", ("---", "Off", "On", ""), "binarysensor"),
    ],
)
async def test_all_states_decide_the_type(value, texts, expected, force):
    descr = await _classify(value, _description(*texts), force)
    assert descr["HAType"] == expected
    assert descr["Enums"] == []


async def test_failed_description_read_keeps_the_datapoint():
    """If the states can't be read, fall back to judging by the current value."""
    failed = {"Result": {"Success": "false"}}
    descr = await _classify("Off", failed)
    assert descr["HAType"] == "binarysensor"
