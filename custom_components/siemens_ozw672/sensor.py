"""Sensor platform for Siemens OZW672."""
from .const import DEFAULT_NAME
from .const import DOMAIN
from .const import ICON
from .const import SENSOR
from .const import CONF_MENUITEMS
from .const import CONF_DATAPOINTS
from .const import CONF_PREFIX_FUNCTION
from .const import CONF_PREFIX_OPLINE
from .const import ICON_THERMOMETER
from .const import ICON_PERCENT
from .const import ICON_NUMERIC
from .const import ICON_POWER

from .entity import SiemensOzw672Entity, build_datapoint_configs
from homeassistant.helpers.entity import Entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfTemperature
)
from homeassistant.components.select import SelectEntity

import logging

_LOGGER: logging.Logger = logging.getLogger(__package__)

def parse_numeric(raw):
    """Parse a numeric reading from the OZW672, or None if it carries no value.

    The device pads values ("       19.8") and reports a run of dashes ("---")
    when a datapoint has no reading. Returning None makes the entity unknown
    rather than inventing a number, which would otherwise be recorded as a real
    measurement in long-term statistics.

    Note this deliberately does not use str.isnumeric(): that returns False for
    "19.8" (the decimal point disqualifies it) and for "-3", which is how
    decimals ended up truncated and sub-1.0 values read as zero.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or set(text) == {"-"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def decimal_digits(config_entry):
    """Display precision from the datapoint description, or None if absent.

    Not every datapoint returns DecimalDigits, so this must not subscript it
    directly - doing so raised KeyError inside the state machinery and silently
    froze the affected entities.
    """
    raw = (config_entry.get("DPDescr") or {}).get("DecimalDigits")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None

def _sensor_class_for(reading):
    """Pick the sensor class for a polled reading.

    Numeric datapoints are specialised by the unit the device reports; anything
    else falls back to the plain read-only sensor. The mapping is built here
    rather than at module level because the classes are defined below.
    """
    by_unit = {
        "°C": SiemensOzw672TempSensor,
        "°F": SiemensOzw672TempSensor,
        "K": SiemensOzw672TempSensor,
        "%": SiemensOzw672PercentSensor,
        "kWh": SiemensOzw672EnergySensor,
        "Wh": SiemensOzw672EnergySensor,
        "kW": SiemensOzw672PowerSensor,
        "W": SiemensOzw672PowerSensor,
    }
    data = (reading or {}).get("Data") or {}
    if data.get("Type") != "Numeric":
        return SiemensOzw672Sensor
    return by_unit.get((data.get("Unit") or "").strip(), SiemensOzw672NumberSensor)


async def async_setup_entry(hass, entry, async_add_entities):
    """Setup sensor platform."""
    coordinator = entry.runtime_data
    configs = build_datapoint_configs(entry, coordinator, "sensor")
    async_add_entities(
        _sensor_class_for(coordinator.data[dp_config["Id"]])(coordinator, dp_config)
        for dp_config in configs
    )


class SiemensOzw672Sensor(SiemensOzw672Entity):

    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672Sensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'

    @property
    def state(self):
        """Return the state of the sensor.

        This is the fallback for datapoint types with no dedicated class, most
        of which are enumerations reporting text such as "Boost heating", so the
        value is passed through as-is. For an enumeration even "---" is a state
        (the first entry of "Status heating circuit 2" is "---"), whereas for
        other types a run of dashes is the device's no-data sentinel and
        becomes None.
        """
        item=self.config_entry["Id"]
        reading=self.coordinator.data[item]["Data"]
        data=reading["Value"].strip()
        if not data:
            return None
        if reading.get("Type") != "Enumeration" and set(data) == {"-"}:
            return None
        return data

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON

    @property
    def device_class(self):
        """Return the device class of the sensor.

        None, because the datapoint type is unknown. The previous
        "siemens_ozw672__custom_device_class" was a legacy custom device class
        string, which modern Home Assistant rejects.
        """
        return None
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return None
    
    @property
    def native_unit_of_measurement(self):
        """Return the native_unit_of_measurement of the sensor."""
        return None


class SiemensOzw672TempSensor(SiemensOzw672Entity,SensorEntity):

    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672Sensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'
        

    @property
    def native_value(self):
        """Return the temperature, or None when the device reports no data."""
        item=self.config_entry["Id"]
        return parse_numeric(self.coordinator.data[item]["Data"]["Value"])

    @property
    def suggested_display_precision(self):
        """Decimal places to display, taken from the datapoint description."""
        return decimal_digits(self.config_entry)

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON_THERMOMETER

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return SensorDeviceClass.TEMPERATURE
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return SensorStateClass.MEASUREMENT
    
    @property
    def native_unit_of_measurement(self):
        """Return the native_unit_of_measurement of the sensor."""
        item=self.config_entry["Id"]
        data=self.coordinator.data[item]["Data"]["Unit"].strip()
        if data == "°C":
            return UnitOfTemperature.CELSIUS
        elif data == "°F":
            return UnitOfTemperature.FAHRENHEIT
        elif data == "K":
            return UnitOfTemperature.KELVIN
        else:
            return UnitOfTemperature.CELSIUS


class SiemensOzw672PercentSensor(SiemensOzw672Entity,SensorEntity):

    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672PercentSensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'

    @property
    def native_value(self):
        """Return the percentage, or None when the device reports no data.

        Previously returned a string like "42%", which is not a valid state for
        a MEASUREMENT sensor - the unit belongs in native_unit_of_measurement.
        """
        item=self.config_entry["Id"]
        return parse_numeric(self.coordinator.data[item]["Data"]["Value"])

    @property
    def native_unit_of_measurement(self):
        """Return the native_unit_of_measurement of the sensor."""
        return PERCENTAGE

    @property
    def suggested_display_precision(self):
        """Decimal places to display, taken from the datapoint description."""
        return decimal_digits(self.config_entry)

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON_PERCENT

    @property
    def device_class(self):
        """Return the device class of the sensor.

        There is no percentage device class; the unit alone is correct. The
        previous "siemens_ozw672__percent_device_class" was a legacy custom
        device class string, which modern Home Assistant rejects.
        """
        return None
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return SensorStateClass.MEASUREMENT

class SiemensOzw672EnergySensor(SiemensOzw672Entity,SensorEntity):

    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672EnergySensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'
        

    @property
    def native_value(self):
        """Return the reading, or None when the device reports no data."""
        item=self.config_entry["Id"]
        return parse_numeric(self.coordinator.data[item]["Data"]["Value"])

    @property
    def suggested_display_precision(self):
        """Decimal places to display, taken from the datapoint description."""
        return decimal_digits(self.config_entry)

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON_POWER

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return SensorDeviceClass.ENERGY
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return SensorStateClass.TOTAL_INCREASING
    
    @property
    def native_unit_of_measurement(self):
        """Return the native_unit_of_measurement of the sensor."""
        item=self.config_entry["Id"]
        return self.coordinator.data[item]["Data"]["Unit"].strip()

class SiemensOzw672PowerSensor(SiemensOzw672Entity,SensorEntity):

    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672PowerSensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'
        

    @property
    def native_value(self):
        """Return the reading, or None when the device reports no data."""
        item=self.config_entry["Id"]
        return parse_numeric(self.coordinator.data[item]["Data"]["Value"])

    @property
    def suggested_display_precision(self):
        """Decimal places to display, taken from the datapoint description."""
        return decimal_digits(self.config_entry)

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON_POWER

    @property
    def device_class(self):
        """Return de device class of the sensor."""
        return SensorDeviceClass.POWER
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return SensorStateClass.MEASUREMENT
    
    @property
    def native_unit_of_measurement(self):
        """Return the native_unit_of_measurement of the sensor."""
        item=self.config_entry["Id"]
        return self.coordinator.data[item]["Data"]["Unit"].strip()

class SiemensOzw672NumberSensor(SiemensOzw672Entity,SensorEntity):
    @property
    def name(self):
        """Return the name of the sensor."""
        _LOGGER.debug(f"SiemensOzw672GenericNumberSensor: Config: {self.config_entry}")
        return f'{self.config_entry["entity_prefix"]}{self.config_entry["Name"]}'
        
    @property
    def native_value(self):
        """Return the reading, or None when the device reports no data."""
        item=self.config_entry["Id"]
        return parse_numeric(self.coordinator.data[item]["Data"]["Value"])

    @property
    def suggested_display_precision(self):
        """Decimal places to display, taken from the datapoint description."""
        return decimal_digits(self.config_entry)

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICON_NUMERIC

    @property
    def device_class(self):
        """Return the device class of the sensor.

        None, because a generic numeric datapoint has no specific class. The
        previous "siemens_ozw672__number_device_class" was a legacy custom
        device class string, which modern Home Assistant rejects.
        """
        return None
    
    @property
    def state_class(self):
        """Return de device class of the sensor."""
        return SensorStateClass.MEASUREMENT
    
