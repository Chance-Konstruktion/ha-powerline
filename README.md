<div align="center">

<img src="assets/banner.svg" alt="Powerline for Home Assistant" width="100%">

# ⚡ Powerline for Home Assistant

**Monitor & control your HomePlug AV / AV2 powerline adapters — no IP, no WiFi, just Layer 2.**

Talks **directly** to pure PLC adapters over raw Ethernet (HomePlug AV `0x88E1` + Broadcom MEDIAXTREAM `0x8912`) — exactly like the official *tpPLC* app, but native in Home Assistant. Works with adapters that have **no IP address and no web UI**.

[![HACS](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-Integration-03A9F4.svg)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/Chance-Konstruktion/ha-powerline?color=22D3EE&label=release)](https://github.com/Chance-Konstruktion/ha-powerline/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Chance-Konstruktion/ha-powerline/total?color=22D3EE)](https://github.com/Chance-Konstruktion/ha-powerline/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-22D3EE.svg)](LICENSE)
[![Protocol](https://img.shields.io/badge/Protocol-reverse--engineered-F59E0B.svg)](PROTOCOL.md)

✅ **Verified end-to-end on TP-Link AV1000 (TL-PA7017, BCM60355) and AV500 (QCA7420)** — discovery, TX/RX rates, LED, power saving **and** QoS all confirmed on real hardware, including on **two** AV500 adapters.

> 🛡️ **PIB writes are safe by design.** AV500 LED / QoS / power-saving changes are applied with a *read-modify-write of the adapter's **own** PIB* — never a hard-coded image — carrying the same **universal open checksum** tpPLC uses (`~xorfold32` over the whole PIB). The frames are byte-identical to tpPLC and confirmed applying on two different adapters, and a rejected write is detected from the close status and reverted. Toggling these settings will **not brick** an adapter.

**[Quick Start](#-quick-start)** · **[Features](#-highlights)** · **[How it works](#-how-it-works)** · **[Protocol](PROTOCOL.md)** · **[Troubleshooting](#-troubleshooting)**

</div>

---

## 🤔 Why this exists

**Most powerline adapters have no IP, no app API, no web page — so how do you see them in Home Assistant?** You speak their native Layer-2 language. This integration does exactly that, straight over the Ethernet cable.

<table>
<tr>
<td width="33%" valign="top">

### 🔌 No IP needed
Pure PLC adapters (no WiFi, no web UI) are invisible to normal integrations. This one finds and reads them at **Layer 2**.

</td>
<td width="33%" valign="top">

### 🧪 Verified, not guessed
Every vendor command was **reverse-engineered from Wireshark** captures of the official tpPLC app and **tested on real AV1000 hardware** — LED, power saving and QoS all confirmed. See [`PROTOCOL.md`](PROTOCOL.md).

</td>
<td width="33%" valign="top">

### 🎯 Honest about chipsets
Feature support depends on the **chipset** (and on vendor firmware — AVM FRITZ!Powerline gets its [own module](PROTOCOL.md)), and the docs say so plainly — no fake "supported" checkmarks.

</td>
</tr>
</table>

---

## ✨ Highlights

<table>
<tr>
<td width="50%">🔎 <b>Auto-Discovery</b> — finds every adapter via Layer-2 broadcast</td>
<td width="50%">🟢 <b>Online status</b> — per-adapter connectivity binary sensor</td>
</tr>
<tr>
<td>📈 <b>TX/RX PHY rates</b> — real Mbit/s, shown on both link ends</td>
<td>💡 <b>LED control</b> — toggle the adapter LEDs (Broadcom + Qualcomm)</td>
</tr>
<tr>
<td>🔋 <b>Power saving</b> — standby mode on/off (Broadcom + Qualcomm)</td>
<td>🚦 <b>QoS priority</b> — Internet / Online Games / Audio-Video / VoIP</td>
</tr>
<tr>
<td>🧩 <b>Dual protocol</b> — auto-detects Broadcom vs Qualcomm</td>
<td>🛠️ <b>Diagnostic button</b> — full protocol scan to the log</td>
</tr>
</table>

> 💡 **Discovery and rate parsing use HomePlug AV/AV2 management messages, but chipset and firmware behavior can vary.** Only hardware explicitly marked **verified** below has been confirmed end-to-end. LED, power saving and QoS work on **both Broadcom** (MEDIAXTREAM `Set Parameter`) **and Qualcomm** (AV500-class, via a safe PIB read-modify-write) on the specific hardware called out in the [feature matrix](#-supported-hardware).

---

## 🧭 How it works

```
Home Assistant  (Ethernet · CAP_NET_RAW)
      │  raw Layer-2 frames
      ├── 0x88E1  HomePlug AV  → CC_DISCOVER_LIST   (all chipsets)
      └── 0x8912  MEDIAXTREAM  → rates · LED · QoS  (Broadcom)
      │
   ┌──┴───────── power line ─────────────┐
 Adapter A  ◀───  PHY link (Mbit/s)  ───▶  Adapter B
```

No router, no cloud, no IP — the integration opens raw `AF_PACKET` sockets and
exchanges HomePlug management messages directly with the adapters. Full wire
details live in **[`PROTOCOL.md`](PROTOCOL.md)**.

---

## 🚀 Quick Start

**1. Install via HACS.** Powerline is in the default HACS store, so no custom repository is needed. One click opens it in your own Home Assistant:

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Chance-Konstruktion&repository=ha-powerline&category=integration)

or by hand:

```text
HACS → Integrations → search "Powerline" → Download
```

**2. Restart Home Assistant**, then add the integration:

[![Open your Home Assistant instance and start setting up the integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=powerline)

```text
Settings → Devices & Services → Add Integration → "Powerline"
```

**3. Click *Submit*** — adapters are discovered automatically. Done.

> ⚠️ **Requires `CAP_NET_RAW` + a wired Ethernet path to a powerline adapter.**
> WiFi cannot send Layer-2 HomePlug frames. See [Requirements](#-requirements).

---

## 🧰 Supported Hardware

| Adapter / Chipset | Status & rates | LED | Power Save · QoS |
|---|:---:|:---:|:---:|
| TP-Link **AV1000** / TL-PA7017 — Broadcom BCM60355 | ✅ **verified** | ✅ **verified** | ✅ **verified** |
| TP-Link **TL-PA7017P** · **TL-PA7019P** *(reported)* | ✅ *(user-confirmed: TX/RX, Ver. 1.0)* | ✅ *(user-confirmed)* | ✅ *(user-confirmed)* |
| Other **Broadcom** (MEDIAXTREAM) adapters | ⚠️ *(not hardware-verified)* | ⚠️ *(expected)* | ⚠️ *(expected)* |
| Qualcomm **QCA7420** (AV500-class) | ✅ **verified** | ✅ **verified** *(via PIB)* | ✅ **verified** *(via PIB)* |
| Netgear **Powerline AV500** / XAV5602 — Qualcomm QCA7420 | ✅ **verified** | ✅ **verified** | ✅ **verified** *(via PIB)* |
| **FRITZ!Powerline 510E** — AVM QCA7420 | ⚠️ *(not hardware-verified)* | ⚠️ *(capture-based)* | — *(not on device)* |
| **FRITZ!Powerline 1220E** — AVM QCA7500 | ✅ **verified on two units** | ✅ **verified on one remote unit** | — *(controls omitted)* |
| TP-Link **AV1300** / TL-PA8010P v4 — no web UI | ✅ **verified** | ✅ **verified** | ✅ **verified** |
| TP-Link **AV1300** / TL-WPA8631P v3+v4 — has web UI | ✅ **verified** | ⛔ *(HTTP only)* | ✅ QoS · — *(no PS setting)* |
| Zyxel **PLA5456** — Broadcom *(reported)* | ✅ *(user-confirmed: discovery, TX/RX)* | ✅ *(user-confirmed)* | ❔ *(not yet confirmed)* |
| devolo dLAN · misc HomePlug AV/AV2 | ⚠️ *(not hardware-verified)* | ⚠️ *(chipset-dependent)* | ⚠️ *(chipset-dependent)* |

> ✅ = tested and confirmed on the specific hardware listed. ⚠️ = not yet
> verified end-to-end on physical hardware. End-to-end checks — discovery,
> TX/RX rates, LED, power saving and QoS — have been completed on the **AV1000 (TL-PA7017)**
> (Broadcom, since 0.1) and on **two AV500 / QCA7420** adapters (Qualcomm, 0.2).

> The **Netgear XAV5602** (QCA7420-based) was verified end-to-end (discovery,
> TX/RX rates, LED, QoS) by a user — see
> [issue #104](https://github.com/Chance-Konstruktion/ha-powerline/issues/104).
> Note: Netgear's own **Powerline Utility has no QoS controls at all** — the
> setting lives in the adapter's PIB regardless and is set/read there directly,
> the same way as on any other QCA7420 adapter.

> 🟨 **Zyxel PLA5456 (Broadcom, user-reported):** four adapters discovered;
> TX/RX rates and LED on/off confirmed by the reporter. No further status
> dropouts were reported after fix `261007`. Power saving and QoS remain
> unverified. See [GitHub #109](https://github.com/Chance-Konstruktion/ha-powerline/issues/109).

> 🟨 **TP-Link TL-PA7017P and TL-PA7019P (user-reported):** TX/RX rates, LED
> on/off, power saving and QoS tested by the reporter on hardware Ver. 1.0.
> The chipset is not confirmed. TP-Link has sold different chipsets under the
> same model name, so results can differ between revisions. See [GitHub #129](https://github.com/Chance-Konstruktion/ha-powerline/issues/129).

> **FRITZ!Powerline 1220E** — Two units running firmware `3.1.0.0-39` (as
> reported by the AVM app) showed online status, TX/RX rates and individual
> **Restart** buttons. Home Assistant identified the model and base firmware
> `3.1.0.0` on both units. The version reply omits AVM's `-39` suffix.
> The remote unit acknowledged a soft restart. A repeat
> test briefly interrupted connectivity, then the link recovered. The local
> unit was not restarted.
>
> **LED control** — The 510E and 1220E use different configuration layouts.
> On the 1220E, the integration checks a fresh copy of the adapter's own
> configuration before each change. The supported layout matches captures
> from the remote unit above. Home Assistant turned its LEDs off and back
> on. The AVM app independently confirmed both settings. The local unit and
> All LEDs buttons were not exercised. If the layout checks fail, the
> integration skips the write, including for the All LEDs buttons.
>
> AVM adapters get a soft **Restart** button (`VS_RS_DEV`). The integration
> omits QoS and power saving for AVM and does not implement factory reset.
> See [`PROTOCOL.md` §9b](PROTOCOL.md).

> 🟡 **TP-Link AV1300:** discovery, rates and **QoS** work on all models;
> **LED** and **power saving** work on the TL-PA8010P. Reverse-engineered from
> tpPLC captures supplied by a user
> ([#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108)) and
> then confirmed on his hardware: these adapters carry a **22344-byte** PIB (not
> the generic 9072) with the LED table at their own offsets. QoS needed no new
> code at all — same field, same values. Power saving turned out to be the same
> five values as AV500, shifted by a constant `0x694`.
>
> The TL-WPA8631P has **no power-saving setting of its own** — tpPLC offers it
> only on the TL-PA8010P and gives the Wi-Fi models "Lower PLC-to-VDSL
> Interference Mode" instead. The switch still appears here, because the
> capability is not something the adapter reports; what it does on those models
> is untested. The write refuses rather than guesses if the five bytes do not
> already hold either their "on" value or zero.
>
> ⛔ **LED on the TL-WPA8631P cannot work here.** Those models have a web
> interface and tpPLC toggles their LED over **HTTP** to the adapter's IP — no
> powerline frame is sent at all. That is the hardware's design, not a missing
> feature: this integration speaks layer 2 only. Use their web UI for the LED.

> 🧪 **Restart over the web interface (TP-Link Wi-Fi models, experimental).**
> A few TP-Link adapters with Wi-Fi restart the *whole* unit — powerline and
> Wi-Fi — only through their web interface. In the integration options you can
> give such an adapter its **IP address and web-admin password**; it then gets a
> **Restart (web interface)** button. Nothing is sent over HTTP for any other
> adapter. The login is checked before the settings are saved (the check never
> reboots). Built for the **TL-WPA4220 V5** (firmware 1.0.12); not yet
> hardware-verified — see
> [#123](https://github.com/Chance-Konstruktion/ha-powerline/issues/123) and
> [`PROTOCOL.md` §9d](PROTOCOL.md#9d--tp-link-wi-fi-adapters-restart-over-http-experimental).
> The password stays in Home Assistant, but on the LAN it travels over plain
> HTTP, exactly like on the adapter's own web page.

> ℹ️ On **Qualcomm** adapters, LED/QoS/power-saving live inside the device's
> *Parameter Information Block*. We change them exactly the way the vendor app
> does — a **read-modify-write of the adapter's own PIB** carrying the universal
> open checksum — verified byte-identical to tpPLC on two adapters, so it applies
> safely (a rejected write is detected and reverted, never half-applied). Details
> in [`PROTOCOL.md` §9](PROTOCOL.md#9--qualcomm-qca--av500--implemented--verified).

> 🔀 **Got G.hn adapters instead of HomePlug?** G.hn (e.g. devolo Magic, Zyxel
> PLA6457) is a different, incompatible standard and is **not** supported here.
> For the **Zyxel PLA6457** (and possibly similar Zyxel PLA models) there is a
> separate integration by [@dieneuser](https://github.com/dieneuser):
> **[dieneuser/zyxel_pla](https://github.com/dieneuser/zyxel_pla)** — local,
> read-only polling of status and link rates via the adapter's web UI.

<details>
<summary><b>📋 Entities created</b></summary>

### Network overview (virtual device)
| Entity | Type | Description |
|--------|------|-------------|
| Adapters Online | Sensor | Reachable adapters (`total` ever-seen as attribute) |
| Slowest Link | Sensor | Weakest link rate in the network (Mbit/s) — the actual bottleneck |
| Network Problem | Binary Sensor (`problem`) | On when a known adapter is offline |
| Diagnose | Button | Runs a full protocol scan to the log |
| All LEDs On / Off | Button | Turns every adapter's LED on or off at once (like tpPLC) |

### Per adapter
| Entity | Type | Default |
|--------|------|---------|
| TX Rate / RX Rate | Sensor | Enabled |
| Status | Binary Sensor (`connectivity`) | Enabled |
| LED | Switch | Enabled |
| Power Saving | Switch | Enabled |
| QoS Priority | Select | Enabled |
| Restart | Button (`restart`) | FRITZ!Powerline only |

**What the controls do** (mirrors the tpPLC app):
- **LED** — turn the adapter's LEDs on or off.
- **Power Saving** — reduces the adapter's power consumption when the connected
  device has been switched off or unplugged for ~5 minutes.
- **QoS Priority** — choose the traffic type to give the highest priority:
  **Internet**, **Online Games**, **Audio / Video**, or **Voice over IP**.

LED / Power Saving / QoS are enabled by default — disable them per entity if you
don't need them. They work on both Broadcom and Qualcomm (AV500) adapters. On
**FRITZ!Powerline (AVM)** the integration omits QoS and power saving.
The LED switch is visible even on the 1220E. See the
[hardware table](#-supported-hardware) before using any LED controls.
</details>

<details>
<summary><b>⚙️ Configuration</b></summary>

**Settings → Devices & Services → Powerline → Configure**

| Option | Default | Range | Description |
|--------|---------|-------|-------------|
| Scan interval | 120 s | 10–600 s | Discovery + rate polling interval |
| Sidebar panel | on | on/off | Show the "Powerline" topology panel in the sidebar |
| Smart alerts | on | on/off | Notify on slow links and added/removed adapters |
| Spatial Hub provider | on | on/off | Expose adapters to Spatial Hub when that integration is installed |

**Removing a single adapter.** Each adapter is its own device, so you don't have
to delete and re-add the whole integration to get rid of one. Open the adapter's
device page (**Settings → Devices & Services → Powerline → the adapter**) and use
the **Delete** button in the device menu. This is handy for an adapter that was
wrongly detected, or one you've swapped out / replaced — the old entry and all
its entities are removed, and it won't come back after a restart. The
**Powerline Network** overview device can't be deleted (it represents the
integration itself). Note: an adapter that is *still plugged in and reachable*
will be rediscovered on the next poll — unplug it first, then delete it.
</details>

---

## 🕸️ Topology Card

<div align="center">
<img src="assets/topology-card.png" alt="Powerline topology card: mesh graph with per-link rates, quality colours, analysis line and a rate-history sparkline" width="80%">
<br><sub>Live mesh graph with per-link rates, quality colours and a rate-history sparkline <em>(illustration with sample data)</em></sub>
</div>

<br>

The integration builds a live mesh graph of your powerline network — every
adapter as a node, every PLC link as an edge coloured by link quality — and
shows it in two places:

- **Sidebar panel "Powerline"** (icon `mdi:lan`) — registered automatically,
  full-page topology view. Can be turned off under **Settings → Devices &
  Services → Powerline → Configure** ("Show 'Powerline' sidebar panel");
  the change applies immediately, no restart needed.
- **Lovelace card** — for your own dashboards. The integration loads the
  card into the frontend itself (as a frontend module, not as a Lovelace
  resource), so there is nothing to add under *Dashboards → Resources*;
  just add the card. Right after installing or updating, reload the browser
  once (Ctrl+F5) so it picks up the new script:

```yaml
type: custom:powerline-topology-card
title: Powerline Mesh          # optional
refresh_interval: 30           # optional, seconds
```

- **Colours**: link > 700 Mbit/s 🟢 · 400–700 🟡 · 150–400 🟠 · < 150 🟣;
  line width scales with speed. Red is reserved for *no connection* (offline
  adapters and history outage gaps), so a red line always means a broken link.
  The history trend line uses these same tier colours. The network's Central
  Coordinator (CCo) is marked with a dashed ring.
- **Click** an adapter for MAC, model, firmware, chipset, role and status;
  click a connection for TX/RX/average rates and when they were measured.
- **Honest data**: edges from real pairwise measurements are drawn solid.
  Where the protocol only exposes each adapter's own rate (some chipsets),
  the graph falls back to a star layout with dashed *estimated* edges.
- **Names** come from the Home Assistant device registry, so renaming an
  adapter ("Wohnzimmer", "Keller") renames its node.

**Arrange on your floor plan.** Click **Arrange** on the card to upload your
own background image (e.g. a floor plan) and drag each adapter to where it
physically sits. The positions and the background are saved server-side by the
integration, so the same arrangement shows up on every device. Newly
discovered adapters still get an automatic spot; **Auto layout** clears the
manual placement and returns to the force-directed graph. A size slider scales
the adapter icons (0.5×–2.5×) to taste, and a **ChatGPT ↔ Claude** toggle
switches the icon set — *ChatGPT* is the adapter photo, *Claude* is a crisp
vector adapter that stays sharp at any size, colours its outline by link
quality and shows the LED state. Positions, background, icon size and icon
style are stored and served over websocket (`powerline/topology/layout/get`
and `powerline/topology/layout/set`).

**History & analysis.** The integration keeps a rolling link-rate history —
raw samples for the last hour, 15-minute aggregates for 30 days, persisted
across restarts. Click a connection in the graph and pick **1 h / 24 h /
7 d / 30 d** to see its rate as a sparkline. Periods when an adapter was
offline break the sparkline and are marked red, so an outage never looks like
continuous availability. The analysis line above the
details names the *slowest* and the *most unstable* connection (rate
variation over 24 h), so the bottleneck and the flapping link are visible at
a glance. History is also queryable over websocket
(`powerline/topology/history`).

**Smart alerts.** Optional persistent notifications (on by default,
toggleable in the integration options) when something noteworthy happens:
a connection has been **much slower than usual for 30 minutes** (below 60 %
of its 24-hour baseline), an **adapter was removed** from the network, or a
**new adapter** joined. Alerts fire once per incident and re-arm after
recovery.

Automations can react to topology changes via the `powerline_topology_event`
event: `adapter_online`, `adapter_offline`, `connection_added`,
`connection_lost` and `link_rate_changed` (rate changes are noise-filtered —
only ≥ 10 % moves or a colour-class change fire an event). The raw graph is
available over websocket as `powerline/topology` returning
`{nodes, edges, analysis}`, where `analysis` names the worst link, the best
adapter, and any offline or newly discovered adapters.

---

## 🗺️ Spatial Hub Provider

Powerline is the first provider for
[**Spatial Hub**](https://gitlab.schanz.ipv64.net/chance-konstruktion/ha-spatial-hub) —
the spatial bus that puts every integration's data onto *one* floor plan
instead of one card each. With the hub installed, the adapters appear as a
**Network layer**: each adapter in the area you assigned it to in Home
Assistant, links drawn between them, thickness by PHY rate, colour by
quality tier, estimated links dashed. Click history and LED/restart actions
come along for free.

Nothing is required to make this work — no YAML, no coordinates, no card.
The integration registers itself, the hub picks it up. If the hub is *not*
installed, registration is a dict in `hass.data` that nobody reads, and the
built-in topology panel keeps working exactly as before.

It can be switched off under **Options → "Provide data to Spatial Hub"**,
independently of the sidebar panel — so you can hand the floor plan the data
and drop the standalone dashboard, or keep both.

---

## 📦 Requirements

**Raw socket access (`CAP_NET_RAW`)** + a **wired Ethernet** path to an adapter.

<details>
<summary><b>Docker</b></summary>

```yaml
services:
  homeassistant:
    cap_add:
      - NET_RAW
    network_mode: host
```
</details>

<details>
<summary><b>HAOS</b></summary>

Works out of the box (host networking is the default).
</details>

<details>
<summary><b>Python venv</b></summary>

```bash
sudo setcap cap_net_raw+ep $(readlink -f $(which python3))
```
</details>

### Home Assistant in its own VLAN

HomePlug management frames are raw layer 2 and are **never routed**. If Home
Assistant lives in an IoT VLAN while the adapters sit on a trunk in another
VLAN (typical for a powerline link between buildings), HA cannot see them and
setup finds **0 adapters**. You don't have to open up the VLAN for this:

1. Run the **probe** on any Linux box (a Pi is enough) that is in the
   adapters' segment, usually the trunk's native VLAN. It needs Python 3.10+,
   root or `CAP_NET_RAW`, and nothing else:

   ```bash
   git clone https://github.com/Chance-Konstruktion/ha-powerline.git
   head -c 32 /dev/urandom | base64 | sudo tee /etc/powerline-probe.token >/dev/null
   sudo python3 ha-powerline/probe/powerline_probe.py --port 8765 --token-file /etc/powerline-probe.token
   ```

2. In Home Assistant: *Add Integration → Powerline Network*, pick
   **remote_probe** as interface (offered automatically when HA has no raw
   socket access), and enter `http://<probe-ip>:8765` plus the token.

Step-by-step for a Raspberry Pi (Zero 2 W with USB-Ethernet): [probe/INSTALL-PI.md](probe/INSTALL-PI.md).

Only HTTP from HA to the probe has to be allowed; no VLAN gets bridged. The
probe is **read-only**: sensors, topology and history work as usual, while
LED, power saving, QoS and restart are not available through it.

<details>
<summary>Run the probe as a service (systemd)</summary>

```ini
# /etc/systemd/system/powerline-probe.service
[Unit]
Description=Powerline probe for Home Assistant
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/python3 /opt/ha-powerline/probe/powerline_probe.py --port 8765 --token-file /etc/powerline-probe.token
Restart=on-failure

[Install]
WantedBy=multi-user.target
```
</details>

---

## 🩺 Troubleshooting

### Reporting a problem

When reporting a problem, attach the integration's diagnostic download so maintainers
can see the adapter models, firmware and chipsets, anonymised network topology, raw
PHY-rate samples, and the recent polling outcomes.

1. Open **Settings → Devices & services → Powerline**.
2. Open the integration's **⋮** menu and choose **Download diagnostics**.
3. Review the downloaded JSON, then attach it to a [new issue](https://github.com/Chance-Konstruktion/ha-powerline/issues/new/choose).

The export redacts connection details and credentials and replaces adapter MAC
addresses with temporary IDs, so link relationships remain understandable without
publishing the hardware addresses. Please do not paste passwords, probe tokens, or
unredacted network details into an issue. If possible, describe what you expected,
what happened instead, and whether the problem happens on every poll or only
intermittently.

Enable debug logging first:

```yaml
logger:
  logs:
    custom_components.powerline: debug
```

<details>
<summary>"Raw socket access not available"</summary>

Add the `CAP_NET_RAW` capability — see [Requirements](#-requirements).
</details>

<details>
<summary>"No Powerline adapters found"</summary>

Check the **Ethernet cable** (WiFi can't carry HomePlug frames) and that the
adapters are plugged in and paired.
</details>

<details>
<summary>LED / Power Saving / QoS do nothing</summary>

These work on both **Broadcom** (MEDIAXTREAM) and **Qualcomm** (QCA, via the PIB)
adapters — verified on AV1000 and AV500. If a toggle has no effect: make sure the
adapter is **online** (an offline adapter shows its controls as *unavailable*),
and note that other/older chipsets or firmware may not expose these controls.
On **FRITZ!Powerline (AVM)** the integration offers **Restart** and omits
QoS and power saving. A 1220E with an unrecognized configuration can show an unknown LED state.
See the [feature matrix](#-supported-hardware).
</details>

<details>
<summary>Deep protocol analysis (Wireshark)</summary>

```text
eth.type == 0x88e1 || eth.type == 0x8912
```

Capture the official tpPLC app performing an action and compare with
[`PROTOCOL.md`](PROTOCOL.md).
</details>

---

## 🗺️ Roadmap

- [x] **0.1 — Broadcom / AV1000 (verified):** discovery, TX/RX rates, LED, power saving, QoS — all confirmed on TL-PA7017.
- [x] **0.2 — Qualcomm / AV500 (verified):** LED, QoS and power saving via the PIB, with the universal open checksum (`~xorfold32` of the whole PIB) so config writes apply on every adapter — confirmed applying on **two** AV500s, no reset needed ([details](PROTOCOL.md#9--qualcomm-qca--av500--implemented--verified)).
- [x] **FRITZ!Powerline (AVM):** dedicated `homeplug/fritz.py` module — discovery/rates, **LED on/off** (reconstructed byte-for-byte from the FRITZ!Powerline app) and a **Restart** button (`VS_RS_DEV` 0xA01C). QoS/power-saving are intentionally omitted (the device has no such setting).
- [x] **Topology card:** live mesh graph (nodes/edges/analysis) with a bundled Lovelace card, topology events on the HA bus and a `powerline/topology` websocket API — see the **Topology Card** section above.
- [ ] **FRITZ!Powerline factory reset:** a separate one-shot AVM MME — pending a capture of the reset action from the FRITZ!Powerline app.
- [x] **AV2000 capability bit:** rate parsing distinguishes peer link rates from advertised PLC capability using bit 11 of the rate field, following real adapter captures ([#112](https://github.com/Chance-Konstruktion/ha-powerline/pull/112)).
- [x] **Same-chipset link rates (two AV500 adapters):** verified since 0.2 — the Qualcomm paths read per-peer station lists (VS_NW_INFO), so AV500↔AV500 pairs report their rates (see the [hardware matrix](#-supported-hardware)).
- [ ] **G.hn powerline** *(maybe someday)* — G.hn (ITU-T G.9960/61, e.g. devolo Magic) is a **separate, incompatible** standard and would need its own module. On the wishlist for if/when suitable adapter hardware is available to capture and test. Until then, Zyxel PLA6457 owners can use [dieneuser/zyxel_pla](https://github.com/dieneuser/zyxel_pla).

---

## 🤝 Contributing

PRs welcome — especially Wireshark captures from new adapters. Validate with:

```bash
python -m compileall custom_components/powerline
python -m pytest tests/
```

See [`CONTRIBUTING.md`](CONTRIBUTING.md) and the wire-level reference in [`PROTOCOL.md`](PROTOCOL.md).

## 📄 License

[MIT](LICENSE) — © 2026 Chance-Konstruktion

### Thanks to

Everyone who found a problem on their own hardware and helped fix it. Every
setup out there is different, and reports from real installations are what
makes this integration work beyond the adapters sitting on my desk.

| Who | What |
|---|---|
| [@monhomelab](https://github.com/monhomelab) | Spotted that discovery always probed the first NIC, so multi-NIC hosts never found their adapters — and fixed it with the config-flow interface selector ([#97](https://github.com/Chance-Konstruktion/ha-powerline/issues/97), [#98](https://github.com/Chance-Konstruktion/ha-powerline/pull/98)) |
| [@lemeshovich](https://github.com/lemeshovich) | Verified the integration end-to-end on Netgear Powerline AV500 (XAV5602) — discovery, rates, LED and QoS all confirmed against the official Netgear utility ([#104](https://github.com/Chance-Konstruktion/ha-powerline/issues/104)) |
| [@dan-el](https://github.com/dan-el) | Brought AV1300 to light — three TP-Link adapters (TL-WPA8631P v3 + v4, TL-PA8010P v4) that were found but showed no rates. His debug log was complete enough to locate the cause without a capture at all: the station list in `VS_NW_INFO` that the parser was reading past. He then measured every link in tpPLC as a reference, captured tpPLC driving LED, QoS and power saving, and verified each one on his own adapters ([#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108)) |
| [@fboundy](https://github.com/fboundy) | Tracked down a phantom ~2100 Mbit/s link in the network graph: with raw captures from two AV2000 and two AV1000 adapters on one AVLN he showed that the first `NW_STATS` record is the responder itself, carrying its rated PLC capability instead of a link rate — then fixed it and verified every link against tpPLC ([#110](https://github.com/Chance-Konstruktion/ha-powerline/issues/110), [#111](https://github.com/Chance-Konstruktion/ha-powerline/pull/111)). He then caught the case that fix missed: between two AV2000 units each reports the *other* with its capability, and he found the real discriminator — bit 11 of the rate field, clean across 24 real samples ([#112](https://github.com/Chance-Konstruktion/ha-powerline/pull/112)). He also corrected the README's claim about the card's Lovelace resource ([#113](https://github.com/Chance-Konstruktion/ha-powerline/issues/113)) |
| [@saluther](https://github.com/saluther) | Tested the bit-11 rate fix on Netgear PLP2000 adapters over a longer run and confirmed it, then checked LED and power-saving control on real hardware — reporting which LEDs follow the setting and that the adapter restarts to apply it ([#121](https://github.com/Chance-Konstruktion/ha-powerline/issues/121)) |
| [@Cs50-sandbox-user](https://github.com/Cs50-sandbox-user) | Brought Netgear XAV5001 and XAV5004 into view: both were found with rates, but the LED switch did nothing. They sent diagnostics for each model plus Wireshark captures of the LEDs going off and on, then confirmed the fix on their own adapters ([#122](https://github.com/Chance-Konstruktion/ha-powerline/issues/122)) |
| [@bdcoyle](https://github.com/bdcoyle) | Brought the FRITZ!Powerline 1220E fully into view: model and firmware via MMV 0, a Restart button, and a dedicated LED writer for its 22,344-byte configuration that checks a fresh copy of the target MAC, layout and both section checksums before touching anything — with tests, protocol notes and a discovery verified on two units and every LED setting checked against the AVM app on a remote one ([#127](https://github.com/Chance-Konstruktion/ha-powerline/pull/127)) |

Found something? Open an [issue](https://github.com/Chance-Konstruktion/ha-powerline/issues)
— a good report is a contribution, a pull request even more so, and both land here.

## 🙏 Acknowledgments

- [`serock/mediaxtream-dissector`](https://github.com/serock/mediaxtream-dissector) · [`serock/pla-util`](https://github.com/serock/pla-util) · [`jbit/powerline`](https://github.com/jbit/powerline) · [`qca/open-plc-utils`](https://github.com/qca/open-plc-utils)
- [peanball.net powerline monitoring guide](https://peanball.net/2023/08/powerline-monitoring/)

<div align="center">
<sub>Built for pure-PLC adapters that nobody else talks to · ⚡ Layer 2 all the way down</sub>
</div>
