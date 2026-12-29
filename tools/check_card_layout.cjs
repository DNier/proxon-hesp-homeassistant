#!/usr/bin/env node
// Run the shipped elements in an offline browser. No HA instance, config or URL.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium, webkit } = require("playwright");

const cards = ["proxon-airflow-card", "proxon-t300-card"];
const frontend = path.resolve(__dirname, "../custom_components/proxon_hesp/frontend");
const output = path.resolve(__dirname, "../output/playwright");
const captures = process.argv.includes("--screenshots");
const sizes = [
  // Viewport and space actually allocated to each card in a dashboard column.
  [320, 304], [390, 374], [430, 414], [768, 728], [1024, 800],
  [1440, 360], [1440, 490], [1440, 730], [1440, 766], [1440, 1000], [1440, 1200],
];

function mount(tags) {
  customElements.define("ha-card", class extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" }).innerHTML = "<style>:host {display:block;" +
        "background:var(--ha-card-background);border:1px solid var(--divider-color);" +
        "border-radius:12px;box-sizing:border-box}</style><slot></slot>";
    }
  });
  document.body.style.margin = "8px auto";
  window.cards = tags.map(tag => document.body.appendChild(document.createElement(tag)));
  window.details = [];
  document.addEventListener("hass-more-info", e => window.details.push(e.detail.entityId));
}

async function render({ width, dark, lang, phase }) {
  const [air, tank] = window.cards;
  const online = phase !== "disconnect";
  const active = ["active", "idle", "return"].includes(phase);
  const stopped = phase === "idle";
  const resync = phase === "resync";
  const reactivated = phase === "reactivated";
  const now = Date.now();
  const iso = offset => new Date(now + offset).toISOString();
  document.documentElement.lang = lang;
  document.body.style.width = width + "px";
  document.body.style.background = dark ? "#111" : "#fafafa";
  for (const [key, value] of Object.entries({
    "ha-card-background": dark ? "#1c1c1c" : "#fff",
    "primary-text-color": dark ? "#eee" : "#171717",
    "secondary-text-color": dark ? "#aaa" : "#505050",
    "divider-color": dark ? "#383838" : "#dfdfdf",
    "primary-color": "#03a9f4",
  })) document.body.style.setProperty("--" + key, value);

  const entities = {}, states = {};
  function add(device, values) {
    for (const [key, value] of Object.entries(values)) {
      const binary = ["on", "off"].includes(value);
      const role = device === "tank" ? "t300_" + key : key;
      const id = (binary ? "binary_sensor." : "sensor.") + "sample_" + role;
      const attributes = {};
      if (!binary && typeof value === "string") attributes.device_class = "timestamp";
      else if (!binary && key !== "controller_fan_level") {
        attributes.unit_of_measurement = key.endsWith("_rpm") ? "rpm" : key.endsWith("_percent") ? "%" :
          key === "filter_days" ? "d" : "°C";
      }
      if (key === "heating_end_estimate") attributes.valid_until = iso(phase === "expired" ? -1000 : 90000);
      entities[id] = { entity_id: id, device_id: device, translation_key: role, platform: "proxon_hesp" };
      // Stable HA values can be old, even though the poll was successful.
      states[id] = { entity_id: id, state: String(value), attributes, last_updated: iso(-3600000) };
      if (phase === "partial" && ["temperature_fresh", "tank_bottom"].includes(key)) delete states[id];
      if (phase === "expired" && key === "tank_middle") states[id].state = "unavailable";
      if (phase === "restore") attributes.restored = true;
    }
  }
  add("air", {
    connection: "on", last_valid_received: iso(phase === "expired" ? -31000 : -500),
    temperature_fresh: -1.5, temperature_extract: 21.4, temperature_supply: 32.6, temperature_exhaust: 5.7,
    temperature_after_preheater: 1.6, temperature_evaporator: -0.8, temperature_condenser: 36.4,
    temperature_compressor: 67.4, temperature_before_evaporator: 7.4, temperature_before_condenser: 24.6,
    fan_supply_rpm: stopped ? 0 : 1713, fan_extract_rpm: stopped ? 0 : 1764, controller_fan_level: 3,
    fan_supply_control_percent: stopped ? 0 : 52, fan_extract_control_percent: stopped ? 0 : 52,
    compressor_rpm: stopped ? 0 : 2314, compressor_command_percent: stopped ? 0 : 41,
    filter_days: phase === "partial" || resync ? 0 : 34,
    bypass_status: "off", bde_green_led: "on", compressor_running: stopped ? "off" : "on",
    defrost_valve: "off", heat_cool_valve: "off",
  });
  add("tank", {
    fan_relay: stopped ? "off" : "on", compressor_relay: stopped ? "off" : "on",
    defrost_relay: "off", heat_rod_relay: "off",
    boost_configured: "off", legionella_configured: "on", operation_enabled: "on",
    fan_percent: stopped ? 0 : 54, temp_evaporator: 3.3, temp_before_evaporator: 14.6, heat_rod_target: 44,
    temp_compressor: 55, tank_middle: 46.8, tank_bottom: 45.7, target_temperature: 49.5,
    heating_end_estimate: iso(1800000),
  });
  if (phase === "active") {
    air.setConfig({ device_id: "air", show_switch_states: true });
    tank.setConfig({ device_id: "tank" });
  }
  const snapshot = {
    entities, states, connected: online, connection: { connected: online },
    language: lang, themes: { darkMode: dark }, config: { time_zone: "Europe/Berlin" },
    callService() { throw Error("A read-only card attempted a service call"); },
  };
  for (const card of window.cards) {
    card.hass = snapshot;
    if (reactivated) {
      // HA can remove a state before disabling its registry entry, then
      // re-attach the very same object before the integration reports.
      const id = card === air ? "sensor.sample_temperature_fresh" : "binary_sensor.sample_t300_compressor_relay";
      const remaining = { ...states };
      delete remaining[id];
      card.hass = { ...snapshot, states: remaining };
      card.hass = { ...snapshot, states: remaining, entities: {
        ...entities, [id]: { ...entities[id], disabled_by: "user" },
      } };
      card.hass = snapshot;
    }
    if (resync) {
      // Only the transport and one probe have returned. HA may still hold
      // pre-disconnect objects, and a tank target can precede its forecast.
      if (card === air) {
        if (air.shadowRoot.querySelector(".filter-notice").hidden) throw Error("missing initial alert");
        air.hass = { ...snapshot, states: { "binary_sensor.sample_connection": { state: "off" } } };
        air.hass = { ...snapshot, states: { ...states,
          "sensor.sample_last_valid_received": { state: iso(0) },
          "sensor.sample_temperature_supply": { ...states["sensor.sample_temperature_supply"] },
        } };
      } else {
        if (tank.shadowRoot.querySelector(".forecast").hidden) throw Error("missing initial estimate");
        const target = "sensor.sample_t300_target_temperature";
        tank.hass = { ...snapshot, states: { ...states, [target]: { ...states[target], state: "50" } } };
      }
    }
    if (phase === "detached") {
      // Reopening a dashboard may reuse the same elements and HA state objects.
      card.remove();
      card.hass = { ...snapshot, connected: false };
      card.hass = { ...snapshot, states: { ...states } };
      document.body.appendChild(card);
    }
  }
  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  await frame();
  await frame();
  const x = air.shadowRoot, y = tank.shadowRoot;
  const details = x.querySelector("details");
  if (details && !details.open) details.open = true;
  await frame();

  const errors = [];
  const check = (condition, name) => { if (!condition) errors.push(name); };
  const known = active || phase === "partial" || reactivated;
  check((x.querySelector(".diagram").dataset.receipt === "fresh") === (known || resync), "P2 receipt");
  check(x.querySelector(".filter-notice").hidden === (phase !== "partial"), "P2 filter warning");
  const freshAir = x.querySelector('[data-entity="outside_temperature"] .metric-value');
  check(freshAir.textContent.includes("°C") === active, "P2 T3");
  check(x.querySelector('[data-entity="supply_temperature"] .metric-value').textContent.includes("°C") === (known || resync), "P2 T1");
  check(y.querySelector(".forecast").hidden === (!active || stopped), "T300 forecast");
  check(y.querySelector(".status").dataset.ready === String(active || resync || reactivated), "T300 ready");
  if (reactivated) {
    check(y.querySelector(".plot").dataset.compressor === "unknown", "cached T300 compressor");
    check(y.querySelector('[data-key="compressor_relay"]').disabled, "old compressor details");
  }
  check(y.querySelector('[data-key="tank_middle"] strong').textContent.includes("°C") === (known || resync), "T300 tank");
  for (const [root, expected] of [[x, known], [y, known || resync || phase === "expired"]]) {
    const motion = !matchMedia("(prefers-reduced-motion: reduce)").matches && expected && !stopped;
    const animations = root.querySelectorAll(".fan-blades, .duct-flow");
    check(animations.length === (root === x ? 4 : 1), "animation elements missing");
    for (const el of animations) {
      check((getComputedStyle(el).animationName !== "none") === motion, root.host.localName + " motion");
    }
    const box = root.querySelector("ha-card").getBoundingClientRect();
    const seen = [];
    for (const el of root.querySelectorAll("button, summary, h2")) {
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height) continue;
      const name = el.dataset.key || el.dataset.entity || el.className || el.localName;
      check(rect.left >= box.left - 1 && rect.right <= box.right + 1 &&
        rect.top >= box.top - 1 && rect.bottom <= box.bottom + 1, name + " outside card");
      for (const [other, prev] of seen) {
        const overlap = Math.min(rect.right, prev.right) - Math.max(rect.left, prev.left) > 1 &&
          Math.min(rect.bottom, prev.bottom) - Math.max(rect.top, prev.top) > 1;
        check(!overlap, name + " overlaps " + other);
      }
      seen.push([name, rect]);
      for (const item of [el, ...el.querySelectorAll("strong, span")]) {
        // The two inline probes expose status to screen readers in a
        // clipped 1px box. The same text is visible and measured on mobile.
        if (item.classList.contains("metric-status") && item.clientWidth === 1 &&
            getComputedStyle(item).clipPath === "inset(50%)") {
          check(!item.closest('[aria-hidden="true"]') && !item.hidden, name + " hidden status");
          continue;
        }
        if (item.clientWidth) check(item.scrollWidth <= item.clientWidth + 1, name + " text overflow");
      }
    }
  }
  check(x.querySelector(".diagram").dataset.theme === (dark ? "dark" : "light"), "P2 theme");
  check(y.querySelector(".plot").dataset.theme === (dark ? "dark" : "light"), "T300 theme");
  check(document.documentElement.scrollWidth <= innerWidth, "horizontal scroll");
  return [...new Set(errors)];
}

async function run(engine) {
  const name = engine.name();
  const executablePath = process.env[name.toUpperCase() + "_PATH"];
  const browser = await engine.launch({ executablePath });
  const errors = [];
  let count = 0;
  try {
    const page = await browser.newPage({ offline: true, serviceWorkers: "block" });
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => errors.push("Unexpected request to " + request.url()));
    await page.setContent("<!DOCTYPE html><html><body></body></html>");
    for (const tag of cards) await page.addScriptTag({ path: path.join(frontend, tag + ".js") });
    await page.evaluate(mount, cards);
    for (const [viewport, width] of sizes) {
      await page.setViewportSize({ width: viewport, height: 1900 });
      for (const theme of ["light", "dark"]) {
        for (const lang of ["de", "en"]) {
          await page.emulateMedia({ colorScheme: theme, reducedMotion: lang === "en" ? "reduce" : "no-preference" });
          for (const phase of ["active", "reactivated", "idle", "partial", "expired", "restore", "disconnect", "detached", "resync", "return"]) {
            const id = [name, viewport, width, theme, lang, phase].join("-");
            const issues = await page.evaluate(render, { width, dark: theme === "dark", lang, phase });
            if (phase === "resync" && lang === "de") {
              const probes = page.getByRole("button", { name: /Vor (Verdampfer|Verflüssiger).*Keine Daten/ });
              if (await probes.count() !== 2) issues.push("missing accessible probe status");
            }
            count++;
            if (issues.length) errors.push(id + ": " + issues.join(", "));
            if (captures && [304, 374, 490, 766, 1000].includes(width) && lang === "de" &&
                ["active", "partial", "disconnect", "resync"].includes(phase)) {
              await page.locator("body").screenshot({ path: path.join(output, id + ".png") });
            }
          }
        }
      }
    }
    await page.locator('[data-entity="outside_temperature"]').click({ timeout: 3000 });
    await page.locator('[data-key="tank_middle"]').click({ timeout: 3000 });
    assert.deepEqual(await page.evaluate(() => window.details),
      ["sensor.sample_temperature_fresh", "sensor.sample_t300_tank_middle"]);
    // No HA update between fresh render and expiration. Run actual component timers.
    await page.clock.install();
    const settings = { width: 374, dark: true, lang: "de", phase: "active" };
    errors.push(...await page.evaluate(render, settings));
    await page.clock.fastForward(31000);
    assert.equal(await page.locator(".diagram[data-receipt]").getAttribute("data-receipt"), "unavailable");
    assert.equal(await page.locator(".forecast").isVisible(), true);
    await page.clock.fastForward(60000);
    assert.equal(await page.locator(".forecast").isVisible(), false);
    assert.match(await page.locator('[data-key="tank_middle"] strong').innerText(), /46,8/);
    errors.push(...await page.evaluate(render, { ...settings, phase: "return" }));
    console.log(name, browser.version(), count, "states plus timers and dialogs,", errors.length, "failures");
    for (const msg of errors) console.error(msg);
    if (errors.length) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

(async () => {
  await run(chromium);
  if (process.argv.includes("--webkit")) await run(webkit);
})().catch(error => { console.error(error); process.exitCode = 1; });
