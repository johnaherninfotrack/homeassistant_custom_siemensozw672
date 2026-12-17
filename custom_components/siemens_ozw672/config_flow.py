"""Adds config flow for Siemens OZW672."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers import selector
from datetime import timedelta

from .api import SiemensOzw672ApiClient, SiemensOzw672AuthError
from .const import CONF_HOST
from .const import CONF_DEVICE
from .const import CONF_DEVICE_LONGNAME
from .const import CONF_DEVICE_ID
from .const import CONF_PROTOCOL
from .const import CONF_PASSWORD
from .const import CONF_USERNAME
from .const import CONF_MENUITEMS
from .const import CONF_DATAPOINTS
from .const import CONF_REMOVE_DATAPOINTS
from .const import CONF_PREFIX_FUNCTION
from .const import CONF_PREFIX_OPLINE
from .const import CONF_SCANINTERVAL
from .const import CONF_HTTPTIMEOUT
from .const import CONF_HTTPRETRIES
from .const import DOMAIN
from .const import PLATFORMS
from .const import DEFAULT_HTTPTIMEOUT
from .const import DEFAULT_HTTPRETRIES
from .const import DEFAULT_SCANINTERVAL
from .const import DEFAULT_PREFIX_FUNCTION
from .const import DEFAULT_PREFIX_OPLINE
from .const import DEFAULT_USE_DEVICE_LONGNAME
from .const import DEFAULT_OPTIONS
from .const import CONF_USE_DEVICE_LONGNAME
from .entity import async_remove_datapoints

import copy
import json

PROTOCOL_OPTIONS = [
    selector.SelectOptionDict(value="http", label="HTTP"),
    selector.SelectOptionDict(value="https", label="HTTPS")
]

# How to reach the OZW672; stored in the entry's data rather than its options.
CONNECTION_KEYS = (CONF_PROTOCOL, CONF_HOST, CONF_USERNAME, CONF_PASSWORD)



import logging
_LOGGER: logging.Logger = logging.getLogger(__package__)

class SiemensOzw672FlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for siemens_ozw672."""

    VERSION = 1
    MINOR_VERSION = 5

    def __init__(self):
        """Initialize."""
        self._errors = {}
        self._session = None
        self._client = None
        self._discovereddevices = dict()
        self._devicemenuitems = None
        self._sysinfo = None
        self._datapoints = []
        self._datapoints_descr = []
        self._deviceid = None
        self._data = None
        self._devserialnumber = ""
        self.alldevices = None
        self._options = dict(DEFAULT_OPTIONS)
        self._disablenamechoice = False
        # Set when the flow was started via Reconfigure on an existing entry;
        # None for a fresh setup.
        self._reconfigure_entry = None

    async def async_step_reconfigure(self, user_input=None):
        """Change the datapoints an existing entry is watching.

        This is how datapoints should be added: it walks the same screens as
        setup but finishes by updating the existing entry in place, so the
        config entry ID never changes.

        Adding datapoints previously meant re-running "Add Integration", which
        created a *second* entry with the same unique ID. Because entity unique
        IDs are derived from the config entry ID, that re-registered every
        entity under a new identity and orphaned its history - the cause of
        #33, #35 and #37, and what Home Assistant 2026.3 began warning about.
        """
        self._reconfigure_entry = self._get_reconfigure_entry()
        if not self._reconfigure_entry.data.get(CONF_DATAPOINTS):
            return await self.async_step_user()
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["user", "remove_datapoints"]
        )

    async def async_step_remove_datapoints(self, user_input=None):
        """Stop monitoring datapoints and delete the entities made for them.

        Home Assistant offers no Delete for an entity its integration still
        provides, so a datapoint that was created wrongly could not otherwise
        be removed from the UI.
        """
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            async_remove_datapoints(
                self.hass, entry, user_input.get(CONF_REMOVE_DATAPOINTS) or []
            )
            return self.async_abort(reason="reconfigure_successful")

        options = []
        for dp in entry.data.get(CONF_DATAPOINTS) or []:
            label = f'{dp.get("OpLine", "")} {dp.get("Name", dp.get("Id"))}'.strip()
            if dp.get("MenuItem"):
                label = f'{label} ({dp["MenuItem"]})'
            options.append(selector.SelectOptionDict(value=str(dp["Id"]), label=label))
        return self.async_show_form(
            step_id="remove_datapoints",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_REMOVE_DATAPOINTS, default=[]): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, multiple=True)
                    )
                }
            ),
        )

    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        """ First Screen - Protocol, Hostname/IP, Username, Password, and some options"""
        self._errors = {}
        if user_input is None and self._reconfigure_entry is not None:
            # Reconfigure already knows how to reach the device, so use that
            # instead of asking again. If it no longer works the form below is
            # shown with the stored values filled in, to be corrected.
            stored = self._reconfigure_entry.data
            user_input = {
                key: stored[key] for key in CONNECTION_KEYS if key in stored
            }
            # Keep the naming choices the entry already has, not the defaults.
            self._options = {**DEFAULT_OPTIONS, **self._reconfigure_entry.options}
            if len(user_input) < 4:
                return await self._show_config_form(user_input)
        if user_input is not None:
            error = await self._test_credentials(
                user_input[CONF_HOST], user_input[CONF_PROTOCOL], user_input[CONF_USERNAME], user_input[CONF_PASSWORD], DEFAULT_HTTPTIMEOUT, DEFAULT_HTTPRETRIES
            )
            if error is None:
                # Get the list of devices:
                menutree = await self._get_menutree("")
                self.alldevices = await self._get_devices()
                if menutree is None or self.alldevices is None:
                    # Credentials were accepted but the device stopped responding
                    # part-way through discovery.
                    self._errors["base"] = "cannot_connect"
                    return await self._show_config_form(user_input)
                self._discovereddevices = menutree["MenuItems"]
                self._data=user_input
                if CONF_DEVICE_ID in self._data:
                    existing_entry = self.async_entry_for_existingdevice(self._data[CONF_DEVICE_ID])
                    if existing_entry:
                        self._disablenamechoice=True
                return await self.async_step_device()
            else:
                self._errors["base"] = error
            return await self._show_config_form(user_input)
        return await self._show_config_form(user_input)

    async def async_step_device(self, user_input=None):
        self._errors = {}
        if user_input is not None:
            device=json.loads(user_input[CONF_DEVICE])
            ### Support a Customized name for the Device being monitored.
            self._data[CONF_DEVICE]=device["Name"]
            self._data[CONF_DEVICE_LONGNAME]=device["LongName"]
            self._options[CONF_PREFIX_FUNCTION]=user_input[CONF_PREFIX_FUNCTION]
            self._options[CONF_PREFIX_OPLINE]=user_input[CONF_PREFIX_OPLINE]
            self._options[CONF_USE_DEVICE_LONGNAME]=user_input[CONF_USE_DEVICE_LONGNAME]
            self._data[CONF_PREFIX_FUNCTION]=user_input[CONF_PREFIX_FUNCTION]
            self._data[CONF_PREFIX_OPLINE]=user_input[CONF_PREFIX_OPLINE]
            self._data[CONF_USE_DEVICE_LONGNAME]=user_input[CONF_USE_DEVICE_LONGNAME]
            ### Each device has a MenuTree root ID
            menutreeid=device["Id"]
            ### Get the System Info as discovery used Serial Number of the OZW672 and Serial Number of the Device.
            self._sysinfo = await self._get_sysinfo()
            self._data[CONF_DEVICE_ID]=f'{self._sysinfo["SerialNr"]}:{device["Text"]["Long"]}' #Redundant code - used as a default
            for d in self.alldevices:
                d_ident = f'{d["Addr"]} {d["Type"]}'
                if d_ident == device["Text"]["Long"]:
                    self._data[CONF_DEVICE_ID]=f'{self._sysinfo["SerialNr"]}:{d["SerialNr"]}'
            self._devserialnumber = self._data[CONF_DEVICE_ID]
            ### Support updating an existing device
            existing_entry = self.async_entry_for_existingdevice(self._data[CONF_DEVICE_ID])
            if existing_entry:
                # A copy: appending to the entry's own list would change the
                # entry behind Home Assistant's back, so saving it later looks
                # like "no change" and the update listener never fires.
                self._datapoints = copy.deepcopy(existing_entry.data.get(CONF_DATAPOINTS) or [])
                # Detect if a change to the naming has occurred and updated all.
                _LOGGER.debug(f'Found existing datapoints: {self._datapoints}')

            await self.async_set_unique_id(self._devserialnumber)
            if self._reconfigure_entry is None:
                # Setting a unique ID was never paired with this abort, so the
                # flow happily created a second entry for a device that was
                # already configured. To add datapoints to an existing device,
                # use Reconfigure on the entry instead.
                self._abort_if_unique_id_configured()
            else:
                self._abort_if_unique_id_mismatch(reason="wrong_device")
            ### Now get a list of Functions/MenuItems (ignore datapoints at this level) for this device to enable the user to select what to monitor.
            self._devicemenuitems = (await self._get_menutree(menutreeid))["MenuItems"]
            return await self.async_step_mainmenu()
        else:
            return await self._show_device_selection_form(user_input)
        return await self._show_device_selection_form(user_input)

    async def async_step_mainmenu(self, user_input=None):
        self._errors = {}
        if user_input is not None:
            self._data[CONF_MENUITEMS]=user_input[CONF_MENUITEMS]
            self._alldevicemenuitems=user_input[CONF_MENUITEMS]
            _LOGGER.debug(f"Found: CONF_MENUITEMS: {self._data[CONF_MENUITEMS]}")
            ### Now we have selected a list of Functions/MenuItems/DataPointItmes to monitor, recursively call a function to enable the user to select entities to monitor.
            return await self.async_step_submenu()
        else:
            return await self._show_mainmenu_selection_form(user_input)
        return await self._show_mainmenu_selection_form(user_input)
    

    async def async_step_submenu(self, user_input=None):
        _LOGGER.debug(f"async_step_submenu - user_input: {user_input}")
        self._errors = {}
        if user_input is not None:
            ###### WE NEED TO PROCESS SELECTED SUBMENUS HERE
            if CONF_MENUITEMS in user_input:
                for submenu in user_input[CONF_MENUITEMS]:
                    _LOGGER.debug(f'Appending {submenu} in MenuItems to discover')
                    self._alldevicemenuitems.append(submenu)
            if CONF_DATAPOINTS in user_input:
                # Get DP Data as we need this to determine type.
                all_dpdata = await self._get_data(user_input[CONF_DATAPOINTS])
                _LOGGER.debug(f'async_step_submenu **** Intial DP Data: {all_dpdata}')
                all_dpdescr = await self._get_data_descr(user_input[CONF_DATAPOINTS], all_dpdata)
                _LOGGER.debug(f'async_step_submenu **** Initial DP Descriptions: {all_dpdescr}')
                for dp in user_input[CONF_DATAPOINTS]:
                    dpjson=json.loads(dp)
                    dpdescr = all_dpdescr[dpjson["Id"]]["Description"]
                    _LOGGER.debug(f'async_step_submenu - "Id": {dpjson["Id"]},"WriteAccess": {dpjson["WriteAccess"]},"OpLine": {dpjson["Text"]["Id"]}, "Name": {dpjson["Text"]["Long"]},"MenuItem": {dpjson["MenuItem"]}, "DPDescr": {dpdescr} ')
                    self._datapoints.append({"Id": dpjson["Id"],"WriteAccess": dpjson["WriteAccess"],"OpLine": dpjson["Text"]["Id"], "Name": dpjson["Text"]["Long"],"MenuItem": dpjson["MenuItem"], "DPDescr": dpdescr })
            self._data[CONF_DATAPOINTS]=self._datapoints
            _LOGGER.debug(f"DATAPOINTS: {self._data[CONF_DATAPOINTS]}")
            if len(self._alldevicemenuitems) > 0:
                ### Recursively traverse through all menu items.
                _LOGGER.debug("****** Recursing further through menu ******")
                return await self.async_step_submenu()
            else: ### FINALLY... Create our discovered entities. ###
                self._data["options"]=self._options
                use_device_longname = self._options.get(CONF_USE_DEVICE_LONGNAME)
                if (use_device_longname == True):
                    _LOGGER.debug(f'Options: {self._options} -- Will use Device Long Name')
                    dev_title=self._data[CONF_DEVICE_LONGNAME]
                else:
                    dev_title=self._data[CONF_DEVICE]

                if self._reconfigure_entry is not None:
                    # Update the existing entry in place. The entry ID is
                    # unchanged, so every entity keeps its unique ID and its
                    # history - which is the whole point of this path.
                    update = dict(title=dev_title, data=self._data, options=self._options)
                    if self._reconfigure_entry.update_listeners:
                        # A loaded entry reloads itself from its update
                        # listener; Home Assistant objects to scheduling it here too.
                        return self.async_update_and_abort(self._reconfigure_entry, **update)
                    return self.async_update_reload_and_abort(self._reconfigure_entry, **update)

                return self.async_create_entry(
                    title=dev_title, data=self._data, options=self._options
                )
        else:
            if len(self._alldevicemenuitems) > 0:
                item = self._alldevicemenuitems.pop(0)
                _LOGGER.debug(f"Generating Config Form for item: {item} ")
                ### For each Function/MenuItem selected, list the entities available and allow the user to select what to monitor/poll
                ### Note - these could be submenus
                return await self._show_submenu_selection_form(item,user_input)
            else:
                # We are done
                return
        return await self._show_submenu_selection_form(item,user_input)


    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow handler.

        The handler takes no arguments: Home Assistant supplies the config entry via
        the inherited OptionsFlow.config_entry property. Passing it to the constructor
        has been deprecated since HA 2024.11.
        """
        return SiemensOzw672OptionsFlowHandler()

    def async_entry_for_existingdevice(self, deviceserialnumber):
        """Find an existing entry for a serialnumber."""
        for entry in self._async_current_entries():
            if entry.data.get(CONF_DEVICE_ID) == deviceserialnumber:
                return entry
        return None

    async def _show_config_form(self, user_input):
        """Show the configuration form, keeping any values already entered."""
        user_input = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
            {
                vol.Required(CONF_PROTOCOL, default=user_input.get(CONF_PROTOCOL, "http")): selector.SelectSelector(selector.SelectSelectorConfig(options=PROTOCOL_OPTIONS)),
                vol.Required(CONF_HOST, description={"suggested_value": user_input.get(CONF_HOST)}): str,
                vol.Required(CONF_USERNAME, description={"suggested_value": user_input.get(CONF_USERNAME)}): str,
                vol.Required(CONF_PASSWORD, description={"suggested_value": user_input.get(CONF_PASSWORD)}): str
            }
            ),
            errors=self._errors,
        )

    async def _show_device_selection_form(self, user_input):  # pylint: disable=unused-argument
        """Show the device selection form. """
        _LOGGER.debug("Building device list from: " + str(self._discovereddevices))
        device_list_selector = []
        for device in self._discovereddevices:
            devchannel=str(device["Text"]["Long"]).split(' ',1)[0]
            devname=str(device["Text"]["Long"]).split(' ',1)[1]
            for dev in self.alldevices:
                if dev['Addr'] == devchannel:
                    device["Name"]=dev['Name']
                else:
                    device["Name"]=devname
            device["LongName"]=str(device["Text"]["Long"])
            device_list_selector.append(selector.SelectOptionDict(value=json.dumps(device), label="Address+Device: "+str(device["Text"]["Long"] +" (Name:"+device["Name"]+")")))
        if self._disablenamechoice == False:
            schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): selector.SelectSelector(selector.SelectSelectorConfig(options=device_list_selector)),
                    vol.Required(CONF_USE_DEVICE_LONGNAME, default=self._options[CONF_USE_DEVICE_LONGNAME]): bool,
                    vol.Required(CONF_PREFIX_FUNCTION, default=self._options[CONF_PREFIX_FUNCTION]): bool,
                    vol.Required(CONF_PREFIX_OPLINE, default=self._options[CONF_PREFIX_OPLINE]): bool
                })
        else:
            schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): selector.SelectSelector(selector.SelectSelectorConfig(options=device_list_selector)),
                    vol.Required(CONF_PREFIX_FUNCTION, default=self._options[CONF_PREFIX_FUNCTION]): bool,
                    vol.Required(CONF_PREFIX_OPLINE, default=self._options[CONF_PREFIX_OPLINE]): bool
                })

        return self.async_show_form(
            step_id="device",
            data_schema=schema,
            errors=self._errors,
        )

    async def _show_mainmenu_selection_form(self, user_input):  # pylint: disable=unused-argument
        """Show the menu item selection form. """
        _LOGGER.debug("Building Menu Item list from " + str(self._devicemenuitems))
        menuitem_list_selector = []
        for menuitem in self._devicemenuitems:
            menuitem_list_selector.append(selector.SelectOptionDict(value=json.dumps(menuitem), label=menuitem["Text"]["Long"]))
        return self.async_show_form(
            step_id="mainmenu",
            data_schema=vol.Schema(
            {
                vol.Required(CONF_MENUITEMS,default=False): selector.SelectSelector(selector.SelectSelectorConfig(options=menuitem_list_selector, multiple=True))
            }
            ),
            errors=self._errors,
        )

    async def _show_submenu_selection_form(self, item, user_input):  # pylint: disable=unused-argument
        """Show the Sub Menu Itme and Data Point item selection form. """
        _LOGGER.debug(f"Building SubMenu list for item: {item} ")
        datapoint_list_selector = []
        menuitem_list_selector = []
        
        menutree_item=json.loads(item)
        menutree_id=menutree_item["Id"]
        menutree_name=menutree_item["Text"]["Long"]
        if "MenuItem" not in item:
            menutree_menulocation = menutree_name
        else:
            menutree_menulocation = menutree_item["MenuItem"] + "->" + menutree_name
        existing_menu_items = self._devicemenuitems
        existing_dp_items = self._datapoints
        
        new_all_items = await self._get_menutree(menutree_id)
        new_dp_items = new_all_items["DatapointItems"]
        new_menu_items = new_all_items["MenuItems"]

        _LOGGER.debug(f'Generating form for Submenus: {new_menu_items} and DataPoints: {new_dp_items} at menulocation: {menutree_menulocation} ')
        for menu in new_menu_items:
            menu["MenuItem"]=menutree_menulocation
            menuitem_list_selector.append(selector.SelectOptionDict(value=json.dumps(menu), label=menu["Text"]["Long"]) )

        for dp in new_dp_items:
            ### If we are already polling a variable - don't list it.
            already_exists=False
            for edp in existing_dp_items:
                if edp["Id"] == dp["Id"]:
                    already_exists=True
                    break
            ### If this is something new to monitor - add it to our Dict.
            if not already_exists:
                dp["MenuItem"]=menutree_menulocation
                datapoint_list_selector.append(selector.SelectOptionDict(value=json.dumps(dp), label=dp["Text"]["Long"]))
        this_data_schema=vol.Schema({vol.Optional(CONF_DATAPOINTS): "",vol.Optional(CONF_DATAPOINTS): ""})
        
        if len(datapoint_list_selector) == 0 and len(menuitem_list_selector) == 0:
            this_data_schema=vol.Schema(
            {
                vol.Optional(CONF_MENUITEMS): "",
                vol.Optional(CONF_DATAPOINTS): "" 
            }
            )
        elif len(datapoint_list_selector) == 0 and len(menuitem_list_selector) > 0:
            this_data_schema=vol.Schema(
            {
                vol.Optional(CONF_MENUITEMS, default=[]): selector.SelectSelector(selector.SelectSelectorConfig(options=menuitem_list_selector, multiple=True)),
                vol.Optional(CONF_DATAPOINTS): "" 
            }
            )
        elif len(datapoint_list_selector) > 0 and len(menuitem_list_selector) == 0:
            this_data_schema=vol.Schema(
                {
                vol.Optional(CONF_MENUITEMS): "",
                vol.Required(CONF_DATAPOINTS, default=[]): selector.SelectSelector(selector.SelectSelectorConfig(options=datapoint_list_selector, multiple=True))
                }
            )
        elif len(datapoint_list_selector) > 0 and len(menuitem_list_selector) > 0:
            this_data_schema=vol.Schema(
                {
                vol.Optional(CONF_MENUITEMS, default=[]): selector.SelectSelector(selector.SelectSelectorConfig(options=menuitem_list_selector, multiple=True)),
                vol.Required(CONF_DATAPOINTS, default=[]): selector.SelectSelector(selector.SelectSelectorConfig(options=datapoint_list_selector, multiple=True))
                }
            )
        _LOGGER.debug(f'Data schema: {this_data_schema}')
        return self.async_show_form(
            step_id="submenu",
            data_schema=this_data_schema,
            description_placeholders={"item_name": menutree_menulocation},
            errors=self._errors,
        )


    async def _test_credentials(self, host, protocol, username, password, timeout, retries):
        """Return None if the login works, else the error to show.

        "auth" only when the OZW672 answered and refused the login. Anything
        else - nothing listening, a timeout, an answer that is not the OZW672
        API - is "cannot_connect", so an unreachable device is not reported as
        a wrong password.
        """
        try:
            self._session = async_create_clientsession(self.hass)
            self._client = SiemensOzw672ApiClient(host, protocol, username, password, self._session, timeout, retries)
            await self._client.async_get_sessionid()
        except SiemensOzw672AuthError:
            return "auth"
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return "cannot_connect"
        return None

    async def _get_sysinfo(self):
        """Return the OZW672 system info, or None if it could not be fetched."""
        try:
            return await self._client.async_get_sysinfo()
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

    async def _get_devices(self):
        """Return the discovered device list, or None if it could not be fetched."""
        try:
            return await self._client.async_get_devices()
        except Exception as err: # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

    async def _get_menutree(self,id):
        """Return the menu tree for an id, or None if it could not be fetched."""
        try:
            return await self._client.async_get_menutree(id)
        except Exception as err: # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

    async def _get_datapoints(self,id):
        """Return the datapoints for an id, or None if they could not be fetched."""
        try:
            return await self._client.async_get_datapoints(id)
        except Exception as err: # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

    async def _get_data(self, datapoints):
        """Update data via OZW API."""
        try:
            return await self._client.async_get_data(datapoints)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

    async def _get_data_descr(self,datapoints,all_dpdata):
        """Return datapoint descriptions, or None if they could not be fetched."""
        try:
            return await self._client.async_get_data_descr(datapoints, all_dpdata)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return None

class SiemensOzw672OptionsFlowHandler(config_entries.OptionsFlow):
    """Config flow options handler for siemens_ozw672."""

    def __init__(self):
        """Initialize options flow.

        Nothing is read from the config entry here: self.config_entry is not yet
        available during construction. It is populated in async_step_init instead.
        """
        self.options = None
        # Connection values typed into a form that was then rejected.
        self._typed = {}
    async def async_step_init(self, user_input=None):  # pylint: disable=unused-argument
        """Manage the options."""
        if self.options is None:
            self.options = dict(self.config_entry.options)
            _LOGGER.debug(f'OptionsFlow - Existing options: {self.options}')
            self.conf_httptimeout = self.options.get(CONF_HTTPTIMEOUT)
            self.conf_httpretries = self.options.get(CONF_HTTPRETRIES)
            self.conf_scaninterval = self.options.get(CONF_SCANINTERVAL)
            self.conf_use_device_longname = self.options.get(CONF_USE_DEVICE_LONGNAME)
            if self.conf_httptimeout is None: self.conf_httptimeout=DEFAULT_HTTPTIMEOUT
            if self.conf_httpretries is None: self.conf_httpretries=DEFAULT_HTTPRETRIES
            if self.conf_scaninterval is None: self.conf_scaninterval=DEFAULT_SCANINTERVAL
            if self.conf_use_device_longname is None: self.conf_use_device_longname=DEFAULT_USE_DEVICE_LONGNAME
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        errors = {}
        if user_input is not None:
            connection = {key: user_input.pop(key) for key in CONNECTION_KEYS if key in user_input}
            error = await self._check_connection(connection)
            if error is None:
                self.options.update(user_input)
                _LOGGER.debug(f'Updating Options.  New Options: {self.options}')
                if any(self.config_entry.data.get(k) != v for k, v in connection.items()):
                    # The address and login live in the entry's data, not its
                    # options; changing them reloads the entry like any update.
                    self.hass.config_entries.async_update_entry(
                        self.config_entry, data={**self.config_entry.data, **connection}
                    )
                return await self._update_options()
            errors["base"] = error
            # Show what was typed rather than starting over.
            self.options.update(user_input)
            for key, value in connection.items():
                self._typed[key] = value

        data = {**self.config_entry.data, **self._typed}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROTOCOL, default=data.get(CONF_PROTOCOL, "http")): selector.SelectSelector(selector.SelectSelectorConfig(options=PROTOCOL_OPTIONS)),
                    vol.Required(CONF_HOST, description={"suggested_value": data.get(CONF_HOST)}): str,
                    vol.Required(CONF_USERNAME, description={"suggested_value": data.get(CONF_USERNAME)}): str,
                    vol.Required(CONF_PASSWORD, description={"suggested_value": data.get(CONF_PASSWORD)}): str,
                    vol.Required(CONF_HTTPTIMEOUT, default=self.options.get(CONF_HTTPTIMEOUT, self.conf_httptimeout)): int,
                    vol.Required(CONF_HTTPRETRIES, default=self.options.get(CONF_HTTPRETRIES, self.conf_httpretries)): int,
                    vol.Required(CONF_SCANINTERVAL, default=self.options.get(CONF_SCANINTERVAL, self.conf_scaninterval)): int,
                    vol.Required(CONF_USE_DEVICE_LONGNAME, default=self.options.get(CONF_USE_DEVICE_LONGNAME, self.conf_use_device_longname)): bool,
                    vol.Required("switch", default=self.options.get("switch", True)): bool,
                    vol.Required("select", default=self.options.get("select", True)): bool,
                    vol.Required("number", default=self.options.get("number", True)): bool,
                    vol.Required("binary_sensor", default=self.options.get("binary_sensor", True)): bool,
                    vol.Required("sensor", default=self.options.get("sensor", True)): bool
                }
            ),
            errors=errors,
        )

    async def _check_connection(self, connection):
        """Return None if the OZW672 accepts the connection, else an error key.

        Nothing is contacted when the address and login are unchanged, so saving
        an unrelated option never depends on the device being reachable.
        """
        if all(self.config_entry.data.get(k) == v for k, v in connection.items()):
            return None
        client = SiemensOzw672ApiClient(
            connection[CONF_HOST], connection[CONF_PROTOCOL], connection[CONF_USERNAME], connection[CONF_PASSWORD],
            async_create_clientsession(self.hass), DEFAULT_HTTPTIMEOUT, DEFAULT_HTTPRETRIES,
        )
        try:
            await client.async_get_sessionid()
            sysinfo = await client.async_get_sysinfo()
        except SiemensOzw672AuthError:
            return "auth"
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug(f'Exception: {repr(err)}')
            return "cannot_connect"
        if sysinfo is None:
            return "cannot_connect"
        if not str(self.config_entry.data.get(CONF_DEVICE_ID, "")).startswith(f'{sysinfo["SerialNr"]}:'):
            # Another OZW672 would attach this device's entities to the wrong hardware.
            return "wrong_device"
        return None

    async def _update_options(self):
        """Update config entry options."""
        _LOGGER.debug(
            "Recreating entry %s due to configuration change",
            self.config_entry.title
        )
        return self.async_create_entry(title="", data=self.options)



