const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "../custom_components/proxon_hesp/frontend/proxon-t300-card.js"), "utf8");
const id = "sensor.custom_name";

function harness() {
  let TankCard, now = Date.parse("2026-12-15T16:55:00Z");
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
        button.style = { getPropertyValue: () => "", setProperty() {} };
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
    register(key, "sensor." + key, "48.5", { unit_of_measurement: "°C" });
  }
  for (const key of ["compressor_relay", "heat_rod_relay", "boost_configured", "defrost_relay"]) {
    register(key, "binary_sensor." + key, key === "compressor_relay" ? "on" : "off");
  }
  register("heating_end_estimate", id, "2026-12-15T17:25:00+00:00", {
    device_class: "timestamp", valid_until: "2026-12-15T16:56:30.123456Z"
  });
  const ha = { states, entities, config: { time_zone: "Europe/Berlin" }, language: "de" };
  const button = card.buttons.find(b => b.dataset.key === "heating_end_estimate");
  function expire() {
    assert.equal(timers.size, 1);
    const [[fn, delay]] = timers;
    timers.delete(fn);
    now += delay;
    fn();
  }
  return { card, ha, button, timers, expire };
}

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
    ha => ha.states[id].state = "unavailable",
    ha => ha.states[id].state = "unknown",
    ha => ha.states["binary_sensor.compressor_relay"].state = "off",
    ha => ha.states["binary_sensor.heat_rod_relay"].state = "on",
    ha => ha.states["binary_sensor.boost_configured"].state = "on",
    ha => ha.states["binary_sensor.defrost_relay"].state = "on",
    ha => ha.states["sensor.target_temperature"].state = "unavailable",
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
  assert.equal(button.hidden, false);
  card.setConfig({ device_id: "other" });
  assert.equal(button.hidden, true);
});
