"""Config flow for Powerline Network integration.

Discovery uses HomePlug AV raw Ethernet (Layer 2) — no IP needed.
The user just clicks 'Add' and all Powerline adapters are found automatically.
"""

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.helpers import selector

try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:
    from homeassistant.data_entry_flow import FlowResult as ConfigFlowResult

from .const import (
    CONF_INTERFACE,
    CONF_HIDE_NEIGHBOURS,
    CONF_POWER_SENSORS,
    CONF_RAW_FRAMES,
    CONF_PROBE_TOKEN,
    CONF_PROBE_URL,
    CONF_SPATIAL_HUB,
    CONF_SCAN_INTERVAL,
    CONF_SIDEBAR_PANEL,
    CONF_TOPOLOGY_ALERTS,
    CONF_WEB_ACCESS,
    CONF_WEB_ACCESS_SETUP,
    CONF_WEB_ADAPTER,
    CONF_WEB_HOST,
    CONF_WEB_PASSWORD,
    CONF_WEB_REMOVE,
    DEFAULT_SPATIAL_HUB,
    DEFAULT_RAW_FRAMES,
    DEFAULT_HIDE_NEIGHBOURS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SIDEBAR_PANEL,
    DEFAULT_TOPOLOGY_ALERTS,
    DOMAIN,
    INTERFACE_AUTO,
    INTERFACE_PROBE,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    get_mac,
    normalize_mac,
)
from . import tplink_web
from .homeplug import HomeplugAV, find_interface, is_available, list_interfaces
from .remote import ProbeError, RemoteHomeplug, normalize_probe_url
from .membership import MEMBER, device_membership

_LOGGER = logging.getLogger(__name__)


class TpLinkPowerlineConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow for Powerline Network."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered: list[dict[str, Any]] = []
        self._interface: str | None = None
        self._probe: dict[str, str] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Check permissions and discover devices."""
        errors: dict[str, str] = {}

        # Abort if ANY entry for this domain already exists
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")

        available = await self.hass.async_add_executor_job(is_available)
        if not available:
            # No raw sockets here -- a probe in the adapters' segment still works.
            return await self.async_step_probe()

        candidates = await self.hass.async_add_executor_job(list_interfaces)

        if user_input is not None:
            # User confirmed — run discovery on the chosen interface
            choice = user_input.get(CONF_INTERFACE, INTERFACE_AUTO)
            if choice == INTERFACE_PROBE:
                return await self.async_step_probe()
            if choice == INTERFACE_AUTO:
                self._interface = await self.hass.async_add_executor_job(
                        find_interface)
            else:
                self._interface = choice
            if not self._interface:
                errors["base"] = "no_interface"
            else:
                # Use interface as stable unique ID — one integration per NIC
                await self.async_set_unique_id(f"powerline_{self._interface}")
                self._abort_if_unique_id_configured()

                hp = HomeplugAV(self._interface)
                try:
                    self._discovered = await self.hass.async_add_executor_job(
                        hp.discover, 8.0
                    )
                except OSError as err:
                    # The interface can vanish mid-discovery (USB dongle pulled,
                    # CAP_NET_RAW revoked): without this catch the flow dies
                    # with "Unknown error" instead of telling the user why.
                    _LOGGER.warning(
                        "Discovery on %s failed: %s", self._interface, err
                    )
                    errors["base"] = "discovery_failed"
                else:
                    if self._discovered:
                        return await self.async_step_confirm()
                    errors["base"] = "no_devices_found"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_INTERFACE, default=INTERFACE_AUTO): vol.In(
                        [INTERFACE_AUTO] + candidates + [INTERFACE_PROBE]
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_probe(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adapters in another VLAN: read them through a remote probe."""
        errors: dict[str, str] = {}

        if user_input is not None:
            url = normalize_probe_url(user_input[CONF_PROBE_URL])
            token = (user_input.get(CONF_PROBE_TOKEN) or "").strip()
            await self.async_set_unique_id(f"powerline_probe_{url}")
            self._abort_if_unique_id_configured()

            hp = RemoteHomeplug(url, token)
            try:
                await self.hass.async_add_executor_job(hp.ping)
                self._discovered = await self.hass.async_add_executor_job(
                    hp.discover, 8.0
                )
            except ProbeError as err:
                _LOGGER.debug("Probe %s failed: %s", url, err)
                errors["base"] = "probe_unreachable"
            else:
                if self._discovered:
                    self._interface = hp.interface
                    self._probe = {CONF_PROBE_URL: url, CONF_PROBE_TOKEN: token}
                    return await self.async_step_confirm()
                errors["base"] = "no_devices_found"

        return self.async_show_form(
            step_id="probe",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROBE_URL): str,
                    vol.Optional(CONF_PROBE_TOKEN, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Show discovered devices, user confirms."""
        if user_input is not None:
            for dev in self._discovered:
                dev["membership"] = device_membership(dev)
            count = sum(
                1 for dev in self._discovered
                if device_membership(dev) == MEMBER
            )
            title = "Powerline"

            return self.async_create_entry(
                title=title,
                data={
                    "interface": self._interface,
                    "devices": self._discovered,
                    "device_count": count,
                    **self._probe,
                },
            )

        # Show all detected stations, but label membership and count members
        # only. Neighbours remain available for the topology/diagnostic view.
        member_count = sum(
            1 for dev in self._discovered
            if device_membership(dev) == MEMBER
        )
        device_lines = []
        for dev in self._discovered:
            membership = device_membership(dev)
            dev["membership"] = membership
            mac = dev.get("mac", dev.get("plcmac", "?"))
            fw = dev.get("firmware_ver", "")
            tx = dev.get("tx_rate", 0)
            rx = dev.get("rx_rate", 0)
            info = f"[{membership}] MAC: {mac}"
            if fw:
                info += f" | FW: {fw}"
            if tx or rx:
                info += f" | TX:{tx} RX:{rx} Mbps"
            device_lines.append(info)

        description = "\n".join(device_lines) if device_lines else "?"

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "devices": description,
                "count": str(member_count),
            },
        )

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> "TpLinkPowerlineOptionsFlow":
        """Return options flow for this handler."""
        return TpLinkPowerlineOptionsFlow()


def web_access_entries(options: dict[str, Any]) -> list[dict[str, str]]:
    """The configured web-access targets, cleaned (#123)."""
    entries = []
    for item in options.get(CONF_WEB_ACCESS, []) or []:
        if not isinstance(item, dict):
            continue
        mac = normalize_mac(str(item.get("mac", "")))
        host = str(item.get(CONF_WEB_HOST, ""))
        if mac and host:
            entries.append({
                "mac": mac,
                CONF_WEB_HOST: host,
                CONF_WEB_PASSWORD: str(item.get(CONF_WEB_PASSWORD, "")),
            })
    return entries


# Options-flow error for each stage of the login check.
_WEB_ERRORS = {
    tplink_web.STAGE_HOST: "web_invalid_host",
    tplink_web.STAGE_CONNECT: "web_unreachable",
    tplink_web.STAGE_TIMEOUT: "web_timeout",
    tplink_web.STAGE_REFUSED: "web_refused",
    tplink_web.STAGE_NO_ROUTE: "web_no_route",
    tplink_web.STAGE_HTTP: "web_http",
    tplink_web.STAGE_TOKEN: "web_unsupported",
    tplink_web.STAGE_LOGIN: "web_login_failed",
}


# A web server answered but the login did not work: only then does a probe
# tell us something the error message cannot (#123).
_WEB_PROBE_STAGES = {tplink_web.STAGE_HTTP, tplink_web.STAGE_TOKEN}
WEB_PROBE_NOTIFICATION = "powerline_web_probe"


class TpLinkPowerlineOptionsFlow(OptionsFlow):
    """Handle Powerline Network options."""

    async def _web_probe_report(self, mac: str, user_input: dict[str, Any]) -> None:
        """Run the password-free web probe and hand the report to the user.

        The report goes to the log and to a notification the user can copy
        into an issue. It never contains the password or session values.
        """
        report = await self.hass.async_add_executor_job(
            tplink_web.probe, str(user_input.get(CONF_WEB_HOST, ""))
        )
        _LOGGER.warning("Web probe for %s:\n%s", mac, report)
        try:
            from homeassistant.components.persistent_notification import (
                async_create,
            )
        except ImportError:  # pragma: no cover - always present in HA
            return
        async_create(
            self.hass,
            "The web access check failed. This report shows what the adapter's "
            "web interface answered (no password, nothing was changed on the "
            "adapter). Please copy it into your GitHub issue:\n\n"
            f"```\n{report}\n```",
            title="Powerline: web diagnostics",
            notification_id=WEB_PROBE_NOTIFICATION,
        )

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}

    def _known_adapters(self) -> dict[str, str]:
        """MAC -> label for the adapters this entry knows."""
        devices: list[Any] = list(self.config_entry.data.get("devices", []) or [])
        hass = getattr(self, "hass", None)
        coordinator = None
        if hass is not None:
            coordinator = getattr(hass, "data", {}).get(DOMAIN, {}).get(
                getattr(self.config_entry, "entry_id", None)
            )
        if coordinator is not None:
            devices.extend(getattr(coordinator, "devices", {}).values())
        adapters: dict[str, str] = {}
        for dev in devices:
            if not isinstance(dev, dict):
                continue
            mac = get_mac(dev)
            if not mac:
                continue
            model = str(dev.get("model") or "").strip()
            adapters[mac] = f"{mac} ({model})" if model else mac
        for item in web_access_entries(self.config_entry.options):
            adapters.setdefault(item["mac"], item["mac"])
        return dict(sorted(adapters.items()))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the integration options."""
        if user_input is not None:
            data = dict(user_input)
            setup = bool(data.pop(CONF_WEB_ACCESS_SETUP, False))
            # The web-access list lives in the options too; keep it when
            # only the general options are saved.
            data[CONF_WEB_ACCESS] = web_access_entries(self.config_entry.options)
            if setup:
                self._pending = data
                return await self.async_step_web_access()
            return self.async_create_entry(title="", data=data)

        current_interval = int(
            self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        current_panel = bool(
            self.config_entry.options.get(CONF_SIDEBAR_PANEL, DEFAULT_SIDEBAR_PANEL)
        )
        current_alerts = bool(
            self.config_entry.options.get(
                CONF_TOPOLOGY_ALERTS, DEFAULT_TOPOLOGY_ALERTS
            )
        )

        current_spatial = bool(
            self.config_entry.options.get(CONF_SPATIAL_HUB, DEFAULT_SPATIAL_HUB)
        )
        current_raw_frames = bool(
            self.config_entry.options.get(CONF_RAW_FRAMES, DEFAULT_RAW_FRAMES)
        )
        current_hide_neighbours = bool(
            self.config_entry.options.get(
                CONF_HIDE_NEIGHBOURS, DEFAULT_HIDE_NEIGHBOURS
            )
        )

        current_power_sensors = list(
            self.config_entry.options.get(CONF_POWER_SENSORS, []) or []
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    ),
                    vol.Required(CONF_SIDEBAR_PANEL, default=current_panel): bool,
                    vol.Required(CONF_TOPOLOGY_ALERTS, default=current_alerts): bool,
                    vol.Required(
                        CONF_SPATIAL_HUB, default=current_spatial
                    ): bool,
                    vol.Required(
                        CONF_HIDE_NEIGHBOURS, default=current_hide_neighbours
                    ): bool,
                    vol.Required(
                        CONF_RAW_FRAMES, default=current_raw_frames
                    ): bool,
                    vol.Optional(
                        CONF_POWER_SENSORS, default=current_power_sensors
                    ): selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor", device_class="power", multiple=True
                        )
                    ),
                    vol.Optional(CONF_WEB_ACCESS_SETUP, default=False): bool,
                }
            ),
        )

    async def async_step_web_access(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optional: web access for one TP-Link Wi-Fi adapter (#123).

        The login is checked before anything is stored. The check only logs
        in -- it never reboots or changes the unit.
        """
        errors: dict[str, str] = {}
        detail = ""
        entries = web_access_entries(self.config_entry.options)
        adapters = self._known_adapters()
        if not adapters:
            # Nothing to attach web access to -- save the general options.
            return self.async_create_entry(
                title="", data={**self._pending, CONF_WEB_ACCESS: entries}
            )

        if user_input is not None:
            mac = normalize_mac(str(user_input.get(CONF_WEB_ADAPTER, "")))
            others = [e for e in entries if e["mac"] != mac]
            if user_input.get(CONF_WEB_REMOVE):
                return self.async_create_entry(
                    title="", data={**self._pending, CONF_WEB_ACCESS: others}
                )
            previous = next((e for e in entries if e["mac"] == mac), None)
            password = str(user_input.get(CONF_WEB_PASSWORD) or "")
            if not password and previous is not None:
                password = previous[CONF_WEB_PASSWORD]  # empty field = keep
            try:
                host = tplink_web.normalize_host(
                    str(user_input.get(CONF_WEB_HOST, ""))
                )
                await self.hass.async_add_executor_job(
                    tplink_web.check_login, host, password
                )
            except tplink_web.WebError as err:
                errors["base"] = _WEB_ERRORS.get(err.stage, "web_unreachable")
                detail = err.detail or err.stage
                # Never contains the password -- only stage and transport detail.
                _LOGGER.warning(
                    "Web access check for %s failed at %s: %s", mac, err.stage, err.detail
                )
                if err.stage in _WEB_PROBE_STAGES:
                    await self._web_probe_report(mac, user_input)
            else:
                others.append(
                    {"mac": mac, CONF_WEB_HOST: host, CONF_WEB_PASSWORD: password}
                )
                return self.async_create_entry(
                    title="", data={**self._pending, CONF_WEB_ACCESS: others}
                )

        default_mac = next(iter(adapters), "")
        current = next((e for e in entries if e["mac"] == default_mac), None)
        return self.async_show_form(
            step_id="web_access",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_WEB_ADAPTER, default=default_mac): vol.In(
                        adapters
                    ),
                    vol.Required(
                        CONF_WEB_HOST,
                        default=current[CONF_WEB_HOST] if current else "",
                    ): str,
                    vol.Optional(CONF_WEB_PASSWORD, default=""): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                    vol.Optional(CONF_WEB_REMOVE, default=False): bool,
                }
            ),
            errors=errors,
            description_placeholders={"detail": detail},
        )
