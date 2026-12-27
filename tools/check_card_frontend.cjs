// Called only by check_card_frontend.py with a fresh HA instance.
"use strict";
const assert = require("node:assert/strict");
const readline = require("node:readline");
const { chromium } = require("playwright");

async function run(input) {
  const { url, access, ids } = JSON.parse((await input.next()).value);
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ serviceWorkers: "block", locale: "de-DE" });
    page.setDefaultTimeout(10000);
    const faults = [];
    await page.route("**/*", route => new URL(route.request().url()).origin === url
      ? route.continue() : route.abort());
    await page.routeWebSocket("**/*", socket => {
      if (new URL(socket.url()).origin !== url.replace("http:", "ws:")) return socket.close();
      const server = socket.connectToServer();
      socket.onMessage(raw => {
        const msg = JSON.parse(raw);
        if (msg.type === "call_service") {
          faults.push("unexpected service " + msg.domain + "." + msg.service);
          return;
        }
        server.send(raw);
      });
    });
    page.on("pageerror", e => faults.push(e.name));
    await page.addInitScript(({ url, access }) => {
      if (location.origin !== url) return;
      window.openedEntities = [];
      window.addEventListener("hass-more-info", e => window.openedEntities.push(e.detail.entityId));
      localStorage.setItem("hassTokens", JSON.stringify({
        hassUrl: url, clientId: url + "/", access_token: access,
        expires: Date.now() + 300000, expires_in: 300, token_type: "Bearer",
      }));
    }, {url, access});
    await page.goto(url + "/test-cards/test");
    const fresh = page.locator('proxon-airflow-card [data-entity="outside_temperature"] .metric-value');
    const middle = page.locator('proxon-t300-card [data-key="tank_middle"] strong');
    const dialog = page.locator("ha-more-info-dialog ha-dialog[open] ha-dialog-header");
    const expected = [];
    async function check(values) {
      for (const [sensor, label, id] of [[fresh, /^4,2\s*°C$/, values[0]], [middle, /^46,0\s*°C$/, values[1]]]) {
        await sensor.filter({hasText: label}).click();
        await dialog.waitFor({state: "visible"});
        expected.push(id);
        assert.deepEqual(await page.evaluate(() => window.openedEntities), expected);
        await page.keyboard.press("Escape");
        await dialog.waitFor({state: "hidden"});
      }
    }
    await check(ids);
    console.log("rename");
    const renamed = JSON.parse((await input.next()).value);
    await page.waitForFunction(keys => {
      const hass = document.querySelector("home-assistant").hass;
      return keys.every(key => hass.states[key] && hass.entities[key]);
    }, renamed);
    await check(renamed);
    assert.deepEqual(faults, []);
  } finally {
    await browser.close();
  }
}

const lines = readline.createInterface({input: process.stdin});
run(lines[Symbol.asyncIterator]())
  .catch(e => { console.error(e); process.exitCode = 1; })
  .finally(() => { lines.close(); process.stdin.unref(); });
