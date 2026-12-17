"""Base entity for Siemens OZW672."""
import logging

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTRIBUTION,
    CONF_DEVICE,
    CONF_DEVICE_LONGNAME,
    CONF_PREFIX_FUNCTION,
    CONF_PREFIX_OPLINE,
    CONF_USE_DEVICE_LONGNAME,
    DOMAIN,
    MANUFACTURER,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)


def is_on_value(value, dp_descr=None):
    """Return True if a polled datapoint value means "on".

    The OZW672 reports RadioButton values as the display text for the device's
    language, so a non-English device sends e.g. 'Zapnuto' rather than 'On'.
    The datapoint description carries that text as the button's TextOpt1, so
    compare against it, falling back to the English 'On'.
    """
    text = str(value if value is not None else "").strip()
    on_labels = {"On"}
    descr = dp_descr or {}
    for button in descr.get("Buttons") or []:
        label = str(button.get("TextOpt1") or "").strip()
        if label:
            on_labels.add(label)
    # A two-state enumeration: the switch writes 1 for on, so that is its label.
    for enum in descr.get("Enums") or []:
        if str(enum.get("Value")) == "1":
            label = str(enum.get("Text") or "").strip()
            if label:
                on_labels.add(label)
    return text in on_labels


def device_display_name(entry):
    """Return the name the device is shown under, per the long-name option."""
    if entry.options.get(CONF_USE_DEVICE_LONGNAME) and entry.data.get(CONF_DEVICE_LONGNAME):
        return entry.data[CONF_DEVICE_LONGNAME]
    return entry.data[CONF_DEVICE]


def datapoint_identifier(dp_config):
    """Return the part of an entity's unique ID that identifies its datapoint.

    Prefer the Operating Line from the manual as the identifier: unlike the
    API's datapoint Id it survives the OZW menu tree being regenerated.
    """
    opline = str(dp_config.get("OpLine", "") or "")
    if opline.isdigit() and int(opline) > 1:
        return opline
    return f'00{dp_config.get("Id")}'


def async_remove_datapoints(hass, entry, datapoint_ids):
    """Stop monitoring datapoints and delete the entities created for them.

    Home Assistant offers no Delete for an entity its integration still provides,
    so a badly-created entity could never be removed from the UI. Dropping the
    datapoint from the entry and removing its registry entry is what makes it go.
    """
    datapoint_ids = set(datapoint_ids)
    stored = entry.data.get("datapoints") or []
    removed = [dp for dp in stored if dp.get("Id") in datapoint_ids]
    if not removed:
        return

    unique_ids = {f"{entry.entry_id}_{datapoint_identifier(dp)}" for dp in removed}
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id in unique_ids:
            registry.async_remove(entity.entity_id)

    kept = [dp for dp in stored if dp.get("Id") not in datapoint_ids]
    # The update listener reloads the entry, so it polls only what is left.
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "datapoints": kept}
    )


def build_datapoint_configs(entry, coordinator, hatype):
    """Return the entity configs this platform should create.

    Every platform used to carry its own copy of this loop - five near-identical
    blocks differing only in the HAType string. That duplication is why fixes
    landed in one file and missed the other four: the NameError in
    binary_sensor.py and the truncation bug in sensor.py were both single-file
    copies of a shared mistake.

    Yields a dict per matching datapoint, annotated with the identity and naming
    fields the entity classes expect.
    """
    configs = []
    stored = entry.data.get("datapoints") or []
    prefix_function = entry.data.get(CONF_PREFIX_FUNCTION, False)
    prefix_opline = entry.data.get(CONF_PREFIX_OPLINE, False)

    for item in coordinator.data or {}:
        dp_config = next(
            (dp for dp in stored if dp.get("Id") == item),
            None,
        )
        # A polled datapoint with no stored config is skipped. Previously the
        # loop variable simply kept its previous value, so an unmatched item
        # silently produced a duplicate of the entity before it.
        if dp_config is None:
            _LOGGER.debug("No stored config for polled datapoint %s; skipping", item)
            continue
        if (dp_config.get("DPDescr") or {}).get("HAType") != hatype:
            continue

        opline = str(dp_config.get("OpLine", "") or "")
        identifier = datapoint_identifier(dp_config)

        prefix = ""
        if prefix_function:
            prefix = f'{dp_config.get("MenuItem", "")} - '
        if prefix_opline:
            prefix = f"{prefix}{opline} "

        dp_config.update(
            {
                "entry_id": f"{entry.entry_id}_{identifier}",
                "device_id": entry.entry_id,
                "device_name": device_display_name(entry),
                "entity_prefix": prefix,
            }
        )
        configs.append(dp_config)

    return configs


class SiemensOzw672Entity(CoordinatorEntity):
    """Common behaviour for every entity this integration creates."""

    # Home Assistant composes the displayed name as "<device> <entity>", so the
    # name property below carries only the datapoint part. Without this, every
    # entity had to repeat the device name itself.
    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator, config_entry):
        super().__init__(coordinator)
        self.config_entry = config_entry

    @property
    def unique_id(self):
        """Return a unique ID to use for this entity.

        Deliberately unchanged in 0.4.0. The churn reported in #33/#35/#37 comes
        from a second config entry being created when datapoints are added, not
        from the format itself - so the reconfigure flow fixes the cause without
        rewriting anyone's registry entries and losing their history.
        """
        return self.config_entry["entry_id"]

    @property
    def device_info(self) -> DeviceInfo:
        """Return device registry information for the monitored device.

        Previously reported the integration's own version as the hardware model
        and "Siemens OZW672" as the manufacturer, so every device page showed
        model "0.3.7" made by "Siemens OZW672".
        """
        return DeviceInfo(
            identifiers={(DOMAIN, self.config_entry["device_id"])},
            name=self.config_entry["device_name"],
            manufacturer=MANUFACTURER,
            model=self.config_entry.get("device_model")
            or self.config_entry["device_name"],
        )
