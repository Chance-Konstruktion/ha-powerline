/* Fälle für die Topologie-Karte, gestartet von tests/test_topology_card.py.
 *
 *   node topology_card_cases.js <Pfad zur Karte> <Fall>
 *
 * Kein Browser: ein kleiner DOM-Ersatz liest aus dem erzeugten HTML die
 * Elemente heraus, mehr braucht die Karte hier nicht. Zeitgeber laufen nur,
 * wenn ein Fall sie auslöst.
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const A = "AA:BB:CC:DD:EE:01";
const B = "AA:BB:CC:DD:EE:02";
const C = "AA:BB:CC:DD:EE:03";

const unescape = (s) =>
  s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");

class FakeElement {
  constructor(tag = "div") {
    this.tag = tag;
    this.attrs = {};
    this.style = {};
    this.listeners = {};
    this.isConnected = false;
  }
  attachShadow() {
    this.shadowRoot = new FakeRoot();
    return this.shadowRoot;
  }
  getAttribute(name) {
    return name in this.attrs ? this.attrs[name] : null;
  }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
  }
  addEventListener(type, fn) {
    (this.listeners[type] = this.listeners[type] || []).push(fn);
  }
  fire(type, event = {}) {
    (this.listeners[type] || []).forEach((fn) => fn({ preventDefault() {}, pointerId: 1, ...event }));
  }
  setPointerCapture() {}
  releasePointerCapture() {}
  // Bildschirm- und SVG-Koordinaten sind hier dasselbe.
  createSVGPoint() {
    return { x: 0, y: 0, matrixTransform() { return { x: this.x, y: this.y }; } };
  }
  getScreenCTM() {
    return { inverse: () => null };
  }
}

class FakeRoot {
  constructor() {
    this.elements = [];
    this.html = "";
  }
  set innerHTML(html) {
    this.html = html;
    this.elements = [];
    const markup = html.replace(/<style>[\s\S]*?<\/style>/g, "");
    for (const [, tag, rest] of markup.matchAll(/<([a-zA-Z][\w-]*)((?:[^>"]|"[^"]*")*)>/g)) {
      const el = new FakeElement(tag.toLowerCase());
      for (const [, name, value] of rest.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) {
        el.attrs[name] = unescape(value || "");
      }
      this.elements.push(el);
    }
  }
  // Es zählt nur der letzte Teil eines Selektors.
  querySelectorAll(selector) {
    const last = selector.split(" ").pop();
    return this.elements.filter((el) => {
      if (last.startsWith("[")) return last.slice(1, -1) in el.attrs;
      if (last.startsWith(".")) return (el.attrs.class || "").split(" ").includes(last.slice(1));
      return el.tag === last;
    });
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

function load(cardPath) {
  const timers = new Map();
  let nextTimer = 1;
  const addTimer = (kind) => (fn) => {
    timers.set(nextTimer, { kind, fn });
    return nextTimer++;
  };
  const clear = (id) => timers.delete(id);
  const registry = new Map();
  const canvasSteps = [];
  const context = {
    HTMLElement: FakeElement,
    customElements: { get: (n) => registry.get(n), define: (n, c) => registry.set(n, c) },
    window: {},
    console,
    setInterval: addTimer("interval"),
    setTimeout: addTimer("timeout"),
    clearInterval: clear,
    clearTimeout: clear,
    document: {
      createElement: (tag) => {
        const el = new FakeElement(tag);
        el.getContext = () => ({
          set fillStyle(value) { canvasSteps.push(["fillStyle", value]); },
          fillRect: (...args) => canvasSteps.push(["fillRect", ...args]),
          drawImage: (_img, ...args) => canvasSteps.push(["drawImage", ...args]),
        });
        el.toDataURL = () => "data:image/jpeg;base64,AAAA";
        return el;
      },
    },
    FileReader: class {
      readAsDataURL() {
        this.result = "data:image/png;base64,AAAA";
        this.onload();
      }
    },
    Image: class {
      constructor() { this.width = 100; this.height = 50; }
      set src(_value) { this.onload(); }
    },
  };
  vm.runInNewContext(fs.readFileSync(cardPath, "utf8"), context, { filename: cardPath });
  return {
    Card: registry.get("powerline-topology-card"),
    canvasSteps,
    async run(kind) {
      for (const [id, timer] of [...timers]) {
        if (timer.kind !== kind) continue;
        if (kind === "timeout") timers.delete(id);
        timer.fn();
      }
      await settle();
    },
  };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

const node = (mac, name = mac) => ({
  mac, name, model: "", firmware: "", manufacturer: "", chipset: "", role: "Station",
  membership: "member", same_network: true, online: true, last_update: "2026-01-01T00:00:00+00:00",
});
const edge = (source, destination, rate) => ({
  source, destination, tx_phy_rate: rate, rx_phy_rate: rate, average_rate: rate,
  link_quality: "yellow", estimated: false, timestamp: "2026-01-01T00:00:00+00:00",
});

// Ein Home Assistant, das die vier Befehle der Integration beantwortet.
function fakeHass(topology, layout = {}) {
  const hass = {
    language: "de", devices: {}, entities: {}, states: {},
    calls: [], topology, layout, ready: true,
    async callWS(msg) {
      hass.calls.push(JSON.parse(JSON.stringify(msg)));
      switch (msg.type) {
        case "powerline/topology":
          if (!hass.ready) throw new Error("Powerline config entry not found");
          return hass.topology;
        case "powerline/topology/layout/get":
          // Ohne geladenen Eintrag antwortet die Integration mit leeren Werten.
          return hass.ready ? JSON.parse(JSON.stringify(hass.layout)) : { positions: {} };
        case "powerline/topology/history":
          return { series: [] };
        default:
          return { success: true };
      }
    },
    sent: (type) => hass.calls.filter((c) => c.type === type),
  };
  return hass;
}

async function show(env, hass, config = {}) {
  const card = new env.Card();
  card.setConfig(config);
  card.hass = hass;
  connect(card);
  await settle();
  return card;
}
function connect(card) {
  card.isConnected = true;
  card.connectedCallback();
}
function disconnect(card) {
  card.isConnected = false;
  card.disconnectedCallback();
}
const nodeEl = (card, mac) =>
  card.shadowRoot.querySelectorAll("[data-node]").find((el) => el.attrs["data-node"] === mac);
const drag = async (card, mac, x, y) => {
  const el = nodeEl(card, mac);
  el.fire("pointerdown");
  el.fire("pointermove", { clientX: x, clientY: y });
  el.fire("pointerup");
  await settle();
};
const last = (list) => list[list.length - 1];

const CASES = {
  async names_are_escaped(env) {
    const evil = '<img src=x onerror="alert(1)">';
    const link = edge(A, B, 500);
    const hass = fakeHass({
      nodes: [node(A, evil), node(B, evil)],
      edges: [link],
      analysis: { worst_link: link, most_unstable_link: { ...link, instability: 0.4 } },
    });
    const card = await show(env, hass);
    assert.match(card.shadowRoot.html, /class="analysis"/);
    assert.equal(card.shadowRoot.querySelectorAll("img").length, 0);
  },

  async drag_survives_rerender(env) {
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [], analysis: {} });
    const card = await show(env, hass);
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    await drag(card, A, 100, 100);

    // Der zweite Adapter hängt schon am Finger, wenn die Meldung
    // "Anordnung gespeichert" des ersten verschwindet.
    const el = nodeEl(card, B);
    el.fire("pointerdown");
    el.fire("pointermove", { clientX: 300, clientY: 200 });
    await env.run("timeout");
    assert.equal(nodeEl(card, B), el, "das gezogene Element wurde ersetzt");

    el.fire("pointerup");
    await settle();
    assert.deepEqual(last(hass.sent("powerline/topology/layout/set")).positions, {
      [A]: { x: 100, y: 100 }, [B]: { x: 300, y: 200 },
    });
    assert.notEqual(nodeEl(card, B), el, "nach dem Loslassen wird neu gezeichnet");
  },

  async leaving_ends_a_drag(env) {
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [], analysis: {} });
    const card = await show(env, hass);
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    nodeEl(card, A).fire("pointerdown");
    disconnect(card);
    hass.topology = { nodes: [node(A), node(B), node(C)], edges: [], analysis: {} };
    connect(card);
    await settle();
    assert.ok(nodeEl(card, C), "die Karte zeichnet nach der Rückkehr nicht mehr");
  },

  async layout_is_loaded_after_an_outage(env) {
    const saved = { [A]: { x: 50, y: 60 }, [B]: { x: 500, y: 300 } };
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [], analysis: {} }, { positions: saved });
    hass.ready = false;
    const card = await show(env, hass);
    assert.match(card.shadowRoot.html, /class="error"/);

    hass.ready = true;
    await env.run("interval");
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    await drag(card, A, 100, 100);
    assert.deepEqual(last(hass.sent("powerline/topology/layout/set")).positions, {
      ...saved, [A]: { x: 100, y: 100 },
    });
  },

  async layout_is_applied_after_a_later_outage(env) {
    // Die Adapter sind dieselben wie vor dem Ausfall, die Anordnung nicht.
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [], analysis: {} });
    const card = await show(env, hass);
    hass.ready = false;
    await env.run("interval");
    hass.ready = true;
    hass.layout = { positions: { [A]: { x: 50, y: 60 } } };
    await env.run("interval");
    const ring = card._positions[A];
    assert.deepEqual({ x: ring.x, y: ring.y }, { x: 50, y: 60 });
  },

  async selected_link_stays_selected(env) {
    const links = [edge(A, B, 111), edge(A, C, 222), edge(B, C, 333)];
    const hass = fakeHass({ nodes: [node(A), node(B), node(C)], edges: links, analysis: {} });
    const card = await show(env, hass);
    card.shadowRoot.querySelectorAll("[data-edge]")
      .find((el) => el.attrs["stroke-width"] === String(1.5 + 222 / 200)).fire("click");
    await settle();
    const details = () => card.shadowRoot.html.split('class="details"')[1] || "";
    assert.match(details(), /222 Mbit\/s/);

    hass.topology = { ...hass.topology, edges: links.slice(1) }; // A-B fällt weg
    await env.run("interval");
    assert.match(details(), /222 Mbit\/s/);
    assert.doesNotMatch(details(), /333 Mbit\/s/);

    hass.topology = { ...hass.topology, edges: [links[2]] }; // jetzt auch A-C
    await env.run("interval");
    assert.doesNotMatch(details(), /333 Mbit\/s/);
  },

  async hidden_card_does_not_poll(env) {
    const hass = fakeHass({ nodes: [node(A)], edges: [], analysis: {} });
    const card = await show(env, hass);
    disconnect(card);
    card.hass = hass; // Home Assistant versorgt auch ausgeblendete Karten
    await settle();
    const before = hass.calls.length;
    await env.run("interval");
    assert.equal(hass.calls.length, before);

    connect(card);
    await settle();
    const back = hass.calls.length;
    assert.ok(back > before, "beim Einblenden wird sofort abgefragt");
    await env.run("interval");
    assert.ok(hass.calls.length > back, "danach läuft die Abfrage wieder");
  },

  async history_uses_the_configured_entry(env) {
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [edge(A, B, 500)], analysis: {} });
    const card = await show(env, hass, { entry_id: "zweiter" });
    card.shadowRoot.querySelector("[data-edge]").fire("click");
    await settle();
    assert.equal(last(hass.sent("powerline/topology/history")).entry_id, "zweiter");
  },

  async transparent_floor_plan_gets_a_white_ground(env) {
    const hass = fakeHass({ nodes: [node(A)], edges: [], analysis: {} });
    const card = await show(env, hass);
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    const input = card.shadowRoot.querySelector(".bg-input");
    input.files = [{}];
    input.fire("change");
    await settle();
    assert.deepEqual(env.canvasSteps, [
      ["fillStyle", "#fff"], ["fillRect", 0, 0, 100, 50], ["drawImage", 0, 0, 100, 50],
    ]);
    assert.ok(last(hass.sent("powerline/topology/layout/set")).background);
  },

  async poll_keeps_active_controls(env) {
    const hass = fakeHass({ nodes: [node(A)], edges: [], analysis: {} });
    hass.devices = {
      devA: { id: "devA", name: "Adapter A", identifiers: [["powerline", A.toLowerCase()]] },
    };
    hass.entities = {
      "switch.a_led": { entity_id: "switch.a_led", device_id: "devA", domain: "switch" },
      "select.a_qos": { entity_id: "select.a_qos", device_id: "devA", domain: "select" },
    };
    hass.states = {
      "switch.a_led": { entity_id: "switch.a_led", state: "on", attributes: { friendly_name: "Adapter A LED" } },
      "select.a_qos": {
        entity_id: "select.a_qos", state: "internet",
        attributes: { friendly_name: "Adapter A QoS", options: ["internet", "gaming"] },
      },
    };
    hass.callService = async () => {};
    const card = await show(env, hass);
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    await settle();
    const size = card.shadowRoot.querySelector(".size-input");
    assert.ok(size);
    size.fire("pointerdown");
    size.fire("focus");
    await env.run("interval");
    assert.equal(card.shadowRoot.querySelector(".size-input"), size, "Größenregler wurde während des Ziehens ersetzt");
    size.fire("pointerup");
    size.fire("change");
    size.fire("blur");
    await settle();
    card.shadowRoot.querySelector("[data-edit-toggle]").fire("click");
    await settle();
    nodeEl(card, A).fire("click");
    await settle();
    const select = card.shadowRoot.querySelector("[data-select]");
    assert.ok(select);
    select.fire("focus");
    await env.run("interval");
    assert.equal(card.shadowRoot.querySelector("[data-select]"), select, "offenes Auswahlmenü wurde ersetzt");
  },

  async history_zero_rate_is_unknown(env) {
    const hass = fakeHass({ nodes: [node(A), node(B)], edges: [edge(A, B, 0)], analysis: {} });
    const card = await show(env, hass);
    const line = card._renderSparkline([{ t: 100, avg: 0 }, { t: 200, avg: 0 }]);
    assert.match(line, /stroke="#9e9e9e"/);
    assert.doesNotMatch(line, /stroke="#8e24aa"/);
    const dot = card._renderSparkline([{ t: 100, avg: 0 }]);
    assert.match(dot, /fill="#9e9e9e"/);
  },

  async edges_are_keyboard_reachable(env) {
    const hass = fakeHass({
      nodes: [node(A, "Adapter A"), node(B, "Adapter B")],
      edges: [edge(A, B, 500)],
      analysis: {},
    });
    const card = await show(env, hass);
    const e = card.shadowRoot.querySelector("[data-edge]");
    assert.equal(e.getAttribute("tabindex"), "0");
    assert.equal(e.getAttribute("role"), "button");
    assert.match(e.getAttribute("aria-label"), /Adapter A/);
    e.fire("keydown", { key: "Enter" });
    await settle();
    const details = () => card.shadowRoot.html.split('class="details"')[1] || "";
    assert.match(details(), /500 Mbit\/s/);
    card.shadowRoot.querySelector("[data-edge]").fire("keydown", { key: " " });
    await settle();
    assert.doesNotMatch(details(), /500 Mbit\/s/);
  },

  async adapters_are_keyboard_reachable(env) {
    const hass = fakeHass({ nodes: [node(A, "Adapter A"), node(B, "Adapter B")], edges: [], analysis: {} });
    const card = await show(env, hass);
    const a = nodeEl(card, A);
    assert.equal(a.getAttribute("tabindex"), "0");
    assert.equal(a.getAttribute("role"), "button");
    a.fire("keydown", { key: "Enter" });
    await settle();
    const details = () => card.shadowRoot.html.split('class="details"')[1] || "";
    assert.match(details(), /Adapter A/);
    nodeEl(card, B).fire("keydown", { key: " " });
    await settle();
    assert.match(details(), /Adapter B/);
  },

  async malformed_backend_fields_render_safely(env) {
    const hass = fakeHass({});
    const card = await show(env, hass);
    assert.match(card.shadowRoot.html, /class="empty"/);
    assert.doesNotMatch(card.shadowRoot.html, /class="error"|NaN/);

    const states = [
      { nodes: [{ mac: A }] },
      { nodes: [node(B)], edges: null, analysis: null },
      { nodes: [{ name: "kaputt" }, node(A)], edges: [{ source: A }], analysis: {} },
    ];
    for (const topology of states) {
      hass.topology = topology;
      await env.run("interval");
      assert.doesNotMatch(card.shadowRoot.html, /class="error"|NaN/);
    }
    assert.equal(card.shadowRoot.querySelectorAll("[data-node]").length, 1);
    assert.match(card.shadowRoot.html, /AA:BB:CC:DD:EE:01/);

    // Auch ein kaputter Verlauf (series ist keine Liste) bricht die Karte nicht ab.
    hass.topology = { nodes: [node(A), node(B)], edges: [edge(A, B, 500)], analysis: {} };
    await env.run("interval");
    const originalCallWS = hass.callWS.bind(hass);
    hass.callWS = async (msg) =>
      msg.type === "powerline/topology/history" ? { series: "kaputt" } : originalCallWS(msg);
    card.shadowRoot.querySelector("[data-edge]").fire("click");
    await settle();
    assert.doesNotMatch(card.shadowRoot.html, /class="error"|NaN/);
  },

  async all_backend_text_is_escaped(env) {
    const evil = '<img src=x onerror="alert(1)">';
    const evilNode = {
      ...node(A, evil), model: evil, firmware: evil, manufacturer: evil, chipset: evil,
      role: evil, membership: evil, last_update: evil,
    };
    const evilEdge = {
      ...edge(A, B, 500), link_quality: evil, timestamp: evil,
    };
    const hass = fakeHass({
      nodes: [evilNode, node(B)],
      edges: [evilEdge],
      analysis: {
        worst_link: { ...evilEdge, source: A, destination: B, average_rate: 500 },
        most_unstable_link: { ...evilEdge, source: A, destination: B, instability: 0.5 },
        offline_adapters: { length: evil },
        new_adapters: [A],
      },
    }, { positions: { [A]: { x: 50, y: 60 } }, background: evil, icon_scale: evil, icon_style: evil });
    hass.devices = { devA: { id: "devA", name: evil, identifiers: [["powerline", A.toLowerCase()]] } };
    hass.entities = {
      "select.a_qos": { entity_id: "select.a_qos", device_id: "devA", domain: "select" },
      "switch.a_led": { entity_id: "switch.a_led", device_id: "devA", domain: "switch" },
    };
    hass.states = {
      "select.a_qos": {
        entity_id: "select.a_qos", state: "internet",
        attributes: { friendly_name: evil, options: [evil, "internet"] },
      },
      "switch.a_led": {
        entity_id: "switch.a_led", state: "on", attributes: { friendly_name: evil },
      },
    };
    hass.callService = async () => {};
    const card = await show(env, hass);
    assert.equal(card.shadowRoot.querySelectorAll("img").length, 0, "HTML in der Karte");
    nodeEl(card, A).fire("click");
    await settle();
    assert.equal(card.shadowRoot.querySelectorAll("img").length, 0, "HTML in den Details");
    card.shadowRoot.querySelector("[data-edge]").fire("click");
    await settle();
    assert.equal(card.shadowRoot.querySelectorAll("img").length, 0, "HTML nach Klick");
  },

  async failed_control_call_reverts(env) {
    const hass = fakeHass({ nodes: [node(A, "Adapter A")], edges: [], analysis: {} });
    hass.devices = {
      devA: { id: "devA", name: "Adapter A", identifiers: [["powerline", A.toLowerCase()]] },
    };
    hass.entities = {
      "switch.a_led": { entity_id: "switch.a_led", device_id: "devA", domain: "switch" },
      "select.a_qos": { entity_id: "select.a_qos", device_id: "devA", domain: "select" },
    };
    hass.states = {
      "switch.a_led": { entity_id: "switch.a_led", state: "on", attributes: { friendly_name: "Adapter A LED" } },
      "select.a_qos": {
        entity_id: "select.a_qos", state: "internet",
        attributes: { friendly_name: "Adapter A QoS", options: ["internet", "gaming"] },
      },
    };
    hass.callService = async () => {
      throw new Error("abgelehnt");
    };
    const card = await show(env, hass);
    nodeEl(card, A).fire("click");
    await settle();
    const toggle = card.shadowRoot.querySelector("[data-toggle]");
    assert.equal(toggle.getAttribute("aria-checked"), "true");
    toggle.fire("click");
    await settle();
    const toggleAfter = card.shadowRoot.querySelector("[data-toggle]");
    assert.equal(toggleAfter.getAttribute("aria-checked"), "true", "Schalter zeigt Erfolg trotz Fehler");
    assert.match(card.shadowRoot.html, /class="toast"/);

    const select = card.shadowRoot.querySelector("[data-select]");
    select.value = "gaming";
    select.fire("change");
    await settle();
    assert.equal(select.value, "internet", "Auswahl zeigt Erfolg trotz Fehler");
  },

  async sparse_data_renders(env) {
    // Leer, ein einzelner Adapter ohne Angaben, Nachbar, offline.
    const hass = fakeHass({ nodes: [], edges: [], analysis: {} });
    const card = await show(env, hass);
    assert.match(card.shadowRoot.html, /class="empty"/);
    const bare = { mac: A, name: A, online: false, membership: "unknown", role: "unknown" };
    const states = [[bare], [{ ...node(B), membership: "neighbour" }], [bare, node(B)], []];
    for (const nodes of states) {
      hass.topology = { nodes, edges: [], analysis: {} };
      await env.run("interval");
      assert.doesNotMatch(card.shadowRoot.html, /class="error"|NaN/);
      assert.equal(card.shadowRoot.querySelectorAll("[data-node]").length, nodes.length);
    }
  },
};

const [cardPath, name] = process.argv.slice(2);
if (!cardPath) {
  console.log(Object.keys(CASES).join("\n"));
} else {
  CASES[name](load(cardPath)).catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
}
