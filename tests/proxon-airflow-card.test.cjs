const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "../custom_components/proxon_hesp/frontend/proxon-airflow-card.js"), "utf8");
const initialTime = Date.parse("2026-11-28T15:42:39Z");
const entities = {
  connection: "binary_sensor.receiver",
  last_update: "sensor.receiver_time",
  outside_temperature: "sensor.outside",
  supply_temperature: "sensor.supply",
  extract_temperature: "sensor.extract",
  exhaust_temperature: "sensor.exhaust",
  supply_rpm: "sensor.supply_rpm",
  extract_rpm: "sensor.extract_rpm",
  controller_fan_level: "sensor.controller_fan_level",
  compressor_rpm: "sensor.compressor_rpm",
  supply_control_percent: "sensor.supply_control",
  extract_control_percent: "sensor.extract_control",
  compressor_command_percent: "sensor.compressor_command",
  compressor_temperature: "sensor.compressor_temperature",
  preheat_outlet_temperature: "sensor.preheat_outlet",
  evaporator_temperature: "sensor.evaporator_temperature",
  condenser_temperature: "sensor.condenser_temperature",
  temperature_before_evaporator: "sensor.before_evaporator",
  temperature_before_condenser: "sensor.before_condenser",
  bypass_status: "binary_sensor.bypass",
  filter_days: "sensor.filter_days",
};
const rawControls = {
  supply_control_raw: "sensor.supply_control_raw",
  extract_control_raw: "sensor.extract_control_raw",
};
function harness(writes = []) {
  let now = initialTime;
  let nextTimer = 0;
  const timers = new Map();
  const registry = new Map();

  class Element {
    constructor() {
      this.nodes = new Map();
      this.events = new Map();
      this.dataset = new Proxy({}, {
        set(target, key, value) { writes.push("data-" + key); return Reflect.set(target, key, value); },
        deleteProperty(target, key) { writes.push("data-" + key); return Reflect.deleteProperty(target, key); },
      });
      for (const key of ["textContent", "disabled", "hidden", "title", "open"]) {
        let current;
        Object.defineProperty(this, key, {
          get: () => current,
          set(value) { writes.push(key); current = value; },
        });
      }
      const style = new Map();
      this.style = {
        setProperty(name, value) { writes.push(name); style.set(name, value); },
        removeProperty(name) { writes.push(name); style.delete(name); },
        getPropertyValue: (name) => style.get(name) ?? "",
      };
      this.textContent = "";
      this.isConnected = true;
    }
    attachShadow() { this.shadowRoot = new Element(); return this.shadowRoot; }
    querySelector(selector) {
      if (!this.nodes.has(selector)) this.nodes.set(selector, new Element());
      return this.nodes.get(selector);
    }
    querySelectorAll(selector) {
      return [this.querySelector(`${selector}#0`), this.querySelector(`${selector}#1`)];
    }
    append(...children) { for (const child of children) child.parentElement = this; }
    getAttribute(name) { return this[name] ?? null; }
    setAttribute(name, value) { writes.push(name); this[name] = value; }
    addEventListener(type, listener) { this.events.set(type, listener); }
    dispatchEvent(event) { this.lastEvent = event; }
    click() { if (!this.disabled) this.events.get("click")(); }
  }

  const context = vm.createContext({
    window: {},
    document: { documentElement: { lang: "de" } },
    navigator: { language: "de-DE" },
    HTMLElement: Element,
    customElements: {
      get: (name) => registry.get(name),
      define: (name, value) => {
        assert.ok(!registry.has(name), `Custom element already defined: ${name}`);
        registry.set(name, value);
      },
    },
    CustomEvent: class { constructor(type, options) { Object.assign(this, { type, ...options }); } },
    Date: class extends Date { static now() { return now; } },
    setTimeout(handler, delay) { const id = ++nextTimer; timers.set(id, { handler, delay }); return id; },
    clearTimeout(id) { timers.delete(id); },
    fetch() { assert.fail("An airflow card may not fetch or send data"); },
  });

  function loadCard() { vm.runInContext(source, context); }
  loadCard();
  const card = new (registry.get("proxon-airflow-card"))();
  const defaults = {
    connection: "on",
    last_update: new Date(initialTime).toISOString(),
    outside_temperature: "-1.5",
    supply_temperature: "32",
    extract_temperature: "20",
    exhaust_temperature: "6",
    supply_rpm: "1800",
    extract_rpm: "0",
    controller_fan_level: "3",
    compressor_rpm: "unknown",
    supply_control_percent: "48",
    extract_control_percent: "0",
    compressor_command_percent: "41",
    compressor_temperature: "64.2",
    preheat_outlet_temperature: "0",
    evaporator_temperature: "-2.5",
    condenser_temperature: "unknown",
    temperature_before_evaporator: "7.4",
    temperature_before_condenser: "24.6",
    bypass_status: "on",
    filter_days: "34",
  };
  function setStates(overrides = {}, formatEntityState, hass = {}, units = {}) {
    const states = Object.fromEntries(Object.entries({ ...defaults, ...overrides })
      .filter(([, state]) => state !== null)
      .map(([key, state]) => {
        const entityId = entities[key] ?? rawControls[key];
        return [entityId, {
          entity_id: entityId,
          state,
          attributes: units[key] ? { unit_of_measurement: units[key] } : {},
          // An unchanged PROXON value can still be fresh on the receiver.
          last_updated: new Date(initialTime - 3600000).toISOString(),
        }];
      }));
    card.hass = { states, language: "de", formatEntityState, callService: () => assert.fail("No service call"), ...hass };
  }
  return { card, context, loadCard, timers, setStates, advance(ms) { now += ms; } };
}

const field = (card, name) => card.shadowRoot.querySelector(`[data-entity="${name}"]`);
const status = (card, name) => field(card, name).querySelector(".metric-status").textContent;
const value = (card, name) => field(card, name).querySelector(".metric-value").textContent;
const detailName = (card, name) => field(card, name).querySelector(".detail-name").textContent;
const pathStates = (card, channel) => card.shadowRoot.querySelectorAll(`.line--${channel}`).map(node => node.dataset.state);

test("each reading has one control in the reading order of the mobile cutaway", () => {
  const { card } = harness();
  const markup = card.shadowRoot.innerHTML;
  const diagramStart = markup.indexOf('<div class="diagram"');
  assert.ok(diagramStart >= 0);
  const diagram = markup.slice(diagramStart, markup.indexOf('<div class="panel"'));
  const bindings = [...diagram.matchAll(/<button[^>]+data-entity="([^"]+)"/g)]
    .map(([, key]) => key);
  assert.deepEqual(bindings, [
    "outside_temperature", "extract_temperature", "exhaust_temperature", "supply_temperature",
    "supply_rpm", "supply_control_percent", "extract_rpm", "extract_control_percent",
    "compressor_rpm", "bypass_status", "preheat_outlet_temperature",
    "temperature_before_evaporator", "temperature_before_condenser",
    "evaporator_temperature", "condenser_temperature",
    "compressor_command_percent", "compressor_temperature",
    "bde_green_led", "compressor_running", "defrost_valve", "heat_cool_valve", "filter_days",
  ]);
  assert.equal((diagram.match(/<button\b/g) ?? []).length, bindings.length);
  const arrows = [...diagram.matchAll(/class="terminal terminal--(\w+) line--\w+" transform="translate\((\d+) (\d+)\) scale\((-?1) 1\)"/g)]
    .map(([, port, x, y, direction]) => [port, [Number(x), Number(y), Number(direction)]]);
  assert.deepEqual(Object.fromEntries(arrows), {
    outside: [106, 184, 1], extract: [974, 184, -1],
    exhaust: [106, 300, -1], supply: [974, 300, 1],
  });
  assert.doesNotMatch(diagram, /class="port-direction"/);
});

test("the card observes width independently of the changing diagram height", () => {
  const { card, context } = harness();
  let observed, resize;
  context.ResizeObserver = class {
    constructor(callback) { resize = width => callback([{ contentRect: { width } }]); }
    observe(target) { observed = target; }
    disconnect() { observed = undefined; }
  };
  card.connectedCallback();
  assert.match(card.shadowRoot.innerHTML, /<div class="layout-width" aria-hidden="true"><\/div>/);
  assert.equal(observed, card.shadowRoot.querySelector(".layout-width"));
  resize(730);
  assert.equal(card.diagnostics.dataset.layout, "compact");
  resize(730.875);
  assert.equal(card.diagnostics.dataset.layout, "compact");
  resize(731);
  assert.equal(card.diagnostics.dataset.layout, "wide");
  card.disconnectedCallback();
  assert.equal(observed, undefined);
});

test("the native mobile disclosure keeps its state and reuses the same detail controls", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates();
  assert.match(card.shadowRoot.innerHTML, /<details class="diagnostics" hidden>\s*<summary\b/);
  assert.equal(card.diagnostics.hidden, false);
  const command = field(card, "compressor_command_percent");
  card.updateReadoutLayout(350);
  assert.equal(card.diagnostics.open, false);
  assert.equal(command.parentElement, card.diagnosticReadings);
  card.diagnostics.open = true;
  setStates({ compressor_command_percent: "37" });
  assert.equal(card.diagnostics.open, true);
  card.updateReadoutLayout(960);
  assert.equal(card.diagnostics.open, true);
  assert.equal(command.parentElement, card.compressorReadout);
  card.updateReadoutLayout(350);
  assert.equal(card.diagnostics.open, true);
  assert.equal(command.parentElement, card.diagnosticReadings);
  command.click();
  assert.equal(card.lastEvent.detail.entityId, entities.compressor_command_percent);
  card.setConfig({ entities: { outside_temperature: entities.outside_temperature } });
  assert.equal(card.diagnostics.hidden, true);
});

test("unchanged HA updates preserve open details without DOM writes and still expire", () => {
  const writes = [];
  const { card, setStates, timers, advance } = harness(writes);
  card.setConfig({ entities: { ...entities, bde_green_led: "binary_sensor.led" }, show_switch_states: true });
  card.updateReadoutLayout(350);
  setStates();
  card.diagnostics.open = true;
  writes.length = 0;

  advance(1000);
  setStates();
  assert.deepEqual(writes, []);
  setStates({ supply_rpm: "1801" });
  assert.deepEqual(writes, ["textContent"]); // Same fan speed bucket.
  assert.equal(card.diagnostics.open, true);

  const [expiry] = timers.values();
  assert.equal(expiry.delay, 29000);
  advance(expiry.delay);
  expiry.handler();
  assert.equal(card.receiver.textContent, "Daten veraltet");
  assert.equal(card.diagnostics.open, true);
  writes.length = 0;
  setStates();
  assert.deepEqual(writes, []);
});

test("internal temperature probes are optional, independently formatted and freshness-gated", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates();
  assert.equal(card.shadowRoot.querySelector(".readout--preheat").hidden, false);
  assert.equal(value(card, "preheat_outlet_temperature"), "0 °C");
  assert.equal(value(card, "evaporator_temperature"), "-2,5 °C");
  assert.equal(value(card, "temperature_before_evaporator"), "7,4 °C");
  assert.equal(value(card, "temperature_before_condenser"), "24,6 °C");
  assert.equal(value(card, "condenser_temperature"), "–");
  assert.equal(status(card, "condenser_temperature"), "Keine Daten");
  assert.equal(value(card, "compressor_temperature"), "64,2 °C");
  assert.equal(card.shadowRoot.querySelector(".compressor-mark").dataset.state, "unknown");
  field(card, "evaporator_temperature").click();
  assert.equal(card.lastEvent.detail.entityId, entities.evaporator_temperature);
  field(card, "temperature_before_condenser").click();
  assert.equal(card.lastEvent.detail.entityId, entities.temperature_before_condenser);

  setStates({ last_update: "2026-11-28T15:41:00Z" });
  assert.equal(value(card, "evaporator_temperature"), "–");
  assert.equal(value(card, "temperature_before_evaporator"), "–");
  assert.equal(value(card, "compressor_temperature"), "–");
  card.setConfig({ entities: {
    ...entities, preheat_outlet_temperature: undefined, compressor_temperature: undefined,
    temperature_before_evaporator: undefined,
  } });
  assert.equal(card.shadowRoot.querySelector(".readout--preheat").hidden, true);
  assert.equal(card.shadowRoot.querySelector(".readout--before-evaporator").hidden, true);
  assert.equal(field(card, "compressor_temperature").hidden, true);
});

test("optional drive commands and bypass status remain independent of airflow", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates({ supply_rpm: "0", supply_control_percent: "48", compressor_command_percent: "101" });
  assert.equal(value(card, "supply_control_percent"), "48 %");
  assert.equal(value(card, "extract_control_percent"), "0 %");
  assert.equal(value(card, "compressor_command_percent"), "–");
  assert.equal(value(card, "bypass_status"), "Ein");
  assert.equal(card.shadowRoot.querySelector(".bypass-mark").dataset.state, "active");
  assert.equal(status(card, "bypass_status"), "");
  assert.equal(field(card, "bypass_status").querySelector(".metric-status").hidden, true);
  assert.deepEqual(pathStates(card, "supply"), ["stopped", "stopped"]);
  field(card, "supply_control_percent").click();
  assert.equal(card.lastEvent.detail.entityId, entities.supply_control_percent);
  setStates({ bypass_status: "off" });
  assert.equal(value(card, "bypass_status"), "Aus");
  assert.equal(card.shadowRoot.querySelector(".bypass-mark").dataset.state, "inactive");
  assert.equal(status(card, "bypass_status"), "");
  assert.equal(field(card, "bypass_status").querySelector(".metric-status").hidden, true);
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);

  setStates({ bypass_status: "on", extract_rpm: "1800" });
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);

  setStates({ bypass_status: "unavailable" });
  assert.equal(status(card, "bypass_status"), "Keine Daten");
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);

  setStates({ last_update: "unknown" });
  assert.equal(value(card, "bypass_status"), "–");
  assert.equal(card.shadowRoot.querySelector(".bypass-mark").dataset.state, "unknown");
  assert.equal(status(card, "bypass_status"), "Empfangszeit fehlt");
  assert.equal(value(card, "supply_control_percent"), "–");
  card.setConfig({ entities: { ...entities, supply_control_percent: undefined } });
  setStates();
  assert.equal(field(card, "supply_control_percent").hidden, true);
});

test("mobile fan bars track valid percentages and clear on raw fallback or stale data", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities: { ...entities, ...rawControls } });
  const bar = key => field(card, key).style.getPropertyValue("--fan-control");
  const supply = "supply_control_percent";
  const extract = "extract_control_percent";
  setStates({ [supply]: "52.5", [extract]: "0" });
  assert.equal(bar(supply), "52.5%");
  assert.equal(bar(extract), "0%");
  assert.equal(bar("compressor_command_percent"), "");

  for (const invalid of ["-1", "101", "unknown", "unavailable", null]) {
    setStates({ [supply]: invalid, supply_control_raw: "5200", [extract]: invalid });
    assert.equal(detailName(card, supply), "Stellwert (Rohwert)");
    assert.equal(bar(supply), "");
    assert.equal(bar(extract), "");
  }

  setStates({ [supply]: "100", [extract]: "42" });
  assert.equal(bar(supply), "100%");
  assert.equal(bar(extract), "42%");
  setStates({ last_update: "unknown" });
  assert.equal(bar(supply), "");
  assert.equal(bar(extract), "");
});

test("each fan shows a fresh unitless raw value only when its percentage is missing", () => {
  const { card, setStates } = harness();
  const supply = "supply_control_percent";
  const extract = "extract_control_percent";
  card.setConfig({ entities: { ...entities, ...rawControls } });
  const unmatched = {
    supply_control_percent: "unavailable", extract_control_percent: "unavailable",
    supply_control_raw: "2000", extract_control_raw: "6000",
    supply_rpm: "707", extract_rpm: "1963",
  };
  setStates(unmatched);
  assert.equal(detailName(card, supply), "Stellwert (Rohwert)");
  assert.equal(detailName(card, extract), "Stellwert (Rohwert)");
  assert.equal(value(card, supply), "2.000");
  assert.equal(value(card, extract), "6.000");
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);
  field(card, supply).click();
  assert.equal(card.lastEvent.detail.entityId, rawControls.supply_control_raw);
  field(card, extract).click();
  assert.equal(card.lastEvent.detail.entityId, rawControls.extract_control_raw);

  setStates({ ...unmatched, supply_control_percent: "0", supply_rpm: "0" });
  assert.equal(detailName(card, supply), "Ansteuerung");
  assert.equal(value(card, supply), "0 %");
  assert.equal(value(card, extract), "6.000");
  assert.deepEqual(pathStates(card, "supply"), ["stopped", "stopped"]);
  field(card, supply).click();
  assert.equal(card.lastEvent.detail.entityId, entities[supply]);
  field(card, extract).click();
  assert.equal(card.lastEvent.detail.entityId, rawControls.extract_control_raw);

  setStates({ ...unmatched, last_update: "2026-11-28T15:41:00Z" });
  assert.equal(value(card, supply), "–");
  assert.equal(value(card, extract), "–");
  assert.deepEqual(pathStates(card, "extract"), ["unknown", "unknown"]);
});

test("a raw-only assignment displays the value and rejects an invalid reading", () => {
  const { card, setStates } = harness();
  const supply = "supply_control_percent";
  card.setConfig({ entities: { ...entities, [supply]: undefined, ...rawControls } });
  setStates({ supply_control_raw: "0", extract_control_raw: "6000" });
  assert.equal(field(card, supply).hidden, false);
  assert.equal(value(card, supply), "0");
  assert.equal(detailName(card, supply), "Stellwert (Rohwert)");
  assert.equal(value(card, "extract_control_percent"), "0 %");
  for (const state of ["-1", "10001", "unavailable"]) {
    setStates({ supply_control_raw: state });
    assert.equal(value(card, supply), "–");
  }
  setStates({ connection: "off", supply_control_raw: "2000" });
  assert.equal(value(card, supply), "–");
});

test("flow, compressor and endpoint temperatures use independent verified readings", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates();
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  assert.deepEqual(pathStates(card, "extract"), ["stopped", "stopped"]);
  assert.equal(field(card, "compressor_rpm").dataset.state, "unknown");
  assert.equal(status(card, "extract_rpm"), "Stillstand");
  assert.equal(value(card, "extract_rpm"), "0 U/min");
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  assert.equal(status(card, "supply_rpm"), "Läuft");
  setStates({ compressor_rpm: "2016", supply_rpm: "unavailable", extract_rpm: "1570" });
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);
  assert.equal(field(card, "compressor_rpm").dataset.state, "running");
});

test("the machine palette follows live Home Assistant theme changes", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates({}, undefined, { themes: { darkMode: true } });
  assert.equal(card.diagram.dataset.theme, "dark");
  setStates({}, undefined, { themes: { darkMode: false } });
  assert.equal(card.diagram.dataset.theme, "light");
  assert.equal(card.diagram.dataset.supplyTone, "warm");
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  setStates({}, undefined, { themes: { darkMode: true } });
  assert.equal(card.diagram.dataset.theme, "dark");
});

test("coil colors reflect local temperature differences with fresh compressor and fan speeds", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  const heating = {
    compressor_rpm: "2250", extract_rpm: "1550",
    evaporator_temperature: "-2.5", temperature_before_evaporator: "7.4",
    condenser_temperature: "38", temperature_before_condenser: "24.6",
  };
  const tones = () => [card.diagram.dataset.evaporatorTone, card.diagram.dataset.condenserTone];
  const compressor = card.shadowRoot.querySelector(".compressor-mark");
  setStates(heating);
  assert.deepEqual(tones(), ["cool", "warm"]);
  assert.equal(compressor.dataset.state, "running");
  assert.equal(status(card, "compressor_rpm"), "Läuft");
  assert.equal(status(card, "evaporator_temperature"), "Kühler als Luft davor");
  assert.equal(status(card, "condenser_temperature"), "Wärmer als Luft davor");

  setStates({ ...heating, evaporator_temperature: "37", condenser_temperature: "15" });
  assert.deepEqual(tones(), ["warm", "cool"]);
  setStates({ ...heating, extract_rpm: "0" });
  assert.deepEqual(tones(), ["unknown", "warm"]);
  setStates({ ...heating, temperature_before_condenser: "unavailable" });
  assert.deepEqual(tones(), ["cool", "unknown"]);

  setStates({ ...heating, evaporator_temperature: "46.4", condenser_temperature: "296.75" },
    undefined, {}, { evaporator_temperature: "°F", condenser_temperature: "K" });
  assert.deepEqual(tones(), ["balanced", "balanced"]);
  assert.equal(status(card, "evaporator_temperature"), "");
  assert.equal(status(card, "condenser_temperature"), "");

  setStates({ ...heating, compressor_rpm: "0", compressor_command_percent: "30" });
  assert.deepEqual(tones(), ["unknown", "unknown"]);
  assert.equal(compressor.dataset.state, "stopped");
  assert.equal(status(card, "compressor_rpm"), "Stillstand");
  for (const overrides of [{ compressor_rpm: "unavailable" }, { connection: "off" },
    { last_update: "2026-11-28T15:41:00Z" }]) {
    setStates({ ...heating, ...overrides });
    assert.deepEqual(tones(), ["unknown", "unknown"]);
    assert.equal(compressor.dataset.state, "unknown");
  }
});

test("the optional status row uses distinct binary sources, honors expiry and opens details", () => {
  const { card, setStates, timers, advance } = harness();
  const led = "binary_sensor.led";
  const compressor = "binary_sensor.motor";
  const valves = { defrost_valve: "binary_sensor.defrost", heat_cool_valve: "binary_sensor.reversing" };
  const registry = {
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    [led]: registered(led, "bde_green_led"),
    [compressor]: registered(compressor, "compressor_running"),
    "binary_sensor.other": registered("binary_sensor.other", "bde_green_led", "other"),
  };
  const update = (connected = true) => setStates({}, undefined, {
    connected, entities: registry,
    states: {
      [entities.connection]: { state: "on" },
      [entities.last_update]: { state: new Date(initialTime).toISOString() },
      [led]: { state: "on", attributes: { state_basis: "inferred_continuity" } },
      [compressor]: { state: "off" },
      [valves.defrost_valve]: { state: "unavailable" },
      [valves.heat_cool_valve]: { state: "on" },
    },
  });
  card.setConfig({});
  update();
  assert.equal(card.switchRow.hidden, true);
  card.setConfig({ show_switch_states: true, entities: valves });
  assert.equal(card.switchRow.hidden, false);
  assert.equal(value(card, "bde_green_led"), "≈ Ein");
  assert.equal(value(card, "compressor_running"), "Aus");
  assert.equal(value(card, "defrost_valve"), "–");
  assert.equal(value(card, "heat_cool_valve"), "Ein");
  field(card, "heat_cool_valve").click();
  assert.equal(card.lastEvent.detail.entityId, valves.heat_cool_valve);
  advance(31000);
  [...timers.values()][0].handler();
  assert.equal(value(card, "heat_cool_valve"), "–");
  update(false);
  assert.equal(field(card, "bde_green_led").disabled, true);
  assert.equal(value(card, "bde_green_led"), "–");
});

test("the automatically matched filter timer shows a shared, read-only alert at zero days", () => {
  const { card, setStates, timers, advance } = harness();
  card.setConfig({});
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    [entities.filter_days]: registered(entities.filter_days, "filter_days"),
    "sensor.other_filter": registered("sensor.other_filter", "filter_days", "other"),
  };
  const update = (overrides = {}) => setStates(overrides, undefined, { entities: registry });
  const notice = card.filterNotice;
  assert.match(card.shadowRoot.innerHTML, /class="filter-notice"[^>]+ hidden>/);
  assert.equal((card.shadowRoot.innerHTML.match(/class="filter-alert"/g) ?? []).length, 2);
  for (const filterDays of ["1", "34", "-1", "0.5", "unavailable", null]) {
    update({ filter_days: filterDays });
    assert.equal(card.diagram.dataset.filterState, "neutral");
    assert.equal(notice.hidden, true);
  }
  update({ filter_days: "0", connection: "off", last_update: new Date(initialTime - 1000).toISOString() });
  assert.equal(notice.hidden, true);
  update({ filter_days: "0", compressor_rpm: "0" });
  assert.equal(notice.hidden, true);
  advance(1000);
  update({ filter_days: "0", compressor_rpm: "0", last_update: new Date(initialTime + 1000).toISOString() });
  assert.equal(card.diagram.dataset.filterState, "due");
  assert.equal(notice.hidden, false);
  notice.click();
  assert.equal(card.lastEvent.detail.entityId, entities.filter_days);
  assert.equal(card.lastEvent.type, "hass-more-info");

  advance(30000);
  [...timers.values()][0].handler();
  assert.equal(card.diagram.dataset.filterState, "neutral");
  assert.equal(notice.hidden, true);
});

test("outlet colors follow measured temperatures relative to room extract air", () => {
  const { card, setStates } = harness();
  const tones = () => [card.diagram.dataset.supplyTone, card.diagram.dataset.exhaustTone];
  const notes = () => [status(card, "supply_temperature"), status(card, "exhaust_temperature")];
  card.setConfig({ entities });
  setStates();
  assert.deepEqual(tones(), ["warm", "cool"]);
  assert.deepEqual(notes(), ["Wärmer als Abluft", "Kühler als Abluft"]);

  // The supply has been cooled relative to incoming air, but is still warmer than extract air.
  setStates({ outside_temperature: "34", supply_temperature: "25", extract_temperature: "22" });
  assert.deepEqual(tones(), ["warm", "cool"]);
  assert.deepEqual(notes(), ["Wärmer als Abluft", "Kühler als Abluft"]);

  setStates({ outside_temperature: "33", extract_temperature: "25",
    supply_temperature: "18", exhaust_temperature: "31", bypass_status: "off" });
  assert.deepEqual(tones(), ["cool", "warm"]);

  setStates({ outside_temperature: "32", extract_temperature: "25",
    supply_temperature: "26", exhaust_temperature: "24", bypass_status: "on" });
  assert.deepEqual(tones(), ["balanced", "balanced"]);
  assert.deepEqual(notes(), ["Ähnlich wie Abluft", "Ähnlich wie Abluft"]);

  setStates({ extract_temperature: "22", supply_temperature: "73.4", exhaust_temperature: "294.15" },
    undefined, {}, { supply_temperature: "°F", exhaust_temperature: "K" });
  assert.deepEqual(tones(), ["balanced", "balanced"]);

  setStates({ extract_temperature: "25", supply_temperature: "68", exhaust_temperature: "303.15" },
    undefined, {}, { supply_temperature: "°F", exhaust_temperature: "K" });
  assert.deepEqual(tones(), ["cool", "warm"]);

  setStates({ supply_temperature: "unavailable", extract_rpm: "1800" });
  assert.deepEqual(tones(), ["unknown", "cool"]);
  assert.deepEqual(notes(), ["Keine Daten", "Kühler als Abluft"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);
  setStates({ extract_temperature: "unknown" });
  assert.deepEqual(tones(), ["unknown", "unknown"]);
  assert.deepEqual(notes(), ["Vergleich fehlt", "Vergleich fehlt"]);
  setStates({ supply_temperature: "30" }, undefined, {}, { supply_temperature: "rpm" });
  assert.deepEqual(tones(), ["unknown", "cool"]);
  setStates({ last_update: "2026-11-28T15:41:00Z" });
  assert.deepEqual(tones(), ["unknown", "unknown"]);
});

test("the two fans and air paths use their own reported speed and stop separately", () => {
  const { card, setStates } = harness();
  const period = (key, part) => card.motionStyles[key][part]
    .getPropertyValue(part === "duct" ? "--duct-period" : "--fan-period");
  card.setConfig({ entities });
  // Both readings belonged to the same tier in the previous animation.
  setStates({ supply_rpm: "1540", extract_rpm: "1780" });
  for (const part of ["duct", "fan"]) {
    assert.ok(parseFloat(period("supply_rpm", part)) > parseFloat(period("extract_rpm", part)));
  }
  const fanPeriod = period("supply_rpm", "fan");
  setStates({ supply_rpm: "1542", extract_rpm: "0", controller_fan_level: "4" });
  assert.equal(period("supply_rpm", "fan"), fanPeriod);
  assert.deepEqual(pathStates(card, "extract"), ["stopped", "stopped"]);
  assert.equal(period("extract_rpm", "duct"), "");
  assert.equal(period("extract_rpm", "fan"), "");
  setStates({ extract_rpm: "unavailable", controller_fan_level: "4" });
  assert.deepEqual(pathStates(card, "extract"), ["unknown", "unknown"]);
  assert.equal(period("extract_rpm", "fan"), "");
  setStates({ last_update: "2026-11-28T15:41:00Z", supply_rpm: "2300", extract_rpm: "2300" });
  assert.equal(period("supply_rpm", "duct"), "");
  assert.equal(period("supply_rpm", "fan"), "");
});

test("only a valid fresh actual stage supplies the optional airflow modifier", () => {
  const { card, setStates } = harness();
  card.setConfig({});
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
    [entities.controller_fan_level]: registered(entities.controller_fan_level, "controller_fan_level"),
    "sensor.requested_stage": registered("sensor.requested_stage", "fan_level"),
  };
  for (const stage of ["1", "2", "3", "4", "0", "5", "2.5", "unknown", "unavailable", null]) {
    setStates({ controller_fan_level: stage }, undefined, { entities: registry });
    assert.equal(card.diagram.dataset.fanStage, ["1", "2", "3", "4"].includes(stage) ? stage : undefined);
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  }
  card.hass = {
    ...card.ha,
    states: { ...card.ha.states, "sensor.requested_stage": { state: "4" } },
  };
  assert.equal(card.diagram.dataset.fanStage, undefined);
  card.setConfig({ entities });
  setStates({ last_update: "2026-11-28T15:41:00Z" });
  assert.equal(card.diagram.dataset.fanStage, undefined);
  setStates({ connection: "off" });
  assert.equal(card.diagram.dataset.fanStage, undefined);
});

test("disconnect, missing receipt, stale readings and missing entities are distinct", () => {
  const { card, setStates, timers, advance } = harness();
  card.setConfig({ entities, max_age_seconds: 10 });
  setStates({ connection: "off", last_update: new Date(initialTime - 1000).toISOString() });
  assert.equal(status(card, "supply_rpm"), "Verbindung getrennt");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.equal(timers.size, 0);
  setStates({ connection: null });
  assert.equal(status(card, "supply_rpm"), "Verbindung unbekannt");
  setStates({ last_update: "unknown" });
  assert.equal(status(card, "supply_rpm"), "Empfangszeit fehlt");
  setStates({ supply_rpm: null });
  assert.equal(status(card, "supply_rpm"), "Keine Daten");
  assert.equal(field(card, "supply_rpm").disabled, true);
  assert.equal(timers.size, 1);
  const { handler, delay } = [...timers.values()][0];
  assert.equal(delay, 10000);
  advance(delay);
  handler();
  assert.equal(status(card, "extract_rpm"), "Daten veraltet");
  assert.deepEqual(pathStates(card, "extract"), ["unknown", "unknown"]);
  assert.equal(timers.size, 0);
});

test("a normalized invalid receipt cannot animate the P2 or raise a filter alert", () => {
  const { card, setStates, timers, advance } = harness();
  card.setConfig({ entities });
  const instant = "2027-03-01T00:00:00Z";
  advance(Date.parse(instant) - initialTime);
  for (const last_update of ["2027-02-29T00:00:00Z", "2027-02-28T24:00:00Z"]) {
    setStates({ last_update, filter_days: "0" });
    assert.equal(card.receiver.textContent, "Empfangszeit fehlt");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(card.filterNotice.hidden, true);
    assert.equal(timers.size, 0);
  }
  setStates({ last_update: "2027-02-28T23:00:00-01:00", filter_days: "0" });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  assert.equal(card.filterNotice.hidden, false);
  assert.equal(timers.size, 1);
});

test("card opens the native entity dialog and removes the receipt timer on detach", () => {
  const { card, setStates, timers } = harness();
  card.setConfig({ entities, name: "<b>Literal</b>" });
  setStates();
  assert.equal(card.shadowRoot.querySelector("h2").textContent, "<b>Literal</b>");
  field(card, "supply_rpm").click();
  assert.equal(card.lastEvent.type, "hass-more-info");
  assert.equal(card.lastEvent.detail.entityId, entities.supply_rpm);
  assert.equal(card.lastEvent.bubbles, true);
  assert.equal(card.lastEvent.composed, true);
  setStates({ supply_rpm: "-10" });
  assert.equal(status(card, "supply_rpm"), "Keine Daten");
  assert.equal(timers.size, 1);
  card.isConnected = false;
  card.disconnectedCallback();
  assert.equal(timers.size, 0);
  assert.match(card.shadowRoot.innerHTML, /prefers-reduced-motion: reduce[\s\S]*animation: none/);
});

test("the receiver button opens gateway details in every state with an entity", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  const receiver = card.shadowRoot.querySelector(".receiver");
  assert.match(card.shadowRoot.innerHTML, /<button type="button" class="receiver"/);
  for (const [states, label] of [
    [{}, "Empfang aktiv"],
    [{ last_update: "2026-11-28T15:00:00Z" }, "Daten veraltet"],
    [{ connection: "off" }, "Verbindung getrennt"],
  ]) {
    setStates(states);
    assert.equal(receiver.textContent, label);
    assert.equal(receiver.disabled, false);
    receiver.click();
    assert.equal(card.lastEvent.type, "hass-more-info");
    assert.equal(card.lastEvent.detail.entityId, entities.connection);
    assert.equal(card.lastEvent.bubbles, true);
    assert.equal(card.lastEvent.composed, true);
  }
  card.lastEvent = null;
  setStates({ connection: null });
  assert.equal(receiver.disabled, true);
  receiver.click();
  assert.equal(card.lastEvent, null);
});


function registered(entityId, translationKey, deviceId = "central", platform = "proxon_hesp") {
  return {
    entity_id: entityId,
    translation_key: translationKey,
    device_id: deviceId,
    platform,
  };
}

function panelHarness() {
  const { card, timers, advance } = harness();
  const ha = { entities: {}, states: {}, devices: { central: { config_entries: ["p2"] } }, language: "de" };
  const calls = [];
  ha.callService = async (domain, name, data) => calls.push([domain, name, data.config_entry_id]);
  function add(id, key, state, device) {
    ha.entities[id] = registered(id, key, device);
    ha.states[id] = { state, attributes: { unit_of_measurement: "°C" } };
  }
  add("sensor.fresh", "temperature_fresh", "4");
  add("select.mode", "bde_control_mode", "comfort");
  add("select.eco", "bde_control_eco_level", "unavailable");
  add("number.renamed", "bde_control_target", "21");
  add("switch.go", "bde_control_boost", "off");
  add("switch.heat", "bde_control_ptc", "unknown");
  add("switch.other", "bde_control_cooling", "on", "other");
  add("number.preset", "bde_control_duration", "unavailable");
  card.setConfig({});
  card.hass = ha;
  const edit = key => card.shadowRoot.querySelector(`[data-panel="${key}"]`);
  return { card, ha, calls, edit, timers, advance };
}

test("P2 controls use this panel's HA dialogs and only read missing baselines on demand", async () => {
  const { card, ha, calls, edit } = panelHarness();
  assert.equal(edit("cooling").hidden, true);
  assert.equal(edit("eco_level").hidden, true);
  edit("target").click();
  assert.equal(card.lastEvent.detail.entityId, "number.renamed");
  assert.deepEqual(calls, []);
  await edit("duration").events.get("click")();
  await edit("ptc").events.get("click")();
  assert.deepEqual(calls, [["proxon_hesp", "read_bde_boost_preset", "p2"], ["proxon_hesp", "read_bde_permissions", "p2"]]);
  ha.states["number.preset"] = { state: "35", attributes: { unit_of_measurement: "min" } };
  card.hass = ha;
  edit("duration").click();
  assert.equal(card.lastEvent.detail.entityId, "number.preset");
  ha.states["select.mode"] = { state: "eco_winter" };
  ha.states["select.eco"] = { state: "2" };
  card.hass = ha;
  assert.equal(edit("boost").hidden, true);
  assert.equal(edit("duration").hidden, true);
  edit("eco_level").click();
  assert.equal(card.lastEvent.detail.entityId, "select.eco");
  card.hass = { ...ha, connected: false };
  assert.equal(card.panel.hidden, true);
  assert.equal(calls.length, 2);
});

test("P2 controls show this panel's pending command without predicting the mode or repeating a request", async () => {
  const { card, ha, calls, edit, timers, advance } = panelHarness();
  const notice = card.panel.querySelector(".command");
  ha.entities = { ...ha.entities,
    "sensor.other": registered("sensor.other", "bde_command_status", "other"),
    "sensor.request": registered("sensor.request", "bde_command_status"),
  };
  ha.states["sensor.other"] = { state: "preparing" };
  const update = state => {
    ha.states["sensor.request"] = { state, attributes: { setting: "mode" }, last_updated: new Date(initialTime).toISOString() };
    card.hass = ha;
  };
  update("preparing");
  assert.equal(notice.textContent, "Betriebsart · Voraussetzungen werden geprüft …");
  assert.equal(edit("mode").querySelector("b").textContent, "Komfort");
  for (const key of ["mode", "target", "boost", "duration"]) {
    assert.equal(edit(key).disabled, true);
    await card.openControl(key);
  }
  assert.deepEqual(calls, []);
  assert.equal(card.lastEvent, undefined);
  update("confirming");
  assert.match(notice.textContent, /Bestätigung steht aus/);
  assert.equal(edit("mode").disabled, true);
  update("aborted");
  assert.match(notice.textContent, /Kein Stellbefehl gesendet/);
  assert.equal(edit("mode").disabled, false);
  const [{ delay, handler }] = timers.values();
  assert.equal(delay, 30_000);
  advance(delay);
  handler();
  assert.equal(notice.textContent, "");
  ha.entities = { ...ha.entities, "sensor.request": { ...ha.entities["sensor.request"], disabled_by: "user" } };
  update("preparing");
  assert.equal(notice.textContent, "");
  assert.equal(edit("mode").disabled, false);
});

test("P2 controls keep fresh blocked values visible and allow stopping boost unless blocked", async () => {
  const { card, ha, calls, edit } = panelHarness();
  const label = key => edit(key).querySelector("b").textContent;
  ha.states["number.renamed"].attributes.write_blocked = true;
  card.hass = ha;
  assert.equal(label("target"), "21 °C");
  assert.equal(edit("target").disabled, true);
  assert.equal(edit("target").querySelector(".read-only").hidden, false);
  assert.equal(edit("target").getAttribute("aria-label"), "Solltemperatur, 21 °C, Nur Anzeige");
  await card.openControl("target");
  assert.equal(card.lastEvent, undefined);
  ha.states["number.renamed"].attributes.write_blocked = false;
  ha.states["switch.go"] = { state: "on", attributes: { remaining_minutes: 8 } };
  ha.states["switch.heat"] = { state: "off" };
  card.hass = ha;
  assert.equal(label("mode"), "Komfort");
  assert.equal(label("target"), "21 °C");
  assert.equal(label("ptc"), "Gesperrt");
  assert.equal(label("boost"), "Ein · ≈ 8 min");
  for (const key of ["mode", "target", "ptc", "duration"]) assert.equal(edit(key).disabled, true);
  await card.openControl("duration");
  assert.deepEqual(calls, []);
  edit("boost").click();
  assert.equal(card.lastEvent.detail.entityId, "switch.go");
  ha.states["switch.go"].attributes.write_blocked = true;
  card.hass = ha;
  assert.equal(edit("boost").disabled, true);
  assert.equal(label("boost"), "Ein · ≈ 8 min");
  ha.states["switch.go"] = { state: "off" };
  card.hass = ha;
  assert.equal(edit("target").disabled, false);
  assert.equal(edit("target").title, "");
  ha.states["sensor.fresh"] = { state: "unavailable" };
  card.hass = ha;
  assert.equal(label("target"), "Nicht verfügbar");
  assert.equal(edit("target").disabled, true);
});

test("P2 mode distinguishes a write lock from loss of the validated mode", () => {
  const { card, ha, calls, edit } = panelHarness();
  ha.entities = { ...ha.entities, "sensor.mode": registered("sensor.mode", "operating_mode") };
  ha.states["sensor.mode"] = { state: "eco_winter" };
  ha.states["select.mode"] = { state: "eco_winter", attributes: { write_blocked: true } };
  card.hass = { ...ha, language: "en" };
  assert.equal(edit("mode").hidden, false);
  assert.equal(edit("mode").disabled, true);
  assert.equal(edit("mode").getAttribute("aria-label"), "Operating mode, Eco winter, Read only");
  // An older passive value must never replace a rejected mode.
  ha.states["select.mode"] = { state: "unavailable" };
  card.hass = ha;
  assert.equal(edit("mode").querySelector("b").textContent, "Nicht verfügbar");
  assert.equal(edit("mode").querySelector(".read-only").hidden, true);
  const { "select.mode": omitted, ...entities } = ha.entities;
  card.hass = { ...ha, entities };
  assert.equal(edit("mode").hidden, true);
  assert.deepEqual(calls, []);
});

test("the bundle appears once in the HA picker and offers the native PROXON device selector", () => {
  const { card, context, loadCard } = harness();
  loadCard();
  assert.equal(context.window.customCards.length, 1);
  assert.equal(context.window.customCards[0].type, "proxon-airflow-card");
  assert.equal(context.window.customCards[0].preview, true);
  const form = card.constructor.getConfigForm();
  assert.equal(form.schema[0].name, "device_id");
  const filters = Array.from(form.schema[0].selector.device.filter);
  assert.ok(filters.every(({ integration }) => integration === "proxon_hesp"));
  assert.deepEqual(filters.map(({ model }) => model), ["PROXON (HESP)", "PROXON P2 (HESP)"]);
});

test("a default installation shows its available measurements without optional diagnostics", () => {
  const { card, setStates, timers } = harness();
  card.setConfig({});
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.preheat_outlet_temperature]: registered(entities.preheat_outlet_temperature, "temperature_after_preheater"),
    [entities.evaporator_temperature]: registered(entities.evaporator_temperature, "temperature_evaporator"),
    [entities.extract_temperature]: registered(entities.extract_temperature, "temperature_extract", "other", "some_other_integration"),
  };
  setStates({}, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Messwerte verfügbar");
  assert.equal(card.receiver.disabled, true);
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  assert.equal(value(card, "preheat_outlet_temperature"), "0 °C");
  assert.equal(value(card, "evaporator_temperature"), "-2,5 °C");
  assert.equal(value(card, "extract_temperature"), "–");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.equal(timers.size, 0);
  field(card, "outside_temperature").click();
  assert.equal(card.lastEvent.detail.entityId, entities.outside_temperature);
  setStates({
    outside_temperature: "unavailable", preheat_outlet_temperature: "unavailable", evaporator_temperature: null,
  }, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Keine Daten");
  assert.equal(value(card, "outside_temperature"), "–");
});

test("multiple installations stay distinct and renamed entities replace the previous binding", () => {
  const { card, setStates } = harness();
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.supply_temperature]: registered(entities.supply_temperature, "temperature_supply", "other"),
    [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm", "other"),
  };
  card.setConfig({});
  setStates({}, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Bitte PROXON-Zentralgerät auswählen");
  assert.equal(value(card, "outside_temperature"), "–");
  card.setConfig({ device_id: "other" });
  assert.equal(card.receiver.textContent, "Messwerte verfügbar");
  assert.equal(value(card, "supply_temperature"), "32 °C");
  assert.equal(value(card, "outside_temperature"), "–");
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);

  const renamed = "sensor.renamed_supply";
  card.hass = {
    ...card.ha,
    states: { ...card.ha.states, [renamed]: { state: "33.1" } },
    entities: {
      [renamed]: registered(renamed, "temperature_supply", "other"),
      [entities.outside_temperature]: registry[entities.outside_temperature],
    },
  };
  assert.equal(value(card, "supply_temperature"), "33,1 °C");
  field(card, "supply_temperature").click();
  assert.equal(card.lastEvent.detail.entityId, renamed);
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
});

test("duplicate roles do not choose a value or skip a diagnostic based on registry order", () => {
  const { card, setStates } = harness();
  const normal = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.supply_temperature]: registered(entities.supply_temperature, "temperature_supply"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    [entities.connection]: registered(entities.connection, "connection"),
  };
  card.setConfig({});
  for (const [role, id] of [
    ["temperature_fresh", entities.exhaust_temperature],
    ["last_valid_received", "sensor.other_time"],
    ["connection", "binary_sensor.other_connection"],
  ]) {
    const extra = { [id]: registered(id, role) };
    for (const registry of [{ ...normal, ...extra }, { ...extra, ...normal }]) {
      setStates({}, undefined, { entities: registry });
      assert.equal(value(card, "outside_temperature"), "–");
      assert.equal(value(card, "supply_temperature"), role === "temperature_fresh" ? "32 °C" : "–");
    }
  }
  card.setConfig({ entities: { connection: entities.connection } });
  setStates({}, undefined, { entities: {
    ...normal, "binary_sensor.duplicate": registered("binary_sensor.duplicate", "connection"),
  } });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  card.hass = null;
  assert.equal(card.receiver.textContent, "HA getrennt");
  assert.equal(value(card, "supply_temperature"), "–");
  setStates({}, undefined, { entities: normal });
  assert.equal(value(card, "supply_temperature"), "32 °C");
});

test("diagnostic bindings preserve disconnect and timeout gates, with optional entity overrides", () => {
  const { card, setStates } = harness();
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    [entities.compressor_temperature]: registered(entities.compressor_temperature, "temperature_compressor"),
    [entities.condenser_temperature]: registered(entities.condenser_temperature, "temperature_condenser"),
  };
  card.setConfig({ entities: {
    outside_temperature: entities.exhaust_temperature,
    condenser_temperature: null,
  } });
  setStates({ condenser_temperature: "30.8" }, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  assert.equal(value(card, "outside_temperature"), "6 °C");
  assert.equal(value(card, "compressor_temperature"), "64,2 °C");
  assert.equal(card.shadowRoot.querySelector(".readout--condenser").hidden, true);
  card.receiver.click();
  assert.equal(card.lastEvent.detail.entityId, entities.connection);
  setStates({ last_update: "unknown" }, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Empfangszeit fehlt");
  assert.equal(value(card, "outside_temperature"), "–");
  setStates({ connection: "off" }, undefined, { entities: registry });
  assert.equal(card.receiver.textContent, "Verbindung getrennt");
  assert.equal(value(card, "outside_temperature"), "–");
});

test("English presentation follows Home Assistant's language", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities });
  setStates({}, undefined, { language: "en-GB" });
  assert.equal(card.heading.textContent, "Airflow in the central unit");
  assert.equal(card.receiver.textContent, "Reception active");
  assert.equal(status(card, "supply_rpm"), "Running");
  assert.equal(detailName(card, "compressor_command_percent"), "Command");
  assert.equal(detailName(card, "compressor_temperature"), "Temperature");
  assert.equal(value(card, "bypass_status"), "On");
  assert.equal(status(card, "bypass_status"), "");
  assert.equal(status(card, "supply_temperature"), "Warmer than extract air");
  assert.equal(value(card, "outside_temperature"), "-1.5 °C");
});

test("restored HA placeholders cannot drive paths, switching states or gateway freshness", () => {
  const { card, setStates, timers } = harness();
  const led = "binary_sensor.led";
  card.setConfig({ entities: { ...entities, bde_green_led: led }, show_switch_states: true });
  const restore = (...ids) => {
    const states = { ...card.ha.states };
    for (const id of ids) {
      states[id] = { ...states[id], attributes: { ...states[id].attributes, restored: true } };
    }
    card.hass = { ...card.ha, states };
  };
  setStates({ compressor_rpm: "2150", filter_days: "0" });
  card.hass = { ...card.ha, states: { ...card.ha.states, [led]: { state: "on" } } };
  assert.equal(value(card, "bde_green_led"), "Ein");
  assert.equal(card.filterNotice.hidden, false);
  restore(led, entities.supply_rpm, entities.compressor_rpm, entities.controller_fan_level,
    entities.filter_days, entities.bypass_status, entities.extract_temperature);
  assert.equal(value(card, "bde_green_led"), "–");
  assert.equal(value(card, "bypass_status"), "–");
  assert.equal(card.diagram.dataset.fanStage, undefined);
  assert.equal(card.diagram.dataset.supplyTone, "unknown");
  assert.equal(card.compressor.dataset.state, "unknown");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.equal(card.filterNotice.hidden, true);
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  restore(entities.last_update);
  assert.equal(card.receiver.textContent, "Empfangszeit fehlt");
  assert.equal(value(card, "outside_temperature"), "–");
  assert.equal(timers.size, 0);
  setStates();
  restore(entities.connection);
  assert.equal(card.receiver.textContent, "Verbindung unbekannt");
  assert.equal(value(card, "supply_rpm"), "–");
});

test("display, animation and coil tones share the same plausible measurements", () => {
  const { card, setStates } = harness();
  card.setConfig({ entities: { ...entities, ...rawControls } });
  for (const invalid of ["0x0", "0b0", "NaN", "Infinity", "", "  ", "0rpm"]) {
    setStates({ filter_days: invalid, supply_rpm: invalid,
      supply_control_percent: invalid, supply_control_raw: invalid });
    assert.equal(card.filterNotice.hidden, true);
    assert.equal(value(card, "supply_control_percent"), "–");
    assert.equal(value(card, "supply_rpm"), "–");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  }
  setStates({
    compressor_rpm: "10001", extract_rpm: "1600", supply_rpm: "10001",
    supply_temperature: "303", exhaust_temperature: "-50.1", outside_temperature: "-50",
  }, undefined, {}, { supply_temperature: "°F", outside_temperature: "°C" });
  assert.equal(value(card, "outside_temperature"), "-50 °C");
  assert.equal(value(card, "supply_temperature"), "–");
  assert.equal(value(card, "exhaust_temperature"), "–");
  assert.equal(card.compressor.dataset.state, "unknown");
  assert.equal(card.diagram.dataset.evaporatorTone, "unknown");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);
  setStates({ compressor_rpm: "10000", filter_days: "0", condenser_temperature: "38" },
    undefined, {}, { supply_temperature: "rpm", supply_rpm: "%", compressor_rpm: "rpm",
      filter_days: "°C", supply_control_percent: "W" });
  assert.equal(card.compressor.dataset.state, "running");
  assert.equal(value(card, "supply_temperature"), "–");
  assert.equal(value(card, "supply_control_percent"), "–");
  assert.equal(card.filterNotice.hidden, true);
  assert.equal(card.diagram.dataset.condenserTone, "unknown");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
});

test("disabled automatic diagnostics do not block individual fresh HA measurements", () => {
  const { card, setStates, advance, timers } = harness();
  const registry = {
    [entities.connection]: { ...registered(entities.connection, "connection"), disabled_by: "integration" },
    [entities.last_update]: { ...registered(entities.last_update, "last_valid_received"), disabled_by: "user" },
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
  };
  card.setConfig({});
  const update = (values) => setStates({ connection: null, last_update: null, ...values },
    undefined, { entities: registry });
  update({});
  assert.equal(card.receiver.textContent, "Messwerte verfügbar");
  advance(3600000);
  update({});
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  assert.equal(timers.size, 0);
  update({ outside_temperature: "unavailable", supply_rpm: "-1" });
  assert.equal(card.receiver.textContent, "Keine Daten");
  assert.equal(value(card, "supply_rpm"), "–");
  card.setConfig({ entities: { last_update: entities.last_update } });
  update({});
  assert.equal(card.receiver.textContent, "Empfangszeit fehlt");
  card.setConfig({ entities: { connection: entities.connection } });
  assert.equal(card.receiver.textContent, "Verbindung unbekannt");
});

test("a disconnected HA snapshot is cleared and fresh measurements recover individually", () => {
  const { card, setStates, advance, timers } = harness();
  card.setConfig({ entities });
  const active = { filter_days: "0", compressor_rpm: "3600", extract_rpm: "1700" };
  setStates(active);
  for (const offline of [{ connected: false }, { connection: { connected: false } }]) {
    setStates(active, undefined, offline);
    assert.equal(card.receiver.textContent, "HA getrennt");
    assert.equal(card.receiver.disabled, true);
    assert.equal(card.diagram.dataset.fanStage, undefined);
    assert.equal(card.diagram.dataset.filterState, "neutral");
    assert.equal(card.compressor.dataset.state, "unknown");
    assert.equal(card.bypass.dataset.state, "unknown");
    assert.equal(value(card, "outside_temperature"), "–");
    assert.equal(card.motionStyles.extract_rpm.fan.getPropertyValue("--fan-period"), "");
    assert.equal(timers.size, 0);
  }
  advance(31000);
  setStates(active);
  assert.equal(card.receiver.textContent, "Daten veraltet");
  setStates({ ...active, last_update: new Date(initialTime + 31000).toISOString(),
    supply_rpm: "unavailable", outside_temperature: "0" });
  assert.equal(value(card, "outside_temperature"), "0 °C");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.deepEqual(pathStates(card, "extract"), ["running", "running"]);
  assert.equal(card.compressor.dataset.state, "running");
  assert.equal(card.diagram.dataset.filterState, "due");
  assert.equal(timers.size, 1);
});

test("cached state objects cannot restart airflow when the HA connection returns", () => {
  for (const disconnect of ["offline", "missing"]) {
    const { card, setStates } = harness();
    const registry = {
      [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
      [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
      [entities.filter_days]: registered(entities.filter_days, "filter_days"),
    };
    card.setConfig({});
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    const snapshot = card.ha;
    card.hass = disconnect === "offline" ? { ...snapshot, connected: false } : null;
    card.hass = { ...snapshot, states: { ...snapshot.states } };
    assert.equal(card.receiver.textContent, "Keine Daten");
    assert.equal(value(card, "outside_temperature"), "–");
    assert.equal(card.filterNotice.hidden, true);
    field(card, "outside_temperature").click();
    assert.equal(card.lastEvent, undefined);
    const id = entities.outside_temperature;
    card.hass = { ...snapshot, states: { ...snapshot.states, [id]: { ...snapshot.states[id] } } };
    assert.equal(value(card, "outside_temperature"), "-1,5 °C");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(card.filterNotice.hidden, true);
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(card.filterNotice.hidden, false);
  }
});

test("a detached card observes HA session boundaries without creating timers", () => {
  for (const disconnect of ["offline", "missing", "transport"]) {
    const { card, setStates, timers, advance } = harness();
    const registry = {
      [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
      [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
      [entities.filter_days]: registered(entities.filter_days, "filter_days"),
    };
    card.setConfig({});
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    const snapshot = card.ha;
    card.isConnected = false;
    card.disconnectedCallback();
    const offline = disconnect === "offline" ? { connected: false } : { connection: { connected: false } };
    card.hass = disconnect === "missing" ? null : { ...snapshot, ...offline };
    advance(3600000);
    card.hass = { ...snapshot, connected: true };
    assert.equal(timers.size, 0);
    card.isConnected = true;
    card.connectedCallback();
    assert.equal(card.receiver.textContent, "Keine Daten");
    assert.equal(value(card, "outside_temperature"), "–");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(card.filterNotice.hidden, true);
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(card.filterNotice.hidden, false);
  }
});

test("a fan previously registered to another installation needs its own new report", () => {
  const { card, setStates } = harness();
  const fan = entities.supply_rpm;
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [fan]: registered(fan, "fan_supply_rpm", "other"),
  };
  card.setConfig({ device_id: "central" });
  setStates({}, undefined, { entities: registry });
  card.hass = { ...card.ha, entities: { ...registry, [fan]: registered(fan, "fan_supply_rpm") } };
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  assert.equal(field(card, "supply_rpm").disabled, true);
  card.hass = { ...card.ha, states: { ...card.ha.states, [fan]: { ...card.ha.states[fan] } } };
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  field(card, "supply_rpm").click();
  assert.equal(card.lastEvent.detail.entityId, fan);
});

test("a reused entity ID cannot transfer an existing measurement to another device or role", () => {
  const { card, setStates } = harness();
  const id = entities.outside_temperature;
  const original = { [id]: registered(id, "temperature_fresh") };
  card.setConfig({});
  setStates({}, undefined, { entities: original });
  const snapshot = card.ha;
  for (const [device, role, key] of [
    ["other", "temperature_fresh", "outside_temperature"],
    ["central", "temperature_supply", "supply_temperature"],
  ]) {
    const registry = { [id]: registered(id, role, device) };
    card.hass = { ...snapshot, entities: registry };
    assert.equal(value(card, key), "–");
    assert.equal(field(card, key).disabled, true);
    setStates({}, undefined, { entities: registry });
    assert.equal(value(card, key), "-1,5 °C");
    card.hass = snapshot;
    assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  }
});

test("revoked and reassigned airflow sources require fresh individual reports, even with YAML overrides", () => {
  for (const explicit of [true, false]) {
    const { card, setStates } = harness();
    const filter = entities.filter_days;
    const registry = {
      [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
      [filter]: { ...registered(filter, "filter_days"), config_entry_id: "one" },
    };
    card.setConfig(explicit ? { entities: { filter_days: filter } } : {});
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    assert.equal(card.filterNotice.hidden, false);
    for (const patch of [{ config_entry_id: "two" }, { disabled_by: "user" }]) {
      const changed = { ...registry, [filter]: { ...registry[filter], ...patch } };
      card.hass = { ...card.ha, entities: changed };
      assert.equal(card.filterNotice.hidden, true);
      assert.equal(value(card, "outside_temperature"), "-1,5 °C");
      if (patch.disabled_by) {
        card.hass = { ...card.ha, entities: registry };
        assert.equal(card.filterNotice.hidden, true);
      }
      setStates({ filter_days: "0" }, undefined, { entities: registry });
      assert.equal(card.filterNotice.hidden, false);
    }
  }
});

test("P2 disabled without a state cannot resume a previous fan measurement", () => {
  for (const explicit of [true, false]) for (const absentFirst of [true, false]) {
    const { card, setStates } = harness();
    const fan = entities.supply_rpm;
    const registry = {
      [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
      [fan]: explicit ? registered(fan, "external", "other", "template") : registered(fan, "fan_supply_rpm"),
    };
    card.setConfig(explicit ? { entities: { supply_rpm: fan } } : {});
    setStates({}, undefined, { entities: registry });
    const ha = card.ha;
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    const states = { ...ha.states };
    delete states[fan];
    if (absentFirst) card.hass = { ...ha, states };
    card.hass = { ...ha, states, entities: { ...registry, [fan]: { ...registry[fan], disabled_by: "user" } } };
    card.hass = ha;
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(value(card, "outside_temperature"), "-1,5 °C");
    card.hass = { ...ha, states: { ...states, [fan]: { ...ha.states[fan] } } };
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
  }
});

test("an explicit external filter binding respects registry disablement", () => {
  const { card, setStates } = harness();
  const filter = entities.filter_days;
  const entry = registered(filter, "external", "other", "template");
  card.setConfig({ entities });
  setStates({ filter_days: "0" }, undefined, { entities: { [filter]: entry } });
  assert.equal(card.filterNotice.hidden, false);
  card.hass = { ...card.ha, entities: { [filter]: { ...entry, disabled_by: "user" } } };
  assert.equal(card.filterNotice.hidden, true);
  card.hass = { ...card.ha, entities: { [filter]: entry } };
  assert.equal(card.filterNotice.hidden, true);
  setStates({ filter_days: "0" }, undefined, { entities: { [filter]: entry } });
  assert.equal(card.filterNotice.hidden, false);
});

test("gateway reconnect and updated receipt cannot revive cached fan or filter states", () => {
  for (const timestamp of [true, false]) {
    const { card, setStates, advance } = harness();
    const registry = {
      [entities.connection]: registered(entities.connection, "connection"),
      [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
      [entities.filter_days]: registered(entities.filter_days, "filter_days"),
      [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    };
    if (timestamp) registry[entities.last_update] = registered(entities.last_update, "last_valid_received");
    card.setConfig({});
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    const cached = card.ha.states;
    assert.equal(card.filterNotice.hidden, false);
    card.hass = { ...card.ha, states: { ...cached, [entities.connection]: { state: "off" } } };
    advance(1000);
    card.hass = { ...card.ha, states: {
      ...cached, [entities.connection]: { state: "on" },
      [entities.last_update]: { state: new Date(initialTime+1000).toISOString() },
      [entities.outside_temperature]: { ...cached[entities.outside_temperature] },
    } };
    assert.equal(value(card, "outside_temperature"), "-1,5 °C");
    assert.equal(card.filterNotice.hidden, true);
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    card.hass = { ...card.ha, states: { ...card.ha.states, [entities.supply_rpm]: { ...cached[entities.supply_rpm] } } };
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(card.filterNotice.hidden, true);
  }
});

test("gateway loss retires even temporarily absent, replaced or ambiguous measurements", () => {
  const fan = entities.supply_rpm, filter = entities.filter_days;
  for (const gap of ["unavailable", "omitted", "duplicates", "unselected"]) {
    const { card, setStates, advance } = harness();
    const registry = {
      [entities.connection]: registered(entities.connection, "connection"),
      [entities.last_update]: registered(entities.last_update, "last_valid_received"),
      [fan]: registered(fan, "fan_supply_rpm"),
      [filter]: registered(filter, "filter_days"),
      "sensor.garage": registered("sensor.garage", "fan_supply_rpm", "garage"),
      "sensor.garage_air": registered("sensor.garage_air", "temperature_fresh", "garage"),
    };
    card.setConfig({ device_id: "central" });
    setStates({ filter_days: "0" }, undefined, { entities: registry });
    const cached = { ...card.ha.states, "sensor.garage": { state: "980" } };
    card.hass = { ...card.ha, states: cached };
    assert.equal(card.filterNotice.hidden, false);
    if (gap === "unselected") card.setConfig({ device_id: "garage" });
    const during = { ...registry };
    const states = { ...cached, [entities.connection]: { state: "off" } };
    for (const id of [fan, filter]) {
      if (gap === "unavailable") states[id] = { state: "unavailable" };
      if (gap === "omitted") delete states[id];
      if (gap === "duplicates") during[id + "_2"] = { ...registry[id], entity_id: id + "_2" };
    }
    card.hass = { ...card.ha, entities: during, states };
    advance(1000);
    card.hass = { ...card.ha, entities: registry, states: {
      ...cached, [entities.connection]: { state: "on" },
      [entities.last_update]: { state: new Date(initialTime+1000).toISOString() },
    } };
    card.setConfig({ device_id: "garage" });
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"], gap);
    card.setConfig({ device_id: "central" });
    assert.equal(card.receiver.textContent, "Empfang aktiv");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"], gap);
    assert.equal(card.filterNotice.hidden, true, gap);
    card.hass = { ...card.ha, states: { ...card.ha.states, [fan]: { ...cached[fan] } } };
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(card.filterNotice.hidden, true);
    card.hass = { ...card.ha, states: { ...card.ha.states, [filter]: { ...cached[filter] } } };
    assert.equal(card.filterNotice.hidden, false);
  }
});

test("a second installation cannot reset a configured gateway's measurement period", () => {
  const { card, setStates, advance } = harness();
  const fan = entities.supply_rpm, filter = entities.filter_days;
  const registry = {
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    [fan]: registered(fan, "fan_supply_rpm"),
    [filter]: registered(filter, "filter_days"),
  };
  card.setConfig({ entities });
  setStates({ filter_days: "0" }, undefined, { entities: registry });
  const cached = card.ha.states;
  card.hass = { ...card.ha, states: { [entities.connection]: { state: "off" } } };
  advance(1000);
  const states = {
    ...cached, [fan]: { state: "1200" }, [entities.connection]: { state: "on" },
    [entities.last_update]: { state: new Date(initialTime+1000).toISOString() },
  };
  const two = { ...registry, "sensor.other": registered("sensor.other", "temperature_fresh", "garage") };
  for (const entities of [registry, two, registry]) {
    card.hass = { ...card.ha, entities, states };
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(card.filterNotice.hidden, true);
  }
});

test("a previous third-party reading cannot animate a newly assigned P2 fan", () => {
  const { card, setStates } = harness();
  const fan = entities.supply_rpm;
  card.setConfig({});
  const registry = { [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh") };
  setStates({}, undefined, { entities: { ...registry, [fan]: registered(fan, "probe", "old", "mqtt") } });
  const cached = card.ha.states[fan];
  card.hass = { ...card.ha, entities: { ...registry, [fan]: registered(fan, "fan_supply_rpm") } };
  assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
  card.hass = { ...card.ha, states: { [fan]: { ...cached } } };
  assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
});

test("TCP reconnect alone cannot reuse a recent receipt from the preceding session", () => {
  for (const receipt of [new Date(initialTime).toISOString(), "unavailable"]) {
    const { card, setStates, timers, advance } = harness();
    card.setConfig({ entities });
    setStates();
    assert.equal(card.receiver.textContent, "Empfang aktiv");
    setStates({ connection: "off", last_update: receipt });
    advance(1000);
    setStates({ filter_days: "0", compressor_rpm: "2000" });
    assert.equal(card.receiver.textContent, "Daten veraltet");
    assert.equal(card.filterNotice.hidden, true);
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(timers.size, 0);
    setStates({ last_update: new Date(initialTime + 1000).toISOString() });
    assert.equal(card.receiver.textContent, "Empfang aktiv");
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(timers.size, 1);
  }
});

test("old receipts remain blocked across automatic diagnostic renames, duplicates and registry reloads", () => {
  const normal = {
    [entities.supply_rpm]: registered(entities.supply_rpm, "fan_supply_rpm"),
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
  };
  for (const change of ["gateway", "receipt", "duplicate", "absent", "offline"]) {
    const { card, setStates, timers, advance } = harness();
    card.setConfig({});
    setStates({}, undefined, { entities: normal });
    setStates({ connection: "off" }, undefined, { entities: normal });
    const registry = { ...normal };
    const states = structuredClone(card.ha.states);
    states[entities.connection].state = "on";
    let gateway = entities.connection;
    let receipt = entities.last_update;
    if (change === "gateway" || change === "receipt") {
      const old = change === "gateway" ? gateway : receipt;
      const id = old + "_renamed";
      registry[id] = { ...normal[old], entity_id: id };
      delete registry[old];
      states[id] = { ...states[old], entity_id: id };
      delete states[old];
      if (change === "gateway") gateway = id;
      else receipt = id;
    } else if (change === "duplicate") {
      const id = "sensor.another_receipt";
      setStates({}, undefined, { entities: { ...normal, [id]: registered(id, "last_valid_received") } });
      assert.equal(card.receiver.textContent, "Verbindung unbekannt");
    } else if (change === "absent") {
      setStates({}, undefined, { entities: {} });
      assert.equal(card.receiver.textContent, "Kein PROXON-Zentralgerät gefunden");
    } else {
      card.hass = null;
      assert.equal(card.receiver.textContent, "HA getrennt");
    }
    advance(1000);
    card.hass = { entities: registry, states, language: "de" };
    assert.equal(card.receiver.textContent, "Daten veraltet", change);
    assert.equal(value(card, "outside_temperature"), "–");
    assert.deepEqual(pathStates(card, "supply"), ["unknown", "unknown"]);
    assert.equal(timers.size, 0);
    card.receiver.click();
    assert.equal(card.lastEvent.detail.entityId, gateway);
    card.hass = { ...card.ha, states: {
      ...states, [receipt]: { state: new Date(initialTime + 1000).toISOString() },
    } };
    assert.equal(card.receiver.textContent, "Empfang aktiv");
    assert.deepEqual(pathStates(card, "supply"), ["running", "running"]);
    assert.equal(timers.size, 1);
  }
});

test("switching diagnostics or devices cannot clear another gateway's pending reconnect", () => {
  const { card, setStates, timers } = harness();
  const normal = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
    "sensor.other": registered("sensor.other", "temperature_supply", "other"),
  };
  card.setConfig({ device_id: "central" });
  setStates({ connection: "off" }, undefined, { entities: normal });
  setStates({}, undefined, { entities: normal });
  assert.equal(card.receiver.textContent, "Daten veraltet");
  card.setConfig({ device_id: "central", name: "Garage", entities: { last_update: entities.last_update } });
  assert.equal(card.receiver.textContent, "Daten veraltet");
  card.setConfig({ device_id: "other" });
  assert.equal(card.receiver.textContent, "Keine Daten");
  card.setConfig({ device_id: "central" });
  assert.equal(card.receiver.textContent, "Daten veraltet");
  const separate = "sensor.separate_time";
  card.hass = { ...card.ha, states: { ...card.ha.states, [separate]: { state: new Date(initialTime).toISOString() } } };
  card.setConfig({ device_id: "central", entities: { last_update: separate } });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  card.setConfig({ device_id: "central" });
  assert.equal(card.receiver.textContent, "Daten veraltet");
  assert.equal(timers.size, 0);
});

test("a delayed receipt cannot lower the threshold for a visible or hidden gateway disconnect", () => {
  for (const detached of [false, true]) {
    const { card, setStates, advance, timers } = harness();
    card.setConfig({ entities });
    setStates();
    const earlier = new Date(initialTime - 1000).toISOString();
    setStates({ last_update: earlier });
    if (detached) {
      card.isConnected = false;
      card.disconnectedCallback();
    }
    setStates({ connection: "off", last_update: earlier });
    setStates();
    assert.equal(timers.size, 0);
    if (detached) {
      card.isConnected = true;
      card.connectedCallback();
    }
    assert.equal(card.receiver.textContent, "Daten veraltet");
    advance(1000);
    setStates({ last_update: new Date(initialTime + 1000).toISOString() });
    assert.equal(card.receiver.textContent, "Empfang aktiv");
    assert.equal(timers.size, 1);
  }
});

test("temporarily hiding a connected card preserves a valid receipt and its deadline", () => {
  const { card, setStates, advance, timers } = harness();
  card.setConfig({ entities });
  setStates();
  card.isConnected = false;
  card.disconnectedCallback();
  advance(10000);
  card.hass = card.ha;
  assert.equal(timers.size, 0);
  card.isConnected = true;
  card.connectedCallback();
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  assert.equal(timers.size, 1);
  assert.equal([...timers.values()][0].delay, 20000);
});

test("an older timestamp during a disconnect cannot rewind the last good receipt", () => {
  const { card, setStates, advance } = harness();
  card.setConfig({ entities });
  setStates();
  setStates({ connection: "off", last_update: new Date(initialTime - 1000).toISOString() });
  setStates();
  assert.equal(card.receiver.textContent, "Daten veraltet");
  advance(1000);
  setStates({ last_update: new Date(initialTime + 1000).toISOString() });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
});

test("receipt gates stay on the observed gateway and release when diagnostics are disabled", () => {
  const { card, setStates } = harness();
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.connection]: registered(entities.connection, "connection"),
    [entities.last_update]: registered(entities.last_update, "last_valid_received"),
  };
  card.setConfig({});
  setStates({ connection: "off" }, undefined, { entities: registry });
  setStates({}, undefined, { entities: { ...registry } });
  assert.equal(card.receiver.textContent, "Daten veraltet");
  const other = Object.fromEntries(Object.entries(registry)
    .map(([id, entry]) => [id, { ...entry, device_id: "other" }]));
  setStates({}, undefined, { entities: other });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
  setStates({ connection: "off" }, undefined, { entities: other });
  setStates({}, undefined, { entities: {
    ...other, [entities.last_update]: { ...other[entities.last_update], disabled_by: "user" },
  } });
  assert.equal(card.receiver.textContent, "Messwerte verfügbar");
  assert.equal(value(card, "outside_temperature"), "-1,5 °C");
  setStates({}, undefined, { entities: other });
  assert.equal(card.receiver.textContent, "Empfang aktiv");
});

test("available independent alerts and switches survive missing temperatures without diagnostic time", () => {
  const { card } = harness();
  const led = "binary_sensor.led";
  const registry = {
    [entities.outside_temperature]: registered(entities.outside_temperature, "temperature_fresh"),
    [entities.filter_days]: registered(entities.filter_days, "filter_days"),
    [led]: registered(led, "bde_green_led"),
  };
  card.setConfig({ show_switch_states: true });
  card.hass = { language: "de", entities: registry };
  assert.equal(card.receiver.textContent, "Keine Daten");
  card.hass = { ...card.ha, states: { [led]: { state: "off" } } };
  assert.equal(value(card, "bde_green_led"), "Aus");
  assert.equal(value(card, "outside_temperature"), "–");
  card.hass = { ...card.ha, states: { [entities.filter_days]: {
    state: "0", attributes: { unit_of_measurement: "d" },
  } } };
  assert.equal(card.filterNotice.hidden, false);
  assert.equal(value(card, "bde_green_led"), "–");
  assert.equal(value(card, "outside_temperature"), "–");
  card.hass = { ...card.ha, states: null };
  assert.equal(card.receiver.textContent, "Keine Daten");
  assert.equal(card.filterNotice.hidden, true);
});
