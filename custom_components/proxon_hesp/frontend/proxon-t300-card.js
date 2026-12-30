(() => {
  "use strict";
  const tag = "proxon-t300-card";
  if (customElements.get(tag)) return;
  const labels = {
    fan_relay: ["Lüfter", "Fan"],
    fan_percent: ["Ansteuerung", "Command"],
    defrost_relay: ["Abtaurelais", "Defrost relay"],
    temp_evaporator: ["Verdampfer", "Evaporator"],
    temp_before_evaporator: ["Davor", "Inlet"],
    heat_rod_relay: ["Heizstab", "Immersion heater"],
    heat_rod_target: ["Soll D01", "D01 target"],
    compressor_relay: ["Verdichter", "Compressor"],
    temp_compressor: ["Temperatur", "Temperature"],
    tank_middle: ["Tank Mitte", "Middle"],
    tank_bottom: ["Tank unten", "Bottom"],
    target_temperature: ["Sollwert", "Target"],
    heating_end_estimate: ["Heizende", "Heating ends"],
    legionella_configured: ["Legionellenschutz", "Legionella protection"],
    boost_configured: ["Boost", "Boost"],
  };
  const roles = new Map(Object.keys(labels).map(k => ["t300_" + k, k]));
  // Cross-check the forecast during staggered HA updates, without adding a control.
  roles.set("t300_operation_enabled", "operation_enabled");
  const groups = [
    ["target_temperature"], ["tank_middle"], ["tank_bottom"],
    ["fan_relay", "fan_percent"], ["compressor_relay", "temp_compressor"],
    ["temp_evaporator", "temp_before_evaporator", "defrost_relay"], ["heat_rod_relay", "heat_rod_target"]
  ];
  // Keep the reported settings separate from their writable counterparts.
  const settings = {
    legionella_configured: ["Gespeicherte Einstellung D04", "Saved D04 setting"],
    boost_configured: ["Gespeicherte Einstellung in Menü C", "Saved setting in menu C"],
  };
  const controls = [
    ["target_temperature", "number", "thermostat", "Warmwasser-Soll", "Water setpoint"],
    ["operation_enabled", "switch", "power", "Betrieb", "Operation"],
    ["boost_configured", "switch", "rocket-launch-outline", "Boost", "Boost"],
    ["heat_rod_target", "number", "radiator", "Heizstab-Soll", "Heater setpoint"],
    ["pv_priority_configured", "switch", "solar-power", "PV-Vorrang", "PV priority"],
    ["legionella_config", "switch", "bacteria-outline", "Legionellenschutz", "Legionella protection"],
    ["display_standby", "number", "monitor-off", "Display-Standby", "Display standby"],
  ];
  const controlRoles = new Map(controls.map(([key, domain]) => [domain + ".t300_" + key, "edit_" + key]));
  const domain = k => k.endsWith("_relay") || k in settings || k === "operation_enabled" ? "binary_sensor" : "sensor";

  // Registry keys survive both a translation change and renamed entity IDs.
  // Never pick a first match from a different tank when a sensor is absent.
  function resolve(registry, device) {
    const devices = new Map();
    const sources = [];
    for (const entity of Object.values(registry || {})) {
      if (entity.platform !== "proxon_hesp" || !entity.device_id || !entity.entity_id) continue;
      // Sensors and numbers share translation keys, as do several switches
      // and binary sensors. A read-only profile must never produce an editor.
      const kind = entity.entity_id.split(".")[0];
      const edit = controlRoles.get(kind + "." + entity.translation_key);
      const key = edit ?? roles.get(entity.translation_key);
      if (!key || (!edit && kind !== domain(key))) continue;
      // Remember the source even for unselected tanks. HA can reassign an ID
      // before replacing the state object that belonged to the previous tank.
      sources.push([entity.device_id, key, entity.entity_id, entity.config_entry_id, entity.disabled_by]);
      if (entity.disabled_by || (device && device !== entity.device_id)) continue;
      if (!devices.has(entity.device_id)) devices.set(entity.device_id, new Map());
      const fields = devices.get(entity.device_id);
      fields.set(key, fields.has(key) ? null : entity.entity_id);
    }
    for (const [id, fields] of devices) {
      if (![...fields.keys()].some(k => !k.startsWith("edit_"))) devices.delete(id);
    }
    return { selected: devices.size === 1 ? devices.keys().next().value : undefined,
             fields: devices.size === 1 ? devices.values().next().value : new Map(),
             ambiguous: devices.size > 1, sources };
  }

  const formats = ["de", "en"].map(locale => [0, 1].map(precision =>
    new Intl.NumberFormat(locale, { maximumFractionDigits: precision, minimumFractionDigits: precision })
  ));

  // The prediction and its freshness limit are absolute instants from HA.
  // A local time without an offset could be hours off on a travelling phone.
  function instant(value) {
    if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return NaN;
    // Date.parse silently rolls e.g. February 30 into March.
    const time = Date.parse(value);
    const day = value.slice(0, 10);
    return Number.isFinite(time) && new Date(day).toISOString().startsWith(day) ? time : NaN;
  }

  function reported(states, id) {
    // Only the forecast has a poll deadline. Stable temperatures and relay
    // states can keep the same HA last_changed/last_updated across many polls.
    const obj = id && states?.[id];
    return obj?.attributes?.restored ? undefined : obj;
  }

  function nativeValue(key, obj) {
    const value = obj?.state;
    const percent = key === "fan_percent";
    const unit = obj?.attributes?.unit_of_measurement;
    if (percent ? unit !== "%" : !["°C","°F"].includes(unit)) return null;
    if (typeof value !== "string" || !/^-?\d+(?:\.\d+)?$/.test(value)) return null;
    const n = Number(value);
    // Match the T300 decoder's read ranges, including HA's unit conversion.
    const target = key === "target_temperature" || key === "heat_rod_target";
    const [min, max] = percent ? [0, 100] : target ? [5, 80] : [-50, 160];
    const native = unit === "°F" ? (n - 32) / 1.8 : n;
    return Number.isFinite(native) && native >= min && native <= max ? native : null;
  }

  function reading(key, obj, lang) {
    const value = obj?.state;
    if (domain(key) === "binary_sensor") {
      if (value === "on") return lang ? "On" : "Ein";
      if (value === "off") return lang ? "Off" : "Aus";
      return null;
    }
    if (nativeValue(key, obj) === null) return null;
    return formats[lang][key === "fan_percent" ? 0 : 1].format(Number(value)) + "\u00a0" + obj.attributes.unit_of_measurement;
  }

  // HA can publish the inputs before replacing the estimate. A confirmed
  // reset of the model invalidates that estimate even if the inputs revert.
  function supportsForecast(get, sensor, observations) {
    const bottom = nativeValue("tank_bottom", get("tank_bottom"));
    const middle = nativeValue("tank_middle", get("tank_middle"));
    const target = nativeValue("target_temperature", get("target_temperature"));
    const epsilon = 1e-6; // HA may convert Celsius to Fahrenheit before display.
    const previous = observations.get(sensor);
    if (previous === null) return false;
    // A conflicting relay may still be from the previous poll. Wait for
    // confirmation in that case, without discarding a newer prediction.
    const stopped = ["compressor_relay", "operation_enabled"].map(get).filter(obj => obj?.state === "off");
    const active = ["heat_rod_relay", "boost_configured", "defrost_relay"].map(get).filter(obj => obj?.state === "on");
    const conflicts = [...stopped, ...active];
    if (conflicts.length) {
      if (previous || !conflicts.every(obj => instant(obj.last_updated) < instant(sensor.last_updated))) {
        observations.set(sensor, null);
      }
      return false;
    }
    const changed = (a, b, limit) => a != null && b != null && Math.abs(a - b) > limit + epsilon;
    if (changed(target, previous?.target, 0) || changed(bottom, previous?.bottom, 0.5) ||
        changed(middle, previous?.middle, 0.5)) {
      observations.set(sensor, null);
      return false;
    }
    observations.set(sensor, { target: target ?? previous?.target,
      bottom: bottom ?? previous?.bottom, middle: middle ?? previous?.middle });
    return target !== null && target >= 48 - epsilon && target <= 50 + epsilon &&
      bottom !== null && bottom >= 0 && bottom < target - epsilon &&
      middle !== null && middle >= 0 && middle <= target + 1 + epsilon &&
      Math.abs(middle - bottom) <= 2 + epsilon;
  }

  // HA also sends updates for unrelated devices. Keep the existing text nodes
  // and accessibility labels intact when the displayed values have not changed.
  function setIfChanged(target, key, value) {
    if (target[key] !== value) target[key] = value;
  }

  function setAttributeIfChanged(element, name, value) {
    if (element.getAttribute(name) !== value) element.setAttribute(name, value);
  }

  const section = (key, kind = "reading") => '<button type="button" disabled data-key="' + key +
    '" class="' + kind + '"><span></span><strong>–</strong></button>';
  const panelButtons = rows => rows.map(([key, , icon]) => `
    <button type="button" data-panel="${key}" hidden disabled>
      <ha-icon icon="mdi:${icon}" aria-hidden="true"></ha-icon>
      <div><small></small><b></b></div>
    </button>`).join("");
  const callouts = groups.map(([key, ...details]) => '<div class="tile ' + key + '">' +
    section(key) + details.map(detail => section(detail, "detail")).join("") + '</div>').join("");
  const footer = Object.keys(settings).map(key => section(key, "setting")).join("");
  const forecast = `<button type="button" class="tile forecast" data-key="heating_end_estimate" disabled hidden>
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>
    </svg><span></span><strong></strong>
  </button>`;
  // Same fan and compressor symbols as the airflow card. Each module loads independently.
  const schematic = `<svg class="machine" viewBox="0 0 220 408" aria-hidden="true">
    <defs>
      <linearGradient id="water" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="var(--red)" stop-opacity=".42"/>
        <stop offset=".48" stop-color="var(--machine-detail, #a4b8c2)" stop-opacity=".12"/>
        <stop offset="1" stop-color="var(--blue)" stop-opacity=".42"/>
      </linearGradient>
      <pattern id="fins" width="5" height="14" patternUnits="userSpaceOnUse">
        <path class="coil-fins" d="M1 0V14"/>
      </pattern>
    </defs>
    <path class="case-wall" d="M32 22h122q34 0 34 36v324q0 11-11 11H43q-11 0-11-11Z"/>
    <path class="case-interior" d="M39 29h110q31 0 31 30v46H39Z"/>
    <path class="rail" d="M41 110H179M41 386H179"/>
    <path class="refrigerant-line" d="M128 50V37H99V47M157 61h9v29M119 67h-13v23"/>
    <g class="machine-fan" transform="translate(76 58) scale(.72)">
      <rect class="fan-mount" x="-39" y="-39" width="78" height="78" rx="12"/>
      <circle class="fan-ring" r="32"/>
      <circle class="fan-groove" r="28"/>
      <g class="fan-blades">${[0, 60, 120, 180, 240, 300].map((angle) =>
        `<path class="fan-blade" d="M1-7C-11-3-22-13-16-21C-11-28 3-27 11-21C2-19-2-14 1-7Z" transform="rotate(${angle})"/>`
      ).join("")}</g>
      <circle class="fan-hub" r="7"/>
      <circle class="fastener" r="2"/>
    </g>
    <g class="compressor-mark" transform="translate(137 63) scale(1.25)">
      <path class="pump-mount" d="M-12 11V16M12 11V16M-16 16H16"/>
      <path class="pump-case" d="M-17-6H17V7C17 11 9 14 0 14S-17 11-17 7Z"/>
      <ellipse class="pump-head" cy="-6" rx="17" ry="6"/>
    </g>
    <g class="coil">
      <rect class="coil-frame" x="46" y="89" width="126" height="13" rx="3"/>
      <rect x="48" y="90" width="122" height="11" fill="url(#fins)"/>
      <path class="coil-tube" d="M46 93H166V98H52V102"/>
    </g>
    <rect class="display" x="178" y="63" width="13" height="29" rx="3"/>
    <path d="M185 69v14" stroke="var(--blue)" stroke-width="3"/>
    <g class="vessel">
      <path class="case-interior" d="M42 146Q42 117 110 117T178 146V355Q178 382 110 382T42 355Z"/>
      <path class="wash" d="M46 147Q46 121 110 121T174 147V354Q174 378 110 378T46 354Z" fill="url(#water)"/>
      <path class="rail" d="M43 146h133M43 355h133"/>
      <!-- Fixed port directions. No sensor reports water flow. -->
      <g class="pipes">
        <path d="M32 135h10l14 11M32 368h10l14-13"/>
        <path d="M32 135h10l14 11" stroke="var(--red)" stroke-width="10"/>
        <path d="M32 368h10l14-13" stroke="var(--blue)" stroke-width="10"/>
      </g>
      <path class="water-arrow" fill="var(--red)" d="M2 135l15-12v7h15v10H17v7Z"/>
      <path class="water-arrow" fill="var(--blue)" d="M29 368l-15-12v7H2v10h12v7Z"/>
      <rect class="port-collar" x="29" y="126" width="6" height="18" rx="1"/>
      <rect class="port-collar" x="29" y="359" width="6" height="18" rx="1"/>
      <path class="tube" d="M16 236h26" stroke-width="7"/>
      <path class="tube" d="M17 289h25q42 0 87 12M18 342h25q47 0 93 13" stroke-width="4"/>
      <g class="tube" opacity=".83" stroke-width="2.6">
        ${Array.from({length:7},(_,i) => `<rect x="49" y="${299+i*7}" width="120" height="6" rx="3"/>`).join("")}
      </g>
      <path class="tube element" d="M179 261H89q-10 0-10 5t10 5H179" stroke-width="3.5"/>
      <rect class="port-collar" x="177" y="251" width="17" height="30" rx="4"/>
      <path class="tube" d="M172 238h24M172 339h24" stroke-width="3"/>
      <circle class="middle" cx="173" cy="238" r="5"/>
      <circle class="bottom" cx="173" cy="339" r="5"/>
    </g>
  </svg>`;

  const compactLayout = `
  .diagram{min-height:0;padding:10px}
  .plot{display:grid;position:relative;grid-template-columns:repeat(2,minmax(0,1fr));
    grid-template-areas:"tank mid" "tank bottom" "fan comp" "evap rod";gap:7px}
  .machine{grid-area:tank;position:static;width:auto;height:min(255px,80cqw);translate:none;justify-self:center}
  .tile{position:static;translate:none}
  .tile:not(.target_temperature){width:auto}
  .target_temperature{grid-area:tank;align-self:center;justify-self:center;translate:0 -10px}
  .tank_middle{grid-area:mid;align-self:end;margin-bottom:3px}.tank_bottom{grid-area:bottom;align-self:start;margin-top:3px}
  .fan_relay{grid-area:fan}.compressor_relay{grid-area:comp}
  .temp_evaporator{grid-area:evap}.heat_rod_relay{grid-area:rod}
  .target_temperature span{font-size:clamp(.53rem,3cqw,.66rem)}
  .target_temperature strong{font-size:clamp(.68rem,3.8cqw,.85rem)}
  `;
  const template = document.createElement("template");
  template.innerHTML = `<style>
:host {
  display:block; min-width:0; height:100%; container-type:inline-size;
  font-family: var(--paper-font-body1_-_font-family,system-ui,sans-serif);
  --surface:var(--ha-card-background,var(--card-background-color,#fff));
  --ink:var(--primary-text-color,#16242d);
  --muted:var(--secondary-text-color,#4d5e6c);
  --line:color-mix(in srgb,var(--ink) 16%,var(--surface));
  --primary:var(--primary-color,#4684b3);
  --tint:color-mix(in srgb,var(--primary) 9%,var(--surface));
  --well:color-mix(in srgb,var(--surface) 96%,var(--ink));
  --pad:clamp(12px,2.1cqw,22px);
}
[hidden]{display:none!important}
ha-card{display:flex;flex-direction:column;box-sizing:border-box;height:100%;padding:var(--pad);color:var(--ink)}
header{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.icon{display:grid;place-items:center;flex:none;width:38px;height:38px;border-radius:11px;color:var(--primary);background:var(--tint)}
.icon svg{width:24px;height:24px}
h2{font-size:clamp(1.05rem,2.1cqw,1.5rem);font-weight:680;line-height:1.2;overflow-wrap:anywhere;margin:0}
.status {display:flex;align-items:center;flex:none;gap:6px;color:var(--muted);font-size:.75rem;line-height:1.2;
  margin-left:auto;border:1px solid var(--line);border-radius:999px;padding:6px 9px}
.status:before,.reading span:before{content:"";flex:none;width:6px;height:6px;border-radius:50%;background:var(--muted)}
.status[data-ready="true"]:before{background:#46e1a0}
.schematic{container:schematic / inline-size;min-width:0;display:grid;flex:1}
.diagram{position:relative;box-sizing:content-box;padding-block:12px 14px;aspect-ratio:1080/416;
  border:1px solid var(--line);border-radius:var(--ha-card-border-radius,12px);background:var(--well)}
.plot{position:absolute;inset:10px 0;--blue:#68bfff;--red:#ff8587;--mint:#46e1a0;--gold:#ffcc56}
.plot[data-theme="light"]{
  --blue:#146ba5;--red:#be393e;--mint:#20b47a;--gold:#e8aa2a;
  --machine-wall:#d7e5ed;--machine-interior:#f5f9fb;--machine-metal:#d0e0e9;
  --machine-inset:#c3d6e1;--machine-edge:#99afbd;--machine-line:#b7cbd6;--machine-detail:#688595;
  --duct-edge-color:#9eb4bf;
}
.machine{position:absolute;left:50%;translate:-50% 0;height:100%;width:auto;overflow:visible}
.leads{position:absolute;inset:0;width:100%;height:100%;fill:none;stroke:var(--machine-detail,#adbecf);opacity:.6}
.leads path{stroke-width:1;vector-effect:non-scaling-stroke}
.case-wall { fill: var(--machine-wall, #354653); stroke: var(--machine-edge, #738592); stroke-width: 1.5; }
.case-interior { fill: var(--machine-interior, #27343e); stroke: var(--machine-line, #1e2b34); stroke-width: 1.5; }
.rail { fill: none; stroke: var(--machine-detail, #778a98); stroke-width: 1; opacity: .46; }
.port-collar { fill: var(--machine-inset, #586d79); stroke: var(--machine-detail, #879ca8); stroke-width: 1; }
.fan-mount { fill: var(--machine-metal, #405560); stroke: var(--machine-edge, #81939d); stroke-width: 1.2; }
.fan-ring { fill: var(--machine-interior, #263640); stroke: var(--machine-edge, #718591); stroke-width: 1.6; }
.fan-groove { fill: none; stroke: var(--machine-line, #4e6571); stroke-width: .8; }
.fan-blades { transform-box: fill-box; transform-origin: center; }
.fan-blade { fill: var(--machine-detail, #a4b8c2); }
.fan-hub { fill: var(--machine-metal, #506673); stroke: var(--machine-detail, #98adb8); stroke-width: 1; }
.fastener { fill: var(--machine-detail, #9babb7); }
.refrigerant-line { fill: none; stroke: var(--machine-detail, #91a7b3); stroke-width: 2.1; opacity: .68; }
.pump-case { fill: var(--machine-metal, #374c58); stroke: var(--machine-edge, #91a7b4); stroke-width: 1.4; }
.pump-head { fill: var(--machine-inset, #263846); stroke: var(--machine-detail, #8dabc0); stroke-width: 1.15; }
.pump-mount { fill: none; stroke: var(--machine-detail, #8dabc0); stroke-width: 1.25; stroke-linecap: round; }
.coil-fins { stroke: var(--machine-detail, #90a5b1); stroke-width: 1.35; }
.display{fill:var(--machine-inset,#172a39);stroke:var(--machine-detail,#7c93aa);stroke-width:1.2}
.coil-frame{fill:var(--machine-metal,#364852);stroke:var(--blue);stroke-width:1.15}
.coil-tube{fill:none;stroke:var(--blue);stroke-width:2}
.pipes,.water-arrow{stroke:var(--duct-edge-color,#22303a);stroke-linejoin:round}
.pipes{stroke-width:13;fill:none;stroke-linecap:round}
.water-arrow{stroke-width:1.6}
.tube{fill:none;stroke:var(--machine-detail,#8199a8)}
.middle,.bottom{stroke:#132031;stroke-width:1.3}
.middle{fill:var(--red)}.bottom{fill:var(--blue)}
.plot:has(.tank_middle [data-known="false"]) .middle,
.plot:has(.tank_bottom [data-known="false"]) .bottom {fill:#93a5b0}
.plot:has(:is(.tank_middle,.tank_bottom) [data-known="false"]) .wash {opacity:.12}
.tile:has(.reading[data-known="false"]) {--accent:var(--muted)}
.tile:is(.fan_relay,.compressor_relay,.heat_rod_relay):has(.reading[data-on="false"]) .reading span:before{background:var(--muted)}
[data-fan="on"] .fan-ring{stroke:var(--mint)}
[data-fan="on"] .fan-blades{animation:fan-turn 4s linear infinite}
[data-compressor="on"] .pump-head{fill:var(--red)}
[data-heat="on"] .element{stroke:#ff864a}
@keyframes fan-turn{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.fan-blades{animation:none!important}}
.tile{position:absolute;translate:0 -50%;box-sizing:border-box;min-width:0;width:clamp(150px,21%,310px);
  background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:3px}
.fan_relay,.temp_evaporator,.heat_rod_relay{right:68%}
.compressor_relay,.tank_middle,.tank_bottom,.forecast{left:68%}
.fan_relay,.compressor_relay{top:15%}
.fan_relay{--accent:var(--mint)}
.compressor_relay{--accent:var(--red)}
.temp_evaporator{top:46%}.tank_middle{top:58%}
.temp_evaporator{--accent:var(--blue)}
.heat_rod_relay{top:77%}.tank_bottom{top:83%}
.heat_rod_relay{--accent:var(--gold)}
.tank_middle{--accent:var(--red)}
.tank_bottom{--accent:var(--blue)}
.tank_middle,.tank_bottom{background:color-mix(in srgb,var(--accent) 9%,var(--surface));border-color:color-mix(in srgb,var(--accent) 37%,var(--surface))}
button{display:flex;width:100%;min-width:0;box-sizing:border-box;border:none;background:none;cursor:pointer;text-align:left;
  font:inherit;color:inherit;padding:5px 9px;gap:5px;border-radius:6px;align-items:center;justify-content:space-between}
button:disabled{opacity:1;cursor:default}
button:enabled:hover{background:var(--tint)}
button:focus-visible{outline:2px solid var(--primary);outline-offset:-2px}
button span{color:var(--muted);font-size:clamp(.69rem,1.22cqw,.92rem);display:flex;gap:6px;align-items:center;font-weight:550}
button strong{font-size:clamp(.93rem,1.66cqw,1.22rem);font-weight:650;font-variant-numeric:tabular-nums}
.reading[data-known="true"] span:before{background:var(--accent)}
.detail{padding-block:3px 4px;line-height:1.3}
.detail span,.detail strong{font-size:clamp(.64rem,1.1cqw,.89rem)}
.detail span{font-weight:400}
.detail strong{font-weight:520}
.tank_middle button,.tank_bottom button{align-items:flex-start;flex-direction:column;gap:2px;padding:5px 10px}
:is(.tank_middle,.tank_bottom,.target_temperature) span:before{display:none}
:is(.tank_middle,.tank_bottom) strong{font-size:clamp(1.15rem,2.15cqw,1.65rem)}
.target_temperature:has(button[hidden]){display:none}
.target_temperature{left:50%;top:46%;translate:-50% -50%;width:auto;border:none;background:none;--ink:#f2f7fb}
.target_temperature button{justify-content:center;flex-direction:column;gap:0;line-height:1.32;color:var(--ink);padding:4px}
.target_temperature span{color:inherit;font-weight:480}
.target_temperature strong{font-size:clamp(.91rem,1.82cqw,1.5rem)}
.target_temperature button:hover{background:#0001}
[data-theme="light"] .target_temperature{--ink:#203c50}
[data-ready="false"]{color:var(--muted)}
@container schematic (731px <= width <= 1150px){
  .diagram{aspect-ratio:1080/447;padding-bottom:22px}
}
@container schematic (width < 731px){
  .diagram{aspect-ratio:auto;min-height:410px;padding:0}
  .plot{inset:0}
  .tile:not(.target_temperature){width:28%}
  .tile:not(.target_temperature) button{padding-inline:6px}
  .fan_relay,.temp_evaporator,.heat_rod_relay{right:70%}
  .compressor_relay,.tank_middle,.tank_bottom,.forecast{left:70%}
  .machine{width:36%;height:100%}
  .target_temperature strong{font-size:.92rem}
  .reading{flex-direction:column;align-items:flex-start;gap:2px}
  .target_temperature button{align-items:center}
  .detail{flex-wrap:wrap}
  .detail span,.detail strong{font-size:.7rem}
}
/* On phones, keep the target separate from the two measured temperatures. */
.status .short{display:none}
.leads{pointer-events:none}
@media (width < 1100px){
@container (width < 770px){
  header{min-height:44px;margin-bottom:6px;flex-wrap:wrap;gap:4px 8px}
  h2{font-size:clamp(1.05rem,2.1cqw,1.5rem)}
  .icon{display:none}
  .status{font-size:.82rem;padding:0 4px;margin-left:auto;border:none;gap:6px}
  .status .short{display:inline}
  .status .long{display:none}
}
@container schematic (width < 731px){
  .diagram{border:0;min-height:0;background:none;aspect-ratio:auto;padding:0}
  .plot{display:grid;position:relative;grid-template-columns:repeat(2,minmax(0,1fr));
    grid-template-areas:"tank target" "tank mid" "tank bottom" "fan comp" "evap rod";gap:8px 12px}
  .machine{position:static;translate:none;grid-area:tank;width:100%;height:clamp(214px,68cqw,308px);
    align-self:center;justify-self:center;min-width:0}
  .tile,.tile:not(.target_temperature){position:static;translate:none;align-self:stretch;
    min-width:0;width:auto;border:0;padding:0;margin:0;border-radius:9px}
  .target_temperature{grid-area:target;--ink:var(--primary-text-color,#16242d);background:var(--well)}
  [data-theme="light"] .target_temperature{--ink:var(--primary-text-color,#16242d)}
  .tank_middle{grid-area:mid}.tank_bottom{grid-area:bottom}
  .fan_relay{grid-area:fan}.compressor_relay{grid-area:comp}
  .temp_evaporator{grid-area:evap}.heat_rod_relay{grid-area:rod}
  .plot:has(.target_temperature button[hidden]){grid-template-areas:"tank mid" "tank bottom" "fan comp" "evap rod"}
  .plot:has(.forecast:not([hidden])){grid-template-areas:"tank target" "tank eta" "tank mid" "tank bottom" "fan comp" "evap rod"}
  :is(.tank_middle,.tank_bottom,.target_temperature) button.reading{
    height:100%;padding:7px 12px;align-items:flex-start;justify-content:center;gap:2px;line-height:1.2}
  button{min-height:44px;overflow-wrap:anywhere;line-height:1.25}
  button.reading{justify-content:center;padding-block:6px;gap:3px}
  button span{font-size:.92rem;font-weight:550}
  button strong{font-size:1.2rem}
  :is(.tank_middle,.tank_bottom,.target_temperature) .reading span{font-size:.92rem;color:var(--ink);font-weight:500}
  :is(.tank_middle,.tank_bottom,.target_temperature) .reading strong{font-size:clamp(1.38rem,6.4cqw,1.75rem)}
  :is(.temp_evaporator,.heat_rod_relay){background:var(--well)}
  .detail{padding-block:5px;flex-wrap:wrap;gap:2px 6px;align-content:center}
  .detail span,.detail strong{font-size:.86rem}
  .detail strong{font-weight:600}
  .tile.fan_relay,.tile.compressor_relay{align-self:start}
  .fan_relay .detail{position:relative}
  .fan_relay .detail:after{content:"";position:absolute;inset:auto 6px 0;height:4px;border-radius:4px;
    background:linear-gradient(to right,var(--mint) var(--command),var(--line) var(--command))}
  .fan_relay .detail[data-known="false"]:after{display:none}
}
@container schematic (width < 300px){
  .plot{column-gap:8px}
  .tile button{padding-inline:5px}
  :is(.tank_middle,.tank_bottom,.target_temperature) button.reading{padding-inline:7px}
}
@container (width < 350px){
  .status{margin-left:0}
}
}
@media (min-width:1100px){
@container schematic (max-width:385px){
  ${compactLayout}
}
}
@media (min-width:1100px){
@container (max-width:500px){
  .icon{display:none}header{gap:6px} h2{font-size:1rem}.status{font-size:.68rem}
}
@container (max-width:360px){header{flex-wrap:wrap}.status{margin-left:0}}
}
/* Fill the available height in a native Home Assistant section. */
@media (min-width:1100px){
  ha-card{padding:clamp(12px,4.2cqw,22px)}
  header{min-height:38px}
  @container (min-width:394px){.icon{display:grid}h2{font-size:clamp(1.05rem,4.2cqw,1.5rem)}}
  @container schematic (width > 385px) {
    .reading span{font-size:.75rem;font-weight:620;line-height:1.15}
    .reading strong{font-size:clamp(.85rem,3.1cqw,1.05rem);font-weight:660;line-height:1.12}
    .detail span{font-size:.68rem}
    .detail strong{font-size:.72rem;font-weight:640}
    :is(.tank_middle,.tank_bottom) strong{font-size:clamp(1.05rem,4.2cqw,1.5rem);font-weight:700}
  }
  @container schematic (385px < width <= 510px){
    .diagram{min-height:332px}
    .tile:not(.target_temperature) button{padding-inline:3px}
    .detail{gap:2px}
    .detail span,.detail strong{font-size:.67rem}
    .reading span{gap:4px}
    .target_temperature span{font-size:.66rem}
    .target_temperature strong{font-size:.86rem}
    /* Leave space between the water arrows and the two left readouts. */
    .machine,.target_temperature{left:51.5%}
    .machine{width:39%}
  }
  @container schematic (width > 510px) {
    .diagram{aspect-ratio:auto;min-height:390px;padding:0}
    .plot{inset:5px 0}
    .machine{width:37%;height:100%}
    .tile:not(.target_temperature){width:28%}
    .fan_relay,.temp_evaporator,.heat_rod_relay{right:70%}
    .compressor_relay,.tank_middle,.tank_bottom,.forecast{left:70%}
  }
  @container schematic (width <= 385px){
    .diagram{min-height:320px;padding:0}
    .plot{position:absolute;inset:9px;grid-template-rows:repeat(2,minmax(0,1fr)) auto auto}
    .diagram:has(.forecast:not([hidden])){min-height:374px}
    .plot:has(.forecast:not([hidden])){
      grid-template-areas:"tank eta" "tank mid" "tank bottom" "fan comp" "evap rod";
      grid-template-rows:repeat(3,minmax(0,1fr)) auto auto}
    .machine{width:100%;height:100%;min-height:0;min-width:0}
    .target_temperature{translate:0 -8px}
    .tile:not(.target_temperature) .reading{flex-direction:row;align-items:center;justify-content:space-between}
    :is(.tank_middle,.tank_bottom).tile .reading{flex-direction:column;align-items:flex-start}
    .detail{padding-block:3px;gap:3px}
    .detail span,.detail strong{font-size:clamp(.63rem,2.7cqw,.74rem)}
    .reading span{font-size:clamp(.67rem,2.74cqw,.82rem)}
    .reading strong{font-size:clamp(.83rem,3.58cqw,1.05rem)}
  }
}
.tile.forecast{top:36.5%;grid-area:eta;display:grid;grid-template-columns:1fr auto;
  gap:1px 7px;align-content:center;justify-items:start;padding:6px 10px;min-height:44px;
  background:var(--tint);border:1px solid color-mix(in srgb,var(--primary) 30%,var(--surface))}
.forecast:enabled:hover{background:color-mix(in srgb,var(--primary) 16%,var(--surface))}
.forecast svg{grid-column:2;grid-row:1/3;width:1.18rem;height:1.18rem;color:var(--primary)}
.forecast span{line-height:1.2;font-size:clamp(.72rem,2cqw,.87rem)}
.forecast strong{line-height:1.2;font-size:clamp(.86rem,2.7cqw,1.05rem)}
@container schematic (width < 731px){
  .tile.forecast{padding-inline:8px;column-gap:5px}
}
@media (min-width:1100px){
  @container schematic (385px < width < 462px){
    .tile.forecast{grid-template-columns:1fr}
    .forecast svg{display:none}
  }
}
@media (width < 1100px){
  @container schematic (width < 731px){
    .tile.forecast{padding-inline:11px}
    .forecast span{font-size:.87rem}
    .forecast strong{font-size:1.1rem}
  }
  @container schematic (width < 322px){
    .tile.forecast{grid-template-columns:1fr}
    .forecast svg{display:none}
  }
}
.settings{display:flex;gap:2px;margin:6px 0 -10px}
.panel { margin-top: 16px; }
.panel-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.panel details { margin-top: 8px; }
.panel summary {
  display: flex; align-items: center; gap: 6px; min-height: 44px; cursor: pointer;
  color: var(--muted); font-size: .88rem; font-weight: 550; list-style: none;
}
.panel summary::-webkit-details-marker { display: none; }
.panel summary::after, .panel button::after {
  content: ""; flex: none; width: 6px; height: 6px; margin-inline: auto 4px;
  border: solid var(--muted); border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg);
}
.panel summary::after { transform: rotate(45deg); }
.panel details[open] summary::after { transform: rotate(225deg); }
.panel button {
  display: flex; align-items: center; gap: 10px; text-align: start; font: inherit; line-height: 1.3;
  box-sizing: border-box; flex: 1 1 130px; min-width: 0; min-height: 58px; cursor: pointer;
  color: var(--ink); background: var(--well); border: 1px solid var(--line); border-radius: 12px;
  padding: 9px 12px;
}
.panel ha-icon { color: var(--primary-color, #4684b3); --mdc-icon-size: 21px; flex: none; }
.panel small, .panel b { display: block; overflow-wrap: anywhere; }
.panel small { color: var(--muted); font-size: .76rem; }
.panel b { margin-top: 2px; font-size: .95rem; font-weight: 620; font-variant-numeric: tabular-nums; }
.panel button:disabled { cursor: default; color: var(--muted); }
.panel button:disabled ha-icon { color: inherit; }
.panel button:disabled::after { visibility: hidden; }
.panel button:enabled:hover { background: var(--tint); }
.panel :focus-visible { outline: 2px solid var(--primary-color, #4684b3); outline-offset: -2px; }
@container (width < 490px) {
  .panel button { flex-basis: 124px; padding: 8px; gap: 6px; }
  .panel ha-icon { --mdc-icon-size: 18px; }
}
.panel details button{flex-basis:42%}
.settings:not(:has(button:not([hidden]))){display:none}
.setting{flex:1;justify-content:center;min-height:44px;gap:7px;padding:4px 6px}
.setting span{font-size:.82rem;font-weight:400;gap:7px}
.setting strong{font-size:.86rem;font-weight:650}
.setting span:before{content:"";flex:none;width:7px;height:7px;box-sizing:border-box;
  border:1px solid currentColor;border-radius:50%}
.setting[data-on="true"] span:before{background:#46e1a0;border-color:#46e1a0}
.setting[data-known="true"][data-on="false"] span:before{background:currentColor;opacity:.65}
@container (width < 425px){
  .settings{flex-wrap:wrap;border-top:1px solid var(--line);margin-top:10px}
  .setting{flex:1 1 auto;width:auto;gap:5px;padding-inline:5px}
  .setting span{font-size:.8rem;gap:5px}
}
</style>` +
    '<ha-card><header><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">' +
    '<path d="M12 2C10 6 5 10 5 14a7 7 0 0 0 14 0C19 10 14 6 12 2Z"/><path d="M8.5 14a3.5 3.5 0 0 0 3.5 3.5"/></svg></span>' +
    '<h2></h2><span class="status" role="status"><span class="long"></span><span class="short"></span></span></header><div class="schematic"><div class="diagram">' +
    '<div class="plot">' + schematic + '<svg class="leads" viewBox="0 0 1000 408" preserveAspectRatio="none" aria-hidden="true">' +
    '<path/>' +
    '</svg>' + callouts + forecast + '</div></div></div><div class="settings">' + footer + `</div>
      <div class="panel" hidden>
        <div class="panel-grid">${panelButtons(controls.slice(0, 3))}</div>
        <details>
          <summary></summary>
          <div class="panel-grid">${panelButtons(controls.slice(3))}</div>
        </details>
      </div>
    </ha-card>`;

  class TankCard extends HTMLElement {
    static getConfigForm() {
      return {
        schema: [
          {name:"device_id",selector:{device:{filter:[{integration:"proxon_hesp",model:"PROXON T300"}]}}},
          {name:"name",selector:{text:{}}},
          {name:"hide_controls",selector:{boolean:{}}}
        ],
        computeLabel: field => {
          if (field.name === "device_id") return "PROXON T300";
          if (field.name === "hide_controls") return document.documentElement.lang?.startsWith("en")
            ? "Hide controls" : "Bedienung ausblenden";
        }
      };
    }

    constructor() {
      super();
      this.origins = new WeakMap();
      this.revocations = new Map();
      this.forecastInputs = new WeakMap();
      this.session = 0;
      this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
      this.buttons = [...this.shadowRoot.querySelectorAll("button")].filter(b => b.dataset.key);
      this.panel = this.shadowRoot.querySelector(".panel");
      this.panelButtons = controls.map(([key, domain, , ...names]) => ({
        key, domain, names, button: this.shadowRoot.querySelector(`[data-panel="${key}"]`)
      }));
      this.shadowRoot.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (!button?.disabled && button?.dataset.entity) {
          this.dispatchEvent(new CustomEvent("hass-more-info", {
            bubbles: true, composed: true, detail: { entityId: button.dataset.entity }
          }));
        }
      });
    }
    setConfig(config) {
      if (config.device_id != null && (typeof config.device_id !== "string" || !config.device_id.trim())) {
        throw new Error("Invalid PROXON T300 device_id");
      }
      this.device = config.device_id;
      this.hideControls = config.hide_controls === true;
      this.titleText = typeof config.name === "string" ? config.name.trim() : "";
      this.bindings = null;
      this.render();
    }
    set hass(value) {
      const previous = this.ha;
      this.ha = value ?? { connected: false };
      this.render(previous);
    }
    getGridOptions() { return { columns: 12, rows: "auto" }; }
    getCardSize() { return 7; }
    connectedCallback() {
      this.render();
      this.resize = new ResizeObserver(() => this.drawLeads());
      this.resize.observe(this.shadowRoot.querySelector(".plot"));
    }
    disconnectedCallback() {
      this.resize?.disconnect();
      clearTimeout(this.expiryTimer);
      this.deadline = undefined;
    }

    // The integration alone estimates the compressor stop. Hide it on an
    // inconsistent HA update, and expire it even when HA sends nothing else.
    renderForecast(button, fields, states, lang) {
      const get = key => reported(states, fields.get(key));
      const sensor = get("heating_end_estimate");
      const end = instant(sensor?.state);
      const validUntil = instant(sensor?.attributes?.valid_until);
      const expiry = Math.min(end, validUntil);
      const now = Date.now();
      const zone = this.ha.config?.time_zone;
      let text = "";
      // The forecast covers at most 45 minutes, rounded to the nearest five.
      // A date far in the future must not overflow the browser's timeout.
      const horizon = now + 48 * 60_000;
      if (expiry > now && end <= horizon && validUntil <= horizon &&
          supportsForecast(get, sensor, this.forecastInputs) &&
          typeof zone === "string" && zone && sensor.attributes.device_class === "timestamp" &&
          (!fields.has("operation_enabled") || get("operation_enabled")?.state === "on") &&
          get("compressor_relay")?.state === "on" && get("heat_rod_relay")?.state === "off" &&
          get("boost_configured")?.state === "off" && get("defrost_relay")?.state === "off") {
        try {
          if (this.timeZone !== zone) {
            this.clock = new Intl.DateTimeFormat("en-GB", { timeZone:zone, hour:"2-digit", minute:"2-digit" });
            this.timeZone = zone;
          }
          text = (lang ? "≈ " : "ca. ") + this.clock.format(end);
        } catch { /* Without a valid HA time zone there is no reliable local time. */ }
      }
      const deadline = text && this.isConnected ? expiry : undefined;
      if (this.deadline !== deadline) {
        clearTimeout(this.expiryTimer);
        this.deadline = deadline;
        if (deadline) this.expiryTimer = setTimeout(() => {
          this.deadline = undefined;
          this.render();
        }, deadline - now);
      }
      const title = ["Voraussichtliches Ende des Verdichterbetriebs", "Estimated end of the compressor cycle"][lang];
      setIfChanged(button.dataset, "entity", text ? fields.get("heating_end_estimate") : "");
      setIfChanged(button, "disabled", !text);
      setIfChanged(button, "title", title);
      setIfChanged(button.querySelector("span"), "textContent", labels.heating_end_estimate[lang]);
      setIfChanged(button.querySelector("strong"), "textContent", text);
      setAttributeIfChanged(button, "aria-label", title + " " + text);
      if (button.hidden !== !text) {
        button.hidden = !text;
        // A new compact grid row moves the leaders even at the same plot height.
        if (this.isConnected) this.drawLeads();
      }
    }
    drawLeads() {
      const root = this.shadowRoot;
      const frame = root.querySelector(".plot").getBoundingClientRect();
      if (!frame.width || !frame.height) return;
      const matrix = root.querySelector(".machine").getScreenCTM();
      if (!matrix) return;
      const leads = root.querySelector(".leads");
      const small = getComputedStyle(root.querySelector(".plot")).display === "grid";
      const points = {fan_relay:[48,58],temp_evaporator:[46,95],heat_rod_relay:[79,266],
        compressor_relay:[158,56],tank_middle:[195,238],tank_bottom:[195,339]};
      const segments=[];
      for (const [key,[x,y]] of Object.entries(points)) {
        if (small && !key.startsWith("tank_")) continue;
        const to = new DOMPoint(x,y).matrixTransform(matrix);
        const box = root.querySelector("." + key).getBoundingClientRect();
        const originX = (box.left > to.x ? box.left : box.right) - frame.left;
        const originY = box.top + box.height/2 - frame.top;
        const endX = to.x - frame.left;
        const endY = to.y - frame.top;
        // Approach from above the two left labels to clear the water connections.
        if (key === "temp_evaporator" || key === "heat_rod_relay") {
          const top = box.top - frame.top;
          if (top > endY + 3) {
            const bend = Math.min(top - endY, box.width * .32);
            segments.push(`M${originX - bend - 8} ${top}L${originX - 8} ${endY}H${endX}`);
            continue;
          }
        }
        const dx = (endX-originX)*0.27;
        segments.push("M"+originX+" "+originY+"h"+dx+"L"+(endX-dx)+" "+endY+"H"+endX);
      }
      setAttributeIfChanged(leads, "viewBox", [0,0,frame.width,frame.height].join(" "));
      setAttributeIfChanged(leads.querySelector("path"), "d", segments.join(" "));
    }
    // Do not transfer a cached state object across HA sessions, tanks or
    // probe roles. Unchanged temperatures can still arrive with old timestamps.
    currentReports(online, previous) {
      const reports = Object.create(null);
      if (!online) this.session++;
      const { sources, selected, fields } = this.bindings;
      for (const [device, key, id, entry, disabled] of sources) {
        // HA may drop the state before publishing the disabled registry row.
        // Retire that ID's previous reports even when no object is present.
        if (disabled && previous?.entities !== this.ha.entities) {
          this.revocations.set(id, (this.revocations.get(id) ?? 0) + 1);
        }
        // A newly assigned ID may still carry an unrelated integration's state.
        const old = previous?.entities !== this.ha.entities && previous?.entities?.[id] && previous.states?.[id];
        if (old && typeof old === "object" && !this.origins.has(old)) this.origins.set(old, null);
        const obj = this.ha.states?.[id];
        if (!obj || typeof obj !== "object") continue;
        const origin = [this.session, device, entry, key, id, this.revocations.get(id)].join("/");
        if (!online || disabled) this.origins.set(obj, null);
        else if (!this.origins.has(obj)) this.origins.set(obj, origin);
        if (device === selected && fields.get(key) === id && this.origins.get(obj) === origin) reports[id] = obj;
      }
      return reports;
    }

    renderPanel(fields, states, lang) {
      let visible = false, more = false;
      for (const [index, { key, domain, names, button }] of this.panelButtons.entries()) {
        const id = fields.get("edit_" + key);
        const obj = reported(states, id);
        setIfChanged(button, "hidden", this.hideControls || !obj);
        setIfChanged(button.dataset, "entity", obj && !this.hideControls ? id : "");
        if (button.hidden) continue;
        visible = true;
        more ||= index >= 3;
        const available = domain === "switch" ? ["on", "off"].includes(obj.state)
          : /^-?\d+(?:\.\d+)?$/.test(obj.state);
        const value = !available ? ["Nicht verfügbar", "Unavailable"][lang]
          : domain === "switch" ? (obj.state === "on" ? ["Ein", "On"] : ["Aus", "Off"])[lang]
          : this.ha.formatEntityState?.(obj) ?? `${obj.state} ${obj.attributes?.unit_of_measurement ?? ""}`;
        setIfChanged(button, "disabled", !available);
        setIfChanged(button.querySelector("small"), "textContent", names[lang]);
        setIfChanged(button.querySelector("b"), "textContent", value);
        setAttributeIfChanged(button, "aria-label", names[lang] + ", " + value);
      }
      setIfChanged(this.panel.querySelector("summary"), "textContent", ["Weitere Einstellungen", "More settings"][lang]);
      setIfChanged(this.panel.querySelector("details"), "hidden", !more);
      setIfChanged(this.panel, "hidden", !visible);
    }

    render(previous) {
      if (!this.ha) return;
      const { entities, language, themes } = this.ha;
      const online = this.ha.connected !== false && this.ha.connection?.connected !== false;
      const lang = language?.startsWith("en") ? 1 : 0;
      if (!this.bindings || this.previous !== entities) {
        this.bindings = resolve(entities, this.device);
        this.previous = entities;
      }
      const { fields, ambiguous } = this.bindings;
      const states = this.currentReports(online, previous);
      this.renderPanel(fields, states, lang);
      const root = this.shadowRoot;
      const plot = root.querySelector(".plot");
      setIfChanged(plot.dataset, "theme", themes?.darkMode ? "dark" : "light");
      setIfChanged(root.querySelector("h2"), "textContent", this.titleText || ["Warmwasserspeicher", "Hot water tank"][lang]);
      let tankValues = 0;
      for (const button of this.buttons) {
        const k = button.dataset.key;
        if (k === "heating_end_estimate") {
          this.renderForecast(button, fields, states, lang);
          continue;
        }
        const id = fields.get(k);
        const obj = reported(states, id);
        const text = reading(k, obj, lang);
        setIfChanged(button.dataset, "entity", id || "");
        setIfChanged(button, "disabled", !obj);
        setIfChanged(button.dataset, "known", String(text !== null));
        setIfChanged(button.dataset, "on", String(obj?.state === "on"));
        if (k === "fan_percent") {
          const command = text === null ? "" : Number(obj.state) + "%";
          if (button.style.getPropertyValue("--command") !== command) button.style.setProperty("--command", command);
        }
        const label = labels[k][lang];
        setIfChanged(button.querySelector("span"), "textContent", label);
        setIfChanged(button.querySelector("strong"), "textContent", text ?? "–");
        const detail = button.classList.contains("detail");
        const setting = settings[k]?.[lang];
        if (setting) setIfChanged(button, "title", setting);
        // Avoid repeating the same saved switch value in the status row.
        // Keep the sensor visible when the switch is missing, locked or differs.
        const edit = k === "legionella_configured" ? "edit_legionella_config" : "edit_" + k;
        const repeated = setting && !this.hideControls && text !== null &&
          reported(states, fields.get(edit))?.state === obj.state;
        setIfChanged(button, "hidden", !!repeated || ((detail || setting || k === "target_temperature") && !id));
        setAttributeIfChanged(button, "aria-label", (detail ? labels[button.parentElement.classList[1]][lang] + ", " : "") +
          label + ", " + (setting ? setting + ", " : "") + (text ?? ["Nicht verfügbar","Unavailable"][lang]));
        if (k === "tank_bottom" || k === "tank_middle") tankValues += Number(text !== null);
        if (k.endsWith("_relay")) setIfChanged(plot.dataset, k.split("_")[0], text === null ? "unknown" : obj.state);
      }
      const status = root.querySelector(".status");
      setIfChanged(status.dataset, "ready", String(tankValues === 2));
      const description = (!online ? ["HA getrennt","HA disconnected"] :
        ambiguous ? ["T300 wählen","Select tank"] :
        !fields.size ? ["Kein Gerät","No device"] :
        tankValues === 2 ? ["Tankwerte verfügbar", "Tank values available"] :
        tankValues ? ["Teilweise", "Partial"] : ["Keine Werte", "No data"])[lang];
      setIfChanged(status.querySelector(".long"), "textContent", description);
      setIfChanged(status.querySelector(".short"), "textContent", tankValues
        ? tankValues + (lang ? "/2 sensors" : "/2 Fühler") : description);
    }
  }
  customElements.define(tag, TankCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: tag, name: "PROXON T300", description: "Warmwasserspeicher", preview: true });
})();
