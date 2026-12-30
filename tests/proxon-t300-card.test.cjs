const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "../custom_components/proxon_hesp/frontend/proxon-t300-card.js"), "utf8");
const id = "sensor.custom_name";

function harness(start = "2026-12-15T16:55:00Z") {
  let TankCard, now = Date.parse(start);
  const timers = new Map();
  class Element {
    constructor() {
      this.nodes = new Map();
      this.isConnected = true;
      this.dataset = {};
    }
    attachShadow() { this.shadowRoot = new Element(); return this.shadowRoot; }
    append(template) { this.html = template; }
    querySelector(selector) {
      if (!this.nodes.has(selector)) this.nodes.set(selector, new Element());
      return this.nodes.get(selector);
    }
    querySelectorAll(selector) {
      assert.equal(selector, "button");
      return [...this.html.matchAll(/<button[^>]*data-key="([^"]+)"[^>]*>/g)].map(([tag, key]) => {
        const button = new Element();
        button.dataset.key = key;
        button.classList = { contains: cls => tag.includes('class="' + cls + '"') };
        button.parentElement = { classList: ["tile", "fan_relay"] };
        button.hidden = tag.includes("hidden");
        const styles = new Map();
        button.style = {
          getPropertyValue: key => styles.get(key) || "",
          setProperty: (key, value) => styles.set(key, value),
        };
        return button;
      });
    }
    closest() { return this; }
    getBoundingClientRect() { return { width: 0 }; }
    setAttribute(name, value) { this[name] = value; }
    getAttribute(name) { return this[name]; }
    addEventListener(type, handler) { this[type] = handler; }
    dispatchEvent(event) { this.lastEvent = event; }
  }
  vm.runInNewContext(source, {
    window: {}, HTMLElement: Element,
    ResizeObserver: class { observe() {} disconnect() {} },
    document: { createElement: () => ({ get content() { return { cloneNode: () => this.innerHTML }; } }) },
    customElements: { get() {}, define: (_, cls) => { TankCard = cls; } },
    CustomEvent: class { constructor(type, data) { Object.assign(this, { type, ...data }); } },
    Date: class extends Date { static now() { return now; } },
    setTimeout(fn, delay) { timers.set(fn, delay); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
  });
  const card = new TankCard();
  card.setConfig({});
  const entities = {}, states = {};
  const register = (key, name, state, attributes = {}) => {
    entities[name] = { entity_id: name, translation_key: "t300_" + key, device_id: "tank", platform: "proxon_hesp" };
    states[name] = { state, attributes };
  };
  for (const key of ["tank_bottom", "tank_middle", "target_temperature"]) {
    register(key, "sensor." + key, key === "target_temperature" ? "49" : "48.5", { unit_of_measurement: "°C" });
  }
  for (const key of ["compressor_relay", "heat_rod_relay", "boost_configured", "defrost_relay"]) {
    register(key, "binary_sensor." + key, key === "compressor_relay" ? "on" : "off");
  }
  register("heating_end_estimate", id, "2026-12-15T17:25:00+00:00", {
    device_class: "timestamp", valid_until: "2026-12-15T16:56:30.123456Z"
  });
  const ha = { states, entities, config: { time_zone: "Europe/Berlin" }, language: "de" };
  const field = key => card.buttons.find(b => b.dataset.key === key);
  const button = field("heating_end_estimate");
  function expire() {
    assert.equal(timers.size, 1);
    const [[fn, delay]] = timers;
    timers.delete(fn);
    now += delay;
    fn();
  }
  return { card, ha, button, timers, expire, register, field };
}

test("T300 edits follow the selected tank, independent of same-key readouts and renamed controls", () => {
  const { card, ha, register, field } = harness();
  card.hass = { ...ha, entities: { ...ha.entities }, states: { ...ha.states } };
  assert.equal(card.panel.hidden, true);
  register("target_temperature", "number.renamed", "49", { unit_of_measurement: "°C" });
  register("boost_configured", "switch.other", "off");
  ha.entities["switch.other"].device_id = "other";
  register("legionella_config", "switch.locked", "unavailable");
  card.hass = { ...ha, entities: { ...ha.entities } };
  const edit = key => card.shadowRoot.querySelector(`[data-panel="${key}"]`);
  assert.equal(edit("boost_configured").hidden, true);
  assert.equal(edit("legionella_config").disabled, true);
  card.shadowRoot.click({ target: field("target_temperature") });
  assert.equal(card.lastEvent.detail.entityId, "sensor.target_temperature");
  card.shadowRoot.click({ target: edit("target_temperature") });
  assert.equal(card.lastEvent.detail.entityId, "number.renamed");
  card.setConfig({ hide_controls: true });
  assert.equal(card.panel.hidden, true);
  assert.equal(edit("target_temperature").dataset.entity, "");
});

test("T300 uses the HA zone, localizes the estimate and opens the renamed sensor", () => {
  const { card, ha, button } = harness();
  card.hass = ha;
  assert.equal(button.hidden, false);
  assert.equal(button.querySelector("span").textContent, "Heizende");
  assert.equal(button.querySelector("strong").textContent, "ca. 18:25");
  assert.match(button["aria-label"], /Verdichterbetriebs/);
  card.shadowRoot.click({ target: button });
  assert.equal(card.lastEvent.type, "hass-more-info");
  assert.equal(card.lastEvent.detail.entityId, id);
  card.hass = { ...ha, language: "en", config: { time_zone: "Asia/Tokyo" } };
  assert.equal(button.querySelector("span").textContent, "Heating ends");
  assert.equal(button.querySelector("strong").textContent, "≈ 02:25");
});

test("T300 expires when freshness or forecast ends, even without another HA event", () => {
  for (const endFirst of [true, false]) {
    const { card, ha, button, timers, expire } = harness();
    card.hass = ha;
    if (endFirst) ha.states[id].state = "2026-12-15T16:56:00Z";
    card.hass = ha;
    assert.deepEqual([...timers.values()], [endFirst ? 60000 : 90123]);
    expire();
    assert.equal(button.hidden, true);
    assert.equal(button.disabled, true);
    assert.equal(button.querySelector("strong").textContent, "");
    assert.equal(timers.size, 0);
  }
  const { card, ha, timers } = harness();
  card.hass = ha;
  card.disconnectedCallback();
  assert.equal(timers.size, 0);
});

test("T300 hides the estimate for incomplete, disconnected or conflicting states", () => {
  for (const change of [
    ha => ha.connected = false,
    ha => ha.connection = { connected: false },
    ha => ha.config.time_zone = "invalid",
    ha => ha.states[id].attributes.device_class = "temperature",
    ha => delete ha.states[id].attributes.valid_until,
    ha => ha.states[id].attributes.valid_until = "2026-12-15T18:35:00",
    ha => ha.states[id].state = "2026-12-15T17:25:00",
    ha => ha.states[id].state = "2026-12-15T16:55:00Z",
    ha => ha.states[id].state = "2026-12-15T19:55:00Z",
    ha => ha.states[id].attributes.valid_until = "2026-12-15T16:54:59Z",
    ha => ha.states[id].attributes.valid_until = "2099-12-15T16:56:30Z",
    ha => ha.states[id].attributes.restored = true,
    ha => ha.states[id].state = "unavailable",
    ha => ha.states[id].state = "unknown",
    ha => ha.states["binary_sensor.compressor_relay"].state = "off",
    ha => ha.states["binary_sensor.compressor_relay"].attributes.restored = true,
    ha => ha.states["binary_sensor.heat_rod_relay"].state = "on",
    ha => ha.states["binary_sensor.boost_configured"].state = "on",
    ha => ha.states["binary_sensor.defrost_relay"].state = "on",
    ha => ha.states["sensor.target_temperature"].state = "unavailable",
    ha => ha.states["sensor.target_temperature"].state = "80.1",
    ha => ha.states["sensor.tank_middle"].attributes.restored = true,
    ha => delete ha.states["sensor.tank_middle"],
    ha => ha.states["sensor.tank_bottom"].state = "unknown",
  ]) {
    const { card, ha, button, timers } = harness();
    card.hass = ha;
    change(ha);
    card.hass = ha;
    assert.equal(button.hidden, true, String(change));
    assert.equal(timers.size, 0);
    card.shadowRoot.click({ target: button });
    assert.equal(card.lastEvent, undefined);
  }
});

test("T300 never borrows a disabled, ambiguous or different tank's estimate", () => {
  const { card, ha, button } = harness();
  const original = ha.entities[id];
  for (const patch of [{ disabled_by: "user" }, { device_id: "other" }, { platform: "template" }]) {
    card.hass = { ...ha, entities: { ...ha.entities, [id]: { ...original, ...patch } } };
    assert.equal(button.hidden, true);
  }
  const other = { ...original, entity_id: "sensor.other" };
  card.hass = { ...ha, entities: { ...ha.entities, extra: other } };
  assert.equal(button.hidden, true);
  card.hass = { ...ha, entities: { ...ha.entities, extra: { ...other, device_id: "other" } } };
  assert.equal(button.hidden, true);
  card.setConfig({ device_id: "tank" });
  // Selecting the right tank cannot renew the revoked sensor's old report.
  assert.equal(button.hidden, true);
  card.hass = { ...card.ha, states: { ...ha.states, [id]: { ...ha.states[id] } } };
  assert.equal(button.hidden, false);
  card.setConfig({ device_id: "other" });
  assert.equal(button.hidden, true);
});

test("T300 relay reassignment and temporary disabling invalidate only its cached report", () => {
  for (const patch of [{ disabled_by: "user" }, { config_entry_id: "two" }]) {
    const { card, ha, button, field, timers } = harness();
    const relay = "binary_sensor.compressor_relay";
    ha.entities[relay].config_entry_id = "one";
    const plot = card.shadowRoot.querySelector(".plot");
    card.hass = ha;
    assert.equal(button.hidden, false);
    const entities = { ...ha.entities, [relay]: { ...ha.entities[relay], ...patch } };
    card.hass = { ...ha, entities };
    assert.equal(plot.dataset.compressor, "unknown");
    assert.equal(button.hidden, true);
    if (patch.disabled_by) card.hass = ha;
    assert.equal(plot.dataset.compressor, "unknown");
    assert.equal(timers.size, 0);
    assert.equal(field("tank_bottom").dataset.known, "true");
    card.hass = { ...card.ha, states: { ...ha.states, [relay]: { ...ha.states[relay] } } };
    assert.equal(plot.dataset.compressor, "on");
    assert.equal(button.hidden, false);
  }
});

test("T300 disabled without a state needs a new relay report to restart the animation and forecast", () => {
  for (const absentFirst of [true, false]) {
    const { card, ha, button, field, timers } = harness();
    const relay = "binary_sensor.compressor_relay";
    const plot = card.shadowRoot.querySelector(".plot");
    card.hass = ha;
    assert.equal(plot.dataset.compressor, "on");
    const states = { ...ha.states };
    delete states[relay];
    if (absentFirst) card.hass = { ...ha, states };
    card.hass = { ...ha, states, entities: { ...ha.entities, [relay]: { ...ha.entities[relay], disabled_by: "user" } } };
    card.hass = ha;
    assert.equal(plot.dataset.compressor, "unknown");
    assert.equal(button.hidden, true);
    assert.equal(timers.size, 0);
    assert.equal(field("tank_bottom").dataset.known, "true");
    card.hass = { ...ha, states: { ...states, [relay]: { ...ha.states[relay] } } };
    assert.equal(plot.dataset.compressor, "on");
    assert.equal(button.hidden, false);
  }
});

test("T300 reports only confirmed operation while the forecast sensor is catching up", () => {
  const { card, ha, register, button, timers } = harness();
  const operation = "binary_sensor.operation";
  register("operation_enabled", operation, "on");
  card.hass = ha;
  assert.equal(button.hidden, false);
  for (const state of ["off", "unknown", "unavailable"]) {
    ha.states[operation].state = state;
    card.hass = ha;
    assert.equal(button.hidden, true);
    assert.equal(timers.size, 0);
  }
  delete ha.states[operation];
  card.hass = ha;
  assert.equal(button.hidden, true);
  ha.states[operation] = { state: "on" };
  card.hass = ha;
  assert.equal(button.hidden, true);
  card.hass = { ...ha, states: { ...ha.states, [id]: { ...ha.states[id] } } };
  assert.equal(button.hidden, false);
  assert.equal(timers.size, 1);
});

test("T300 retires a previous forecast on confirmed cycle breaks or changed inputs", () => {
  for (const [key, state] of [
    ["sensor.target_temperature", "50"], ["sensor.tank_bottom", "47.9"],
    ["sensor.tank_middle", "49.1"], ["binary_sensor.compressor_relay", "off"],
    ["binary_sensor.heat_rod_relay", "on"], ["binary_sensor.boost_configured", "on"],
    ["binary_sensor.defrost_relay", "on"],
  ]) {
    const { card, ha, button, timers } = harness();
    card.hass = ha;
    assert.equal(button.hidden, false);
    const changed = { ...ha.states, [key]: { ...ha.states[key], state } };
    card.hass = { ...ha, states: changed };
    assert.equal(button.hidden, true, key);
    assert.equal(timers.size, 0);
    card.hass = ha;
    assert.equal(button.hidden, true, key);
    assert.equal(button.dataset.entity, "");
    assert.equal(button.querySelector("strong").textContent, "");
    card.hass = { ...ha, states: { ...ha.states, [id]: { ...ha.states[id] } } };
    assert.equal(button.hidden, false);
    assert.equal(timers.size, 1);
  }
});

test("an older stopped relay cannot retire a newer estimate before the on update arrives", () => {
  const { card, ha, button, timers } = harness();
  ha.states[id].last_updated = "2026-12-15T16:54:50Z";
  const relay = "binary_sensor.compressor_relay";
  card.hass = { ...ha, states: { ...ha.states, [relay]: {
    state: "off", last_updated: "2026-12-15T16:50:45Z",
  } } };
  assert.equal(button.hidden, true);
  assert.equal(timers.size, 0);
  card.hass = ha;
  assert.equal(button.hidden, false);
  assert.equal(timers.size, 1);
});

test("T300 accepts unit conversions, consecutive half-degree steps and a renewed forecast", () => {
  const { card, ha, button } = harness();
  card.hass = ha;
  const fahrenheit = state => ({ state, attributes: { unit_of_measurement: "°F" } });
  for (const bottom of ["119.3", "118.4", "117.5"]) {
    card.hass = { ...ha, states: { ...ha.states, "sensor.target_temperature": fahrenheit("120.2"),
      "sensor.tank_bottom": fahrenheit(bottom) } };
    assert.equal(button.hidden, false);
  }
  card.hass = { ...ha, states: { ...ha.states, "sensor.target_temperature": fahrenheit("122"),
    [id]: { ...ha.states[id] } } };
  assert.equal(button.hidden, false);
});

test("T300 hides a pending estimate when the tank leaves the model range, including Fahrenheit", () => {
  for (const [key, state, unit = "°C"] of [
    ["target_temperature", "35"], ["target_temperature", "50.1"], ["target_temperature", "122.1", "°F"],
    ["tank_bottom", "49"], ["tank_bottom", "46.4"], ["tank_middle", "50.1"],
    ["tank_middle", "46.4"], ["tank_bottom", "120.2", "°F"],
  ]) {
    const { card, ha, field, button, timers } = harness();
    card.hass = ha;
    assert.equal(button.hidden, false);
    const source = ha.states["sensor." + key];
    source.state = state;
    source.attributes.unit_of_measurement = unit;
    card.hass = ha;
    assert.equal(field(key).dataset.known, "true");
    assert.equal(button.hidden, true, [key, state, unit].join(" "));
    assert.equal(timers.size, 0);
  }
  const { card, ha, button } = harness();
  for (const [key, state] of [["target_temperature", "118.4"], ["tank_bottom", "116.6"], ["tank_middle", "120.2"]]) {
    ha.states["sensor." + key] = { state, attributes: { unit_of_measurement: "°F" } };
  }
  card.hass = ha;
  assert.equal(button.hidden, false);
});

test("T300 never lets a normalized invalid calendar day stand in for the estimate", () => {
  const { card, ha, button, timers } = harness("2026-03-01T14:00:00Z");
  ha.states[id].attributes.valid_until = "2026-03-01T14:01:30Z";
  ha.states[id].state = "2026-02-29T14:25:00Z";
  card.hass = ha;
  assert.equal(button.hidden, true);
  assert.equal(timers.size, 0);
  ha.states[id].state = "2026-03-01T14:25:00Z";
  card.hass = ha;
  assert.equal(button.hidden, false);
  assert.equal(timers.size, 1);
});

test("T300 keeps stable HA values, but rejects restored and invalid readings individually", () => {
  const { card, ha, field, register, button } = harness();
  register("fan_percent", "sensor.fan", "0", { unit_of_measurement: "%" });
  register("heat_rod_target", "sensor.rod", "41", { unit_of_measurement: "°F" });
  for (const obj of Object.values(ha.states)) {
    obj.last_changed = obj.last_updated = "2026-01-01T00:00:00Z";
  }
  const status = card.shadowRoot.querySelector(".status");
  const text = key => field(key).querySelector("strong").textContent;
  card.hass = ha;
  assert.equal(button.hidden, false);
  assert.equal(status.dataset.ready, "true");
  assert.equal(text("fan_percent"), "0\u00a0%");
  assert.equal(text("heat_rod_target"), "41,0\u00a0°F");
  assert.equal(text("tank_middle"), "48,5\u00a0°C");
  for (const value of ["unknown", "unavailable", "NaN", "1e2", "160.1", "-50.1", "", 0, null]) {
    ha.states["sensor.tank_middle"].state = value;
    card.hass = ha;
    assert.equal(text("tank_middle"), "–");
    assert.equal(text("tank_bottom"), "48,5\u00a0°C");
    assert.equal(status.dataset.ready, "false");
    assert.equal(status.querySelector(".short").textContent, "1/2 Fühler");
    assert.equal(button.hidden, true);
  }
  ha.states["sensor.tank_bottom"].attributes.restored = true;
  ha.states["sensor.fan"].state = "101";
  ha.states["sensor.rod"].state = "176.1";
  card.hass = ha;
  assert.equal(status.querySelector(".long").textContent, "Keine Werte");
  for (const key of ["tank_bottom", "fan_percent", "heat_rod_target"]) {
    assert.equal(text(key), "–");
    assert.equal(field(key).dataset.known, "false");
  }
  delete ha.states["sensor.tank_bottom"].attributes.restored;
  ha.states["sensor.tank_middle"].state = "0";
  card.hass = ha;
  assert.equal(text("tank_middle"), "0,0\u00a0°C");
  assert.equal(status.dataset.ready, "true");
});

test("T300 drops cached relay animations and fan command on loss and handles a partial return", () => {
  const { card, ha, field, button, register, timers } = harness();
  register("fan_relay", "binary_sensor.fan", "on");
  register("fan_percent", "sensor.fan", "58", { unit_of_measurement: "%" });
  const status = card.shadowRoot.querySelector(".status");
  const plot = card.shadowRoot.querySelector(".plot");
  const command = () => field("fan_percent").style.getPropertyValue("--command");
  card.hass = ha;
  assert.equal(plot.dataset.fan, "on");
  assert.equal(plot.dataset.compressor, "on");
  assert.equal(command(), "58%");
  card.hass = { ...ha, connection: { connected: false } };
  assert.equal(status.querySelector(".long").textContent, "HA getrennt");
  assert.equal(command(), "");
  for (const key of ["fan", "compressor", "heat", "defrost"]) {
    assert.equal(plot.dataset[key], "unknown");
  }
  assert.ok(card.buttons.every(b => b.disabled));
  assert.equal(timers.size, 0);
  const refreshed = () => ({ ...ha, states: structuredClone(ha.states) });
  card.hass = { ...ha, states: { ...ha.states } };
  assert.equal(status.querySelector(".long").textContent, "Keine Werte");
  assert.equal(plot.dataset.compressor, "unknown");
  assert.ok(card.buttons.every(b => b.disabled));
  assert.equal(button.hidden, true);
  card.hass = { ...ha, states: { ...ha.states, "sensor.tank_middle": { ...ha.states["sensor.tank_middle"] } } };
  assert.equal(status.querySelector(".long").textContent, "Teilweise");
  assert.equal(plot.dataset.fan, "unknown");
  assert.equal(button.hidden, true);
  ha.states["binary_sensor.fan"].state = "off";
  card.hass = refreshed();
  assert.equal(plot.dataset.fan, "off");
  assert.equal(plot.dataset.compressor, "on");
  assert.equal(command(), "58%");
  assert.equal(button.hidden, false);
  assert.equal(timers.size, 1);
  assert.equal(status.dataset.ready, "true");
  card.shadowRoot.click({ target: field("tank_middle") });
  assert.equal(card.lastEvent.detail.entityId, "sensor.tank_middle");
  card.hass = null;
  assert.equal(status.querySelector(".long").textContent, "HA getrennt");
  assert.equal(plot.dataset.compressor, "unknown");
  assert.equal(button.hidden, true);
  assert.equal(timers.size, 0);
  card.hass = ha;
  assert.equal(status.dataset.ready, "false");
  assert.equal(button.hidden, true);
  card.hass = refreshed();
  assert.equal(status.dataset.ready, "true");
  assert.equal(button.hidden, false);
});

test("T300 waits for new reports when a sensor ID moves to a different tank or role", () => {
  const { card, ha, field, button } = harness();
  card.hass = ha;
  const moved = Object.fromEntries(Object.entries(ha.entities).map(([id, row]) =>
    [id, { ...row, device_id: "other" }]));
  card.setConfig({ device_id: "other" });
  card.hass = { ...ha, entities: moved };
  assert.ok(card.buttons.every(b => b.disabled));
  assert.equal(button.hidden, true);
  card.hass = { ...ha, entities: moved, states: structuredClone(ha.states) };
  assert.equal(field("tank_bottom").disabled, false);
  assert.equal(button.hidden, false);
  card.setConfig({ device_id: "tank" });
  card.hass = ha;
  assert.equal(button.hidden, false);
  const swapped = { ...ha.entities };
  for (const [from, to] of [["tank_middle", "tank_bottom"], ["tank_bottom", "tank_middle"]]) {
    swapped["sensor." + from] = { ...ha.entities["sensor." + from], translation_key: "t300_" + to };
  }
  card.hass = { ...ha, entities: swapped };
  assert.equal(field("tank_bottom").disabled, true);
  assert.equal(field("tank_middle").disabled, true);
  assert.equal(button.hidden, true);
  assert.equal(field("target_temperature").disabled, false);
});

test("T300 cannot adopt a cached compressor report from an unselected tank after a rename", () => {
  const { card, ha, field, button, register, timers } = harness();
  const previous = "binary_sensor.compressor_relay";
  const replacement = "binary_sensor.other_compressor";
  ha.states[previous].state = "off";
  register("compressor_relay", replacement, "on");
  ha.entities[replacement].device_id = "other";
  const plot = card.shadowRoot.querySelector(".plot");
  card.setConfig({ device_id: "tank" });
  card.hass = ha;
  assert.equal(plot.dataset.compressor, "off");

  // The registry can arrive before HA replaces the other tank's state object.
  const entities = { ...ha.entities, [replacement]: { ...ha.entities[previous], entity_id: replacement } };
  delete entities[previous];
  card.hass = { ...ha, entities };
  assert.equal(plot.dataset.compressor, "unknown");
  assert.equal(field("compressor_relay").disabled, true);
  assert.equal(field("tank_middle").disabled, false);
  assert.equal(button.hidden, true);
  assert.equal(timers.size, 0);

  card.hass = { ...ha, entities, states: { ...ha.states, [replacement]: { ...ha.states[replacement] } } };
  assert.equal(plot.dataset.compressor, "on");
  assert.equal(button.hidden, true);
  card.hass = { ...card.ha, states: { ...card.ha.states, [id]: { ...ha.states[id] } } };
  assert.equal(button.hidden, false);
  card.shadowRoot.click({ target: field("compressor_relay") });
  assert.equal(card.lastEvent.detail.entityId, replacement);
});

test("T300 waits for a new compressor report when taking over an MQTT contact ID", () => {
  for (const simultaneous of [false, true]) {
    const { card, ha, button, field, register } = harness();
    const relay = "binary_sensor.compressor_relay";
    const contact = "binary_sensor.contact";
    register("contact", contact, "on");
    ha.entities[contact].platform = "mqtt";
    ha.states[relay].state = "off";
    card.hass = ha;
    const entities = { ...ha.entities, [contact]: { ...ha.entities[relay], entity_id: contact } };
    delete entities[relay];
    const fresh = { ...ha.states, [contact]: { ...ha.states[contact] }, [id]: { ...ha.states[id] } };
    if (!simultaneous) {
      card.hass = { ...ha, entities };
      assert.equal(field("compressor_relay").disabled, true);
      assert.equal(card.shadowRoot.querySelector(".plot").dataset.compressor, "unknown");
      assert.equal(button.hidden, true);
    }
    card.hass = { ...ha, entities, states: fresh };
    assert.equal(field("compressor_relay").dataset.on, "true");
    assert.equal(button.hidden, false);
  }
});

test("T300 observes HA disconnection even when detached from the dashboard", () => {
  const { card, ha, button, timers } = harness();
  card.hass = ha;
  assert.equal(button.hidden, false);
  card.isConnected = false;
  card.disconnectedCallback();
  card.hass = { ...ha, connected: false };
  card.hass = ha;
  card.isConnected = true;
  card.connectedCallback();
  assert.equal(card.shadowRoot.querySelector(".plot").dataset.compressor, "unknown");
  assert.equal(button.hidden, true);
  assert.equal(timers.size, 0);
  card.hass = { ...ha, states: structuredClone(ha.states) };
  assert.equal(button.hidden, false);
  assert.equal(timers.size, 1);
});
