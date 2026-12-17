"""Powerline Network integration for Home Assistant.

Communicates with Powerline adapters via HomePlug AV Management Messages
(raw Ethernet, Ethertype 0x88E1) and MEDIAXTREAM (Ethertype 0x8912).
No IP address needed -- works with pure PLC adapters that are invisible
to the router.

Supports: TP-Link, FRITZ!Powerline, devolo, and other HomePlug AV adapters.

Requires: CAP_NET_RAW capability or running HA as root.
"""

import logging
import re
from datetime import timedelta
from pathlib import Path

import voluptuous as vol

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import (
    CONF_PROBE_TOKEN,
    CONF_PROBE_URL,
    CONF_POWER_SENSORS,
    CONF_RAW_FRAMES,
    CONF_HIDE_NEIGHBOURS,
    CONF_SPATIAL_HUB,
    CONF_SCAN_INTERVAL,
    CONF_SIDEBAR_PANEL,
    CONF_TOPOLOGY_ALERTS,
    DEFAULT_SPATIAL_HUB,
    DEFAULT_RAW_FRAMES,
    DEFAULT_HIDE_NEIGHBOURS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SIDEBAR_PANEL,
    DEFAULT_TOPOLOGY_ALERTS,
    DOMAIN,
    FRONTEND_BASE_URL,
    NETWORK_DEVICE_ID,
    PANEL_URL_PATH,
    PLATFORMS,
    TOPOLOGY_CARD_URL,
    TOPOLOGY_PANEL_URL,
    get_mac,
)
from .alert_translations import async_preload_catalogs
from .config_flow import web_access_entries
from .coordinator import TpLinkPowerlineCoordinator
from .homeplug import is_available
from .membership import UNKNOWN, device_membership, restore_legacy_membership
from .registry import device_for_mac

_LOGGER = logging.getLogger(__name__)

# hass.data flags so the websocket command and the card resource are
# registered exactly once, no matter how many config entries exist.
_DATA_WS_REGISTERED = f"{DOMAIN}_ws_registered"
_DATA_FRONTEND_REGISTERED = f"{DOMAIN}_frontend_registered"
_DATA_FRONTEND_VERSION = f"{DOMAIN}_frontend_version"
_DATA_PANEL_REGISTERED = f"{DOMAIN}_panel_registered"
# Dashboard layout (user-placed adapter positions + floor-plan background),
# keyed by config entry id. Cached in memory and persisted via a Store.
_DATA_LAYOUT = f"{DOMAIN}_layout"
_DATA_LAYOUT_STORE = f"{DOMAIN}_layout_store"
# Spatial Hub provider registration, per entry.
_DATA_SPATIAL = f"{DOMAIN}_spatial"

# Guard for the floor-plan data URL so a stray upload can't bloat .storage.
MAX_BACKGROUND_BYTES = 4 * 1024 * 1024

# The floor plan is rendered into the card's SVG markup, so only base64 raster
# image data URLs (what the card's uploader produces) may be stored. Anything
# else - quotes, javascript: or remote URLs - is rejected. The card applies the
# same rule when rendering, which also covers values stored before this check.
BACKGROUND_DATA_URL_RE = re.compile(
    r"data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}"
)


def _persist_discovered_devices(
    hass: HomeAssistant, entry: ConfigEntry, devices: list[dict]
) -> None:
    """Remember discovered adapters so offline devices survive HA restarts (#15).

    Only stable identity/display fields are stored. Live rates and the online
    marker are rebuilt by the next discovery, never restored as stale state.
    Known entries are kept in sync when discovery changes their membership or
    same_network flag (#21); missing data never changes a stored entry.
    """
    stored = entry.data.get("devices", [])
    if not isinstance(stored, list):
        _LOGGER.warning(
            "Powerline device list for entry %s is not a list; discoveries not persisted",
            entry.entry_id,
        )
        return

    known_index: dict[str, int] = {}
    for index, stored_device in enumerate(stored):
        if isinstance(stored_device, dict):
            mac = get_mac(stored_device)
            if mac and mac not in known_index:
                known_index[mac] = index

    updated = list(stored)
    changed = False
    additions: list[dict] = []
    added_macs: set[str] = set()
    for device in devices:
        if not isinstance(device, dict):
            continue
        mac = get_mac(device)
        if not mac or mac in added_macs:
            continue

        membership = device_membership(device)
        same_network = device.get("same_network")

        if mac in known_index:
            index = known_index[mac]
            current = updated[index]
            refreshed = dict(current)
            # An unknown result carries no evidence; it must not overwrite a
            # stored member (e.g. an own adapter that is offline right now).
            if membership != UNKNOWN:
                refreshed["membership"] = membership
            if isinstance(same_network, bool):
                refreshed["same_network"] = same_network
            if refreshed != current:
                updated[index] = refreshed
                changed = True
            continue

        # Do not persist poll data such as tx/rx rates or _online. Those values
        # are runtime observations and must be refreshed after a restart.
        snapshot = {
            "mac": mac,
            "membership": membership,
        }
        if isinstance(same_network, bool):
            snapshot["same_network"] = same_network
        for key in ("manufacturer", "model", "firmware_ver"):
            value = device.get(key)
            if isinstance(value, str) and value:
                snapshot[key] = value
        additions.append(snapshot)
        added_macs.add(mac)
        changed = True

    if changed:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, "devices": [*updated, *additions]},
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Powerline Network from a config entry."""
    interface = entry.data.get("interface")
    stored_devices = entry.data.get("devices", [])
    initial_devices = restore_legacy_membership(stored_devices)
    if initial_devices != stored_devices:
        # Before membership tracking, persisted devices were necessarily
        # known local adapters. Persist the one-time backfill so a restart
        # does not have to infer it again. Fresh same_network=False evidence
        # from discovery still overrides this legacy fallback.
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "devices": initial_devices}
        )
    scan_interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

    hp = None
    probe_url = entry.data.get(CONF_PROBE_URL)
    if probe_url:
        from .remote import RemoteHomeplug

        hp = RemoteHomeplug(probe_url, entry.data.get(CONF_PROBE_TOKEN))
    elif not is_available():
        _LOGGER.error(
            "HomePlug AV raw sockets not available. "
            "Home Assistant needs CAP_NET_RAW capability. "
            "For HAOS: install as add-on with host network. "
            "For Docker: use --cap-add=NET_RAW --network=host. "
            "For venv: sudo setcap cap_net_raw+ep $(readlink -f $(which python3))"
        )
        return False

    coordinator = TpLinkPowerlineCoordinator(
        hass,
        interface,
        initial_devices,
        scan_interval=scan_interval,
        hp=hp,
        raw_frames_enabled=bool(entry.options.get(CONF_RAW_FRAMES, DEFAULT_RAW_FRAMES)),
    )
    coordinator.power_sensors = list(
        entry.options.get(CONF_POWER_SENSORS, []) or []
    )
    coordinator.hide_neighbours = bool(
        entry.options.get(CONF_HIDE_NEIGHBOURS, DEFAULT_HIDE_NEIGHBOURS)
    )
    coordinator.alerts_enabled = bool(
        entry.options.get(CONF_TOPOLOGY_ALERTS, DEFAULT_TOPOLOGY_ALERTS)
    )

    # Preload the notification catalogs in the executor: the first alert is
    # raised from the poll callback on the event loop, and reading the catalog
    # file there would be blocking file I/O (#12).
    await async_preload_catalogs(hass)

    # Restore link-rate history (survives restarts, ~30 days of aggregates)
    #
    # The storage key is deliberately global (no entry_id), unlike the
    # layout store, whose JSON content is keyed by entry id. Safe only as
    # long as this integration stays single-entry: the config flow aborts
    # a second entry with "already_configured". If that ever loosens, put
    # the entry_id into this key first, or two networks' histories mix.
    try:
        from homeassistant.helpers.storage import Store

        store = Store(hass, 1, f"{DOMAIN}.topology_history")
        coordinator.history.restore(await store.async_load())
        coordinator.history_store = store
    except ImportError:  # pragma: no cover - Store exists in every real HA
        pass

    # Persist devices discovered at runtime. Register before the first refresh,
    # because that first discovery happens before entity platforms are forwarded.
    coordinator.register_new_device_callback(
        lambda devices: _persist_discovered_devices(hass, entry, devices)
    )
    # Known stations whose membership changes on a later poll (#21).
    coordinator.register_devices_seen_callback(
        lambda devices: _persist_discovered_devices(hass, entry, devices)
    )

    # The coordinator saves the history on a fixed cadence (#11); flush the
    # last few minutes on stop so short sessions keep their history too.
    entry.async_on_unload(
        hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, coordinator.async_flush_history
        )
    )

    await coordinator.async_config_entry_first_refresh()
    # Also capture anything already present on the first refresh, including
    # devices that were seeded without passing through the new-device callback.
    _persist_discovered_devices(hass, entry, list(coordinator.devices.values()))

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Migrate old text-based "Status" sensors to binary_sensor before platform setup
    _migrate_old_status_entities(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    await _register_layout_store(hass)
    _register_websocket_api(hass)
    await _register_frontend(hass)
    _async_update_panel(
        hass, entry.options.get(CONF_SIDEBAR_PANEL, DEFAULT_SIDEBAR_PANEL)
    )

    _async_update_spatial_provider(
        hass,
        entry,
        coordinator,
        entry.options.get(CONF_SPATIAL_HUB, DEFAULT_SPATIAL_HUB),
    )

    # Clean up stale/duplicate device entries from the registry
    _cleanup_stale_devices(hass, entry, coordinator)

    # The web-restart buttons (#123) are built from the options at setup;
    # remember them so a change can reload the entry.
    coordinator.web_access = web_access_entries(entry.options)

    # Listen for options changes (e.g. scan interval) -- apply without restart
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    return True


def _register_websocket_api(hass: HomeAssistant) -> None:
    """Register the topology websocket commands (once)."""
    if hass.data.get(_DATA_WS_REGISTERED):
        return
    hass.data[_DATA_WS_REGISTERED] = True
    websocket_api.async_register_command(hass, _websocket_get_topology)
    websocket_api.async_register_command(hass, _websocket_get_history)
    websocket_api.async_register_command(hass, _websocket_get_layout)
    websocket_api.async_register_command(hass, _websocket_set_layout)


async def _register_layout_store(hass: HomeAssistant) -> None:
    """Load the persisted dashboard layout into memory (once)."""
    if _DATA_LAYOUT in hass.data:
        return
    layout: dict = {}
    try:
        from homeassistant.helpers.storage import Store

        store = Store(hass, 1, f"{DOMAIN}.topology_layout")
        layout = (await store.async_load()) or {}
        if not isinstance(layout, dict):
            # Valid JSON with an unexpected structure must not break the
            # layout websocket later on (#9 M1).
            _LOGGER.warning(
                "Powerline layout store holds a %s instead of an object — ignored",
                type(layout).__name__,
            )
            layout = {}
        hass.data[_DATA_LAYOUT_STORE] = store
    except ImportError:  # pragma: no cover - Store exists in every real HA
        pass
    hass.data[_DATA_LAYOUT] = layout


def _get_coordinator(hass: HomeAssistant, msg: dict):
    """Resolve the coordinator for a websocket message (entry_id optional)."""
    coordinators = hass.data.get(DOMAIN, {})
    entry_id = msg.get("entry_id")
    if entry_id:
        return coordinators.get(entry_id)
    return next(iter(coordinators.values()), None)


def _layout_key(hass: HomeAssistant, msg: dict) -> str | None:
    """Resolve which config entry a layout message applies to.

    Layouts are keyed by config entry id so multi-entry installs keep
    separate floor plans. Without an explicit entry_id the first (usually
    only) entry is used, matching the topology command's behaviour.
    """
    entry_id = msg.get("entry_id")
    if entry_id:
        return entry_id
    coordinators = hass.data.get(DOMAIN, {})
    return next(iter(coordinators), None)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/topology",
        vol.Optional("entry_id"): str,
    }
)
@callback
def _websocket_get_topology(
    hass: HomeAssistant, connection, msg: dict
) -> None:
    """Return the current topology payload ({nodes, edges, analysis}).

    Without entry_id the first (usually only) config entry is used. Node
    names are enriched from the device registry so user renames ("Wohnzimmer")
    show up in the graph instead of raw MACs.
    """
    coordinator = _get_coordinator(hass, msg)
    if coordinator is None:
        connection.send_error(
            msg["id"], "not_found", "Powerline config entry not found"
        )
        return

    data = coordinator.data or {}
    topology = dict(data.get("topology") or {"nodes": [], "edges": [], "analysis": {}})
    nodes = topology.get("nodes", [])
    if getattr(coordinator, "hide_neighbours", DEFAULT_HIDE_NEIGHBOURS):
        nodes = [node for node in nodes if node.get("membership") != "neighbour"]
    topology["nodes"] = [
        {**node, "name": _display_name(hass, node["mac"]) or node["name"]}
        for node in nodes
    ]
    connection.send_result(msg["id"], topology)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/topology/history",
        vol.Required("source"): str,
        vol.Required("destination"): str,
        vol.Optional("hours"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=744)),
        vol.Optional("entry_id"): str,
    }
)
@callback
def _websocket_get_history(
    hass: HomeAssistant, connection, msg: dict
) -> None:
    """Return the link-rate history of one edge (raw ≤1h, else 15-min buckets)."""
    coordinator = _get_coordinator(hass, msg)
    if coordinator is None:
        connection.send_error(
            msg["id"], "not_found", "Powerline config entry not found"
        )
        return

    hours = float(msg.get("hours", 24))
    series = coordinator.history.series(msg["source"], msg["destination"], hours)
    connection.send_result(
        msg["id"],
        {
            "source": msg["source"],
            "destination": msg["destination"],
            "hours": hours,
            "series": series,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/topology/layout/get",
        vol.Optional("entry_id"): str,
    }
)
@callback
def _websocket_get_layout(hass: HomeAssistant, connection, msg: dict) -> None:
    """Return the stored dashboard layout ({positions, background}).

    Empty defaults are returned when the user has not arranged anything yet,
    so the card falls back to its automatic force-directed layout.
    """
    key = _layout_key(hass, msg)
    layouts = hass.data.get(_DATA_LAYOUT, {})
    layout = layouts.get(key) or {}
    connection.send_result(
        msg["id"],
        {
            "positions": layout.get("positions", {}),
            "background": layout.get("background"),
            "icon_scale": layout.get("icon_scale", 1),
            "icon_style": layout.get("icon_style", "chatgpt"),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/topology/layout/set",
        vol.Optional("entry_id"): str,
        vol.Optional("positions"): {str: {vol.Required("x"): vol.Coerce(float),
                                          vol.Required("y"): vol.Coerce(float)}},
        # A data: URL for the floor plan, or null/"" to clear it. Unset leaves
        # the stored background untouched (position-only saves stay cheap).
        vol.Optional("background"): vol.Any(None, str),
        # Adapter icon size multiplier (1 = default).
        vol.Optional("icon_scale"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=2.5)),
        # Adapter icon set: "chatgpt" (photo) or "claude" (vector).
        vol.Optional("icon_style"): vol.In(["chatgpt", "claude"]),
    }
)
@callback
def _websocket_set_layout(hass: HomeAssistant, connection, msg: dict) -> None:
    """Persist user-placed adapter positions and/or the floor-plan image."""
    key = _layout_key(hass, msg)
    if key is None:
        connection.send_error(
            msg["id"], "not_found", "Powerline config entry not found"
        )
        return

    background = msg.get("background")
    if isinstance(background, str) and len(background.encode("utf-8")) > MAX_BACKGROUND_BYTES:
        connection.send_error(
            msg["id"], "invalid_format", "Background image too large"
        )
        return
    if background and not (
        isinstance(background, str) and BACKGROUND_DATA_URL_RE.fullmatch(background)
    ):
        connection.send_error(
            msg["id"],
            "invalid_format",
            "Background must be a base64 PNG, JPEG, GIF or WebP data URL",
        )
        return

    layouts = hass.data.setdefault(_DATA_LAYOUT, {})
    layout = dict(layouts.get(key) or {})
    if "positions" in msg:
        layout["positions"] = msg["positions"]
    if "background" in msg:
        layout["background"] = background or None
    if "icon_scale" in msg:
        layout["icon_scale"] = msg["icon_scale"]
    if "icon_style" in msg:
        layout["icon_style"] = msg["icon_style"]
    layouts[key] = layout

    store = hass.data.get(_DATA_LAYOUT_STORE)
    if store is not None:
        store.async_delay_save(lambda: hass.data.get(_DATA_LAYOUT, {}), 2)

    connection.send_result(msg["id"], {"success": True})


@callback
def _async_update_spatial_provider(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: TpLinkPowerlineCoordinator,
    enabled: bool,
) -> None:
    """Register or withdraw this entry as a Spatial Hub provider.

    The hub does not have to be installed: registering means writing a dict
    into hass.data and firing a dispatcher signal, both of which are free
    when nobody is listening. Registration then manages itself -- it follows
    the coordinator and withdraws when the entry unloads -- so the only
    thing left here is honouring the option when the user toggles it.
    """
    registrations: dict = hass.data.setdefault(_DATA_SPATIAL, {})
    existing = registrations.pop(entry.entry_id, None)
    if existing is not None:
        # Withdrawing also drops the coordinator listener it attached.
        existing.async_unregister()

    if not enabled:
        return

    from .spatial import async_create_provider

    registrations[entry.entry_id] = async_create_provider(hass, entry, coordinator)


def _display_name(hass: HomeAssistant, mac: str) -> str | None:
    """The adapter's device-registry name (user rename wins), if known."""
    device = device_for_mac(hass, mac)
    if device is None:
        return None
    return device.name_by_user or device.name


async def _register_frontend(hass: HomeAssistant) -> None:
    """Serve the frontend dir and load the card on every dashboard (once)."""
    if hass.data.get(_DATA_FRONTEND_REGISTERED):
        return
    hass.data[_DATA_FRONTEND_REGISTERED] = True

    frontend_dir = Path(__file__).parent / "frontend"
    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [StaticPathConfig(FRONTEND_BASE_URL, str(frontend_dir), False)]
        )
    except ImportError:
        # HA < 2024.7 has no StaticPathConfig
        hass.http.register_static_path(FRONTEND_BASE_URL, str(frontend_dir), False)

    version = "0"
    try:
        from homeassistant.loader import async_get_integration

        integration = await async_get_integration(hass, DOMAIN)
        version = integration.version or version
    except Exception:  # pragma: no cover - version only busts browser cache
        pass
    hass.data[_DATA_FRONTEND_VERSION] = version

    from homeassistant.components.frontend import add_extra_js_url

    add_extra_js_url(hass, f"{TOPOLOGY_CARD_URL}?v={version}")


def _async_update_panel(hass: HomeAssistant, enabled: bool) -> None:
    """Add or remove the 'Powerline' sidebar panel to match the option."""
    from homeassistant.components import frontend

    registered = bool(hass.data.get(_DATA_PANEL_REGISTERED))
    if enabled and not registered:
        version = hass.data.get(_DATA_FRONTEND_VERSION, "0")
        frontend.async_register_built_in_panel(
            hass,
            component_name="custom",
            sidebar_title="Powerline",
            sidebar_icon="mdi:lan",
            frontend_url_path=PANEL_URL_PATH,
            config={
                "_panel_custom": {
                    "name": "powerline-topology-panel",
                    "module_url": f"{TOPOLOGY_PANEL_URL}?v={version}",
                    "embed_iframe": False,
                    "trust_external": False,
                }
            },
            require_admin=False,
        )
        hass.data[_DATA_PANEL_REGISTERED] = True
    elif not enabled and registered:
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        hass.data[_DATA_PANEL_REGISTERED] = False


def _migrate_old_status_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove old text-based 'Status' sensor entities (replaced by binary_sensor).

    In v4.0.x the online status was a sensor with unique_id 'plc_{mac}_online'.
    Since v4.1.0 this is a binary_sensor with the same unique_id.
    Remove the old sensor entity so the binary_sensor can take its place.

    Only the per-adapter ids ('plc_{mac}_online') are old. The network
    sensor 'tplink_plc_adapters_online' also ends in '_online' but is
    current; removing it threw away its user name and area on every start.
    """
    ent_reg = er.async_get(hass)
    entries = er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    for entity in entries:
        if (
            entity.domain == "sensor"
            and entity.unique_id
            and entity.unique_id.startswith("plc_")
            and entity.unique_id.endswith("_online")
        ):
            _LOGGER.info(
                "Migrating old status sensor %s to binary_sensor (removing old entity)",
                entity.entity_id,
            )
            ent_reg.async_remove(entity.entity_id)


def _cleanup_stale_devices(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: TpLinkPowerlineCoordinator
) -> None:
    """Remove stale/duplicate device entries from the device registry."""
    dev_reg = dr.async_get(hass)
    valid_ids: set[tuple[str, str]] = {(DOMAIN, NETWORK_DEVICE_ID)}
    for mac in coordinator.devices:
        valid_ids.add((DOMAIN, mac))

    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not any(ident in valid_ids for ident in device.identifiers):
            _LOGGER.info("Removing stale device: %s (%s)", device.name, device.identifiers)
            dev_reg.async_remove_device(device.id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Let the user delete a single adapter device from the UI.

    Without this, Home Assistant only offers to remove the whole integration.
    With it, each adapter (its own device) gets a "Delete" button -- handy to
    clear out a wrongly detected adapter or one that has been swapped/replaced.

    The "Powerline Network" overview device represents the integration itself
    and cannot be deleted. A deleted adapter is forgotten from the coordinator
    and dropped from the stored device list so it does not reappear after a
    restart. If the adapter is still plugged in it will be rediscovered on the
    next poll -- you can't make Home Assistant forget hardware that is really
    there; unplug it first, then delete it.
    """
    device_macs: set[str] = set()
    is_network_device = False
    for domain, identifier in device_entry.identifiers:
        if domain != DOMAIN:
            continue
        if identifier == NETWORK_DEVICE_ID:
            is_network_device = True
        else:
            device_macs.add(identifier)

    # The network overview device is the hub -- removing it makes no sense.
    if is_network_device:
        return False

    coordinator: TpLinkPowerlineCoordinator | None = hass.data.get(DOMAIN, {}).get(
        config_entry.entry_id
    )
    if coordinator is not None:
        for mac in device_macs:
            coordinator.forget_device(mac)

    # Drop the adapter(s) from the persisted device list so they are not
    # restored from config on the next start-up.
    stored = config_entry.data.get("devices", [])
    remaining = [dev for dev in stored if get_mac(dev) not in device_macs]
    if len(remaining) != len(stored):
        hass.config_entries.async_update_entry(
            config_entry,
            data={**config_entry.data, "devices": remaining},
        )

    _LOGGER.info(
        "Removed Powerline device %s (%s) on user request",
        device_entry.name,
        ", ".join(device_macs) or device_entry.identifiers,
    )
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update -- apply scan interval and panel setting live."""
    coordinator: TpLinkPowerlineCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    if coordinator is None:
        # Changes can arrive for a not-loaded entry (e.g. deleting an adapter
        # device updates entry.data and fires this listener). HA would only
        # log the KeyError — nothing gets applied either way (#9 K3).
        _LOGGER.debug(
            "Powerline options update for unloaded entry %s ignored", entry.entry_id
        )
        return
    if web_access_entries(entry.options) != getattr(coordinator, "web_access", []):
        # Web-restart buttons come and go with this list -- rebuild them.
        _LOGGER.info("Powerline web access changed -- reloading the entry")
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    new_interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    coordinator.update_interval = timedelta(seconds=new_interval)
    _LOGGER.info("Powerline scan interval updated to %ds", new_interval)
    coordinator.hide_neighbours = bool(
        entry.options.get(CONF_HIDE_NEIGHBOURS, DEFAULT_HIDE_NEIGHBOURS)
    )

    # Raw frame capture follows the option live (#22): switching it on starts
    # recording immediately, switching it off also discards the frames already
    # held in the transport buffer. The remote probe transport has no capture,
    # so guard like the coordinator does at setup.
    if hasattr(coordinator.hp, "set_raw_frame_capture"):
        coordinator.hp.set_raw_frame_capture(
            bool(entry.options.get(CONF_RAW_FRAMES, DEFAULT_RAW_FRAMES))
        )

    new_power_sensors = list(entry.options.get(CONF_POWER_SENSORS, []) or [])
    if new_power_sensors != coordinator.power_sensors:
        coordinator.power_sensors = new_power_sensors
        coordinator._consumer_alerted.clear()
        coordinator._last_consumer_analysis = None

    _async_update_panel(
        hass, entry.options.get(CONF_SIDEBAR_PANEL, DEFAULT_SIDEBAR_PANEL)
    )
    coordinator.alerts_enabled = bool(
        entry.options.get(CONF_TOPOLOGY_ALERTS, DEFAULT_TOPOLOGY_ALERTS)
    )
    _async_update_spatial_provider(
        hass,
        entry,
        coordinator,
        entry.options.get(CONF_SPATIAL_HUB, DEFAULT_SPATIAL_HUB),
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        # The provider withdrew itself via entry.async_on_unload; just drop
        # our handle on it.
        hass.data.get(_DATA_SPATIAL, {}).pop(entry.entry_id, None)
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            # Last entry gone — take the sidebar panel down with it.
            _async_update_panel(hass, False)
    return unload_ok
