(() => {
  const TAG = "proxon-airflow-card";
  const DOMAIN = "proxon_hesp";
  const TITLE = "Luftstrom im Zentralgerät";
  const TEMPERATURES = [
    { key: "outside_temperature", name: "Frischluft", position: "outside", direction: "right" },
    { key: "extract_temperature", name: "Abluft", position: "extract", direction: "left" },
    { key: "exhaust_temperature", name: "Fortluft", position: "exhaust", direction: "left" },
    { key: "supply_temperature", name: "Zuluft", position: "supply", direction: "right" },
  ];
  const DRIVES = [
    { key: "supply_rpm", name: "Zuluftlüfter", position: "supply-fan",
      details: [{ key: "supply_control_percent", name: "Ansteuerung", rawKey: "supply_control_raw" }] },
    { key: "extract_rpm", name: "Abluftlüfter", position: "extract-fan",
      details: [{ key: "extract_control_percent", name: "Ansteuerung", rawKey: "extract_control_raw" }] },
    { key: "compressor_rpm", name: "Verdichter", position: "compressor",
      details: [
        { key: "compressor_command_percent", name: "Stellgröße" },
        { key: "compressor_temperature", name: "Temperatur" },
      ] },
  ];
  const COMPONENTS = [
    { key: "preheat_outlet_temperature", name: "Nach Vorwärme", position: "preheat" },
    { key: "evaporator_temperature", name: "Verdampfer", position: "evaporator" },
    { key: "condenser_temperature", name: "Verflüssiger", position: "condenser" },
  ];
  const AIR_PROBES = [
    { key: "temperature_before_evaporator", name: "Vor Verdampfer", position: "before-evaporator", x: 341 },
    { key: "temperature_before_condenser", name: "Vor Verflüssiger", position: "before-condenser", x: 739 },
  ];
  const BYPASS = { key: "bypass_status", name: "Bypass", position: "bypass" };
  const PRIMARY = [...TEMPERATURES, ...DRIVES, BYPASS];
  const OPTIONAL_READINGS = [...COMPONENTS, ...AIR_PROBES];
  const FIELDS = [...PRIMARY, ...OPTIONAL_READINGS, ...DRIVES.flatMap(({ details }) => details)];
  const KEYS = [
    "connection", "last_update",
    ...FIELDS.flatMap(({ key, rawKey }) => rawKey ? [key, rawKey] : [key]),
  ];
  const ROLES = new Map([
    ["connection", "connection"],
    ["last_valid_received", "last_update"],
    ["temperature_fresh", "outside_temperature"],
    ["temperature_extract", "extract_temperature"],
    ["temperature_exhaust", "exhaust_temperature"],
    ["temperature_supply", "supply_temperature"],
    ["temperature_after_preheater", "preheat_outlet_temperature"],
    ["temperature_evaporator", "evaporator_temperature"],
    ["temperature_condenser", "condenser_temperature"],
    ["temperature_compressor", "compressor_temperature"],
    ["temperature_before_evaporator", "temperature_before_evaporator"],
    ["temperature_before_condenser", "temperature_before_condenser"],
    ["fan_supply_rpm", "supply_rpm"],
    ["fan_extract_rpm", "extract_rpm"],
    ["fan_supply_control_percent", "supply_control_percent"],
    ["fan_extract_control_percent", "extract_control_percent"],
    ["compressor_rpm", "compressor_rpm"],
    ["compressor_command_percent", "compressor_command_percent"],
    ["bypass_status", "bypass_status"],
  ]);
  const GATEWAY_ROLES = [...TEMPERATURES.map(({ key }) => key), "connection", "last_update"];
  const ENGLISH = {
    [TITLE]: "Airflow in the central unit",
    "PROXON – Luftstrom": "PROXON Airflow",
    "Luftwege und Messwerte des PROXON-Zentralgeräts": "Air paths and readings from the PROXON central unit",
    "PROXON-Zentralgerät": "PROXON central unit",
    "Bei einer einzelnen Anlage erfolgt die Auswahl automatisch.": "A single central unit is selected automatically.",
    "Bitte PROXON-Zentralgerät auswählen": "Select a PROXON central unit",
    "Kein PROXON-Zentralgerät gefunden": "No PROXON central unit found",
    "Frischluft": "Fresh air",
    "Abluft": "Extract air",
    "Fortluft": "Exhaust air",
    "Zuluft": "Supply air",
    "Zuluftlüfter": "Supply fan",
    "Abluftlüfter": "Extract fan",
    "Ansteuerung": "Drive command",
    "Stellwert (Rohwert)": "Drive command (raw)",
    "Verdichter": "Compressor",
    "Stellgröße": "Command",
    "Temperatur": "Temperature",
    "Nach Vorwärme": "After preheater",
    "Vor Verdampfer": "Before evaporator",
    "Vor Verflüssiger": "Before condenser",
    "Verdampfer": "Evaporator",
    "Verflüssiger": "Condenser",
    "Frischluftfilter": "Fresh air filter",
    "Abluftfilter": "Extract air filter",
    "Vorwärmung": "Preheater",
    "Wärmetauscher": "Heat exchanger",
    "Frischluft zur Zuluft, Abluft zur Fortluft": "Fresh air to supply air, extract air to exhaust air",
    "Zentralgerät mit Filtern, Ventilatoren, Wärmetauscher, Sommerbypass und Verdichter":
      "Central unit with filters, fans, heat exchanger, summer bypass and compressor",
    "Gateway-Details öffnen": "Open gateway details",
    "Verbindung getrennt": "Disconnected",
    "Verbindung unbekannt": "Connection unknown",
    "Empfangszeit fehlt": "No receipt timestamp",
    "Daten veraltet": "Data is stale",
    "Empfang aktiv": "Reception active",
    "Messwerte verfügbar": "Readings available",
    "Keine Daten": "No data",
    "Läuft": "Running",
    "Stillstand": "Stopped",
    "U/min": "rpm",
    "Ein": "On",
    "Aus": "Off",
  };

  function translate(label, language) {
    return language?.split("-")[0] === "de" ? label : ENGLISH[label] ?? label;
  }

  const SECOND = 1000;
  const PROXON_MAX_AGE_SECONDS = 30;

  const controls = ({ key, name, position, direction, details = [], optional = false }) => `
    <div class="readout readout--${position}${optional ? " component-reading" : ""}"${details.length ? ` role="group" data-aria-label="${name}"` : ""}${optional ? " hidden" : ""}>
      <button type="button" class="reading" data-entity="${key}" disabled>
        <span class="metric-name" data-label="${name}"></span>
        <span class="metric-value">–</span>
        ${direction ? `<svg class="port-direction" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <path d="${direction === "right" ? "M3 8h10m-4-4 4 4-4 4" : "M13 8H3m4-4L3 8l4 4"}"/>
        </svg>` : ""}
        <span class="metric-status"></span>
      </button>
      ${details.map((detail) => `<button type="button" class="detail" data-entity="${detail.key}" hidden>
        <span class="detail-name"></span><span class="metric-value"></span>
      </button>`).join("")}
    </div>`;

  const PORTS = ".readout--outside, .readout--extract, .readout--exhaust, .readout--supply";
  const INLINE_PROBES = AIR_PROBES.map(({ position }) => `.readout--${position}`).join(", ");
  const ROUTES = [
    ["supply", "M43 184H374C436 184 455 198 495 219L589 270C631 293 646 300 702 300H1037"],
    ["extract", "M1037 184H706C645 184 627 198 586 220L495 269C451 292 436 300 378 300H43"],
  ];

  const TERMINALS = {
    supply: [
      { port: "outside", x: 119, y: 184, direction: 1 },
      { port: "supply", x: 995, y: 300, direction: 1 },
    ],
    extract: [
      { port: "extract", x: 961, y: 184, direction: -1 },
      { port: "exhaust", x: 85, y: 300, direction: -1 },
    ],
  };

  const duct = ([circuit, path]) => `
    <g class="duct line--${circuit}">
      <path class="duct-halo" d="${path}"/>
      <path class="duct-edge" d="${path}"/>
      <path class="duct-bed" d="${path}"/>
      <path class="duct-light" d="${path}"/>
      <path class="duct-flow" d="${path}"/>
    </g>`;

  const terminals = Object.entries(TERMINALS).map(([circuit, ports]) =>
    ports.map(({ port, x, y, direction }) => `
      <g class="terminal terminal--${port} line--${circuit}" transform="translate(${x} ${y}) scale(${direction} 1)">
        <path d="M-11-13H-4V-19L16 0-4 19V13H-11Z"/>
        <path class="terminal-edge" d="M-4-19 16 0-4 19"/>
      </g>`).join("")
  ).join("");

  const portRisers = TERMINALS.supply.concat(TERMINALS.extract).map(({ port, y }) => {
    const x = port === "outside" || port === "exhaust" ? 43 : 1037;
    const top = y === 184;
    return `<path class="port-riser terminal--${port}" d="M${x} ${top ? 0 : 459}V${top ? y - 12 : y + 12}q0 ${top ? 12 : -12} ${x === 43 ? 12 : -12} ${top ? 12 : -12}"/>`;
  }).join("");

  const fan = (x, circuit) => `
    <g class="machine-fan line--${circuit}" transform="translate(${x} 184)">
      <rect class="fan-mount" x="-39" y="-39" width="78" height="78" rx="12"/>
      <circle class="fan-ring" r="32"/>
      <circle class="fan-groove" r="28"/>
      <g class="fan-blades">${[0, 60, 120, 180, 240, 300].map((angle) =>
        `<path class="fan-blade" d="M1-7C-11-3-22-13-16-21C-11-28 3-27 11-21C2-19-2-14 1-7Z" transform="rotate(${angle})"/>`
      ).join("")}</g>
      <circle class="fan-hub" r="7"/>
      <circle class="fastener" r="2"/>
      <path class="fan-screws" d="M-32-32h2m60 0h2m-64 64h2m60 0h2"/>
    </g>`;

  const filter = (x) => `
    <g transform="translate(${x} 150)">
      <rect class="filter-frame" width="20" height="68" rx="3"/>
      <path class="filter-pleats" d="M4 4L16 10 4 16 16 22 4 28 16 34 4 40 16 46 4 52 16 58 4 64"/>
      <path class="rail" d="M2 3V65M18 3V65"/>
    </g>`;

  const coil = (x, y, kind) => `
    <g class="coil coil--${kind}" transform="translate(${x} ${y})">
      <rect class="coil-frame" x="-11" y="-28" width="22" height="56" rx="4"/>
      <path class="coil-fins" d="M-6-23V23M0-23V23M6-23V23"/>
      <path class="coil-tube" d="M-8-16H8V-6H-8V4H8V14H-8"/>
    </g>`;

  const CARD_STYLES = `
      .schematic { container: schematic / inline-size; min-width: 0; }
      :host {
        display: block;
        container-type: inline-size;
        font-family: var(--paper-font-body1_-_font-family, system-ui, sans-serif);
        --outside-air: #46e1a0;
        --supply-air: #ff686b;
        --extract-air: #ffcc56;
        --exhaust-air: #55b6ff;
        --surface: var(--ha-card-background, var(--card-background-color, var(--card-background, #fff)));
        --ink: var(--primary-text-color, #16242d);
        --muted: var(--secondary-text-color, #4d5e6c);
        --line: color-mix(in srgb, var(--ink) 16%, var(--surface));
        --tint: color-mix(in srgb, var(--primary-color, #4684b3) 9%, var(--surface));
        --well: color-mix(in srgb, var(--surface) 96%, var(--ink));
        --card-padding: clamp(12px, 2.1cqw, 22px);
      }
      [hidden] { display: none !important; }
      ha-card { display: block; padding: var(--card-padding); color: var(--ink); }
  `;
  const TEMPLATE = `
    <style>
      ${CARD_STYLES}
      header { display: flex; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 14px; }
      .heading { display: flex; align-items: center; gap: 10px; min-width: 0; }
      .heading-icon {
        display: grid; place-items: center; flex: none; width: 38px; height: 38px;
        border-radius: 11px; background: var(--tint); color: var(--primary-color, #4684b3);
      }
      .heading-icon svg { width: 24px; height: 24px; }
      h2 { font-size: clamp(1.05rem, 2.1cqw, 1.5rem); font-weight: 680; line-height: 1.2; margin: 0; }
      .receiver {
        display: inline-flex; align-items: center; gap: 6px; flex: none; color: var(--muted);
        font-family: inherit; font-size: .75rem; line-height: 1.2;
        border: 1px solid var(--line); border-radius: 999px; background: none;
        padding: 6px 9px; cursor: pointer;
      }
      .receiver:disabled { cursor: default; }
      .receiver:enabled:hover { background: var(--tint); color: var(--ink); }
      .receiver:focus-visible { outline: 2px solid var(--primary-color, #4288b2); outline-offset: 2px; }
      .receiver::before { content: ""; flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--muted); }
      .receiver[data-state="fresh"]::before { background: var(--outside-air); }
      .diagram {
        --top-space: 12px;
        --bottom-space: 14px;
        --plot-height: calc(100% - var(--top-space) - var(--bottom-space));
        --core-top: .05;
        --inlet-top: .4038;
        --outlet-top: .6269;
        --probe-top: .581;
        --lower-readout-top: .757;
        --upper-readout-bottom: .783;
        position: relative; isolation: isolate; aspect-ratio: 1080 / 416;
        box-sizing: content-box; padding-block: var(--top-space) var(--bottom-space);
        border: 1px solid var(--line); border-radius: 16px;
        background:
          radial-gradient(ellipse at 50% 47%, var(--tint), transparent 68%),
          linear-gradient(150deg, var(--surface), var(--well));
      }
      /* The viewport is inset by 10% on each side. Readout positions follow its SVG anchors. */
      .core { position: absolute; inset: calc(var(--top-space) + var(--core-top) * var(--plot-height)) 10% auto; line-height: 0; }
      .machine { display: block; width: 100%; height: auto; }
      .readout {
        --accent: var(--muted);
        position: absolute; z-index: 1; display: grid; align-content: start; min-width: 0;
        border-radius: 6px;
      }
      .reading, .detail {
        display: grid; gap: 3px; align-content: center; width: 100%; min-width: 0;
        border: 0; background: none; color: inherit; font: inherit; text-align: start;
        cursor: pointer;
      }
      .reading { min-height: 42px; padding: 4px 8px; border-radius: 6px; }
      .detail {
        display: flex; align-items: baseline; justify-content: space-between; gap: 7px;
        padding: 4px 8px; min-height: 24px; border-radius: 4px;
        font-size: .68rem;
      }
      .reading:disabled, .detail:disabled { cursor: default; opacity: 1; }
      .reading:not(:disabled):hover, .detail:not(:disabled):hover { background: var(--tint); }
      .reading:focus-visible, .detail:focus-visible { outline: 2px solid var(--primary-color, #4288b2); outline-offset: -2px; }
      .readout--outside, .readout--exhaust { left: 2%; }
      .readout--extract, .readout--supply { right: 2%; }
      .readout--outside, .readout--extract { top: calc(var(--top-space) + var(--inlet-top) * var(--plot-height)); }
      .readout--exhaust, .readout--supply { top: calc(var(--top-space) + var(--outlet-top) * var(--plot-height)); }
      :is(${PORTS}) {
        width: 13%; min-width: 123px; translate: 0 -50%;
        border-radius: 12px;
        --port-fill: color-mix(in srgb, var(--accent) 15%, var(--surface));
        --port-edge: color-mix(in srgb, var(--accent) 45%, var(--surface));
        box-shadow: 0 8px 18px rgb(0 0 0 / .13);
      }
      :is(${PORTS}) .reading {
        min-height: 62px; padding: 8px 9px 8px 10px; border-radius: inherit;
        grid-template-columns: minmax(0, 1fr) auto;
        align-items: center; column-gap: 5px;
        border: 1px solid var(--port-edge);
        background: linear-gradient(145deg, var(--port-fill), var(--surface) 88%);
      }
      :is(${PORTS}) .reading:not(:disabled):hover { background: color-mix(in srgb, var(--accent) 7%, var(--port-fill)); }
      :is(${PORTS}) .metric-name::before { display: none; }
      :is(${PORTS}) :is(.metric-name, .metric-value, .metric-status) { grid-column: 1; }
      .port-direction {
        grid-area: 1 / 2 / 3 / 3; width: 18px; height: 18px;
        color: color-mix(in srgb, var(--accent) 58%, var(--ink));
        border-radius: 6px; padding: 2px;
      }
      .port-direction path { fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
      .readout--extract .reading, .readout--supply .reading { direction: rtl; }
      .readout--extract :is(.metric-name,.metric-value,.metric-status),
      .readout--supply :is(.metric-name,.metric-value,.metric-status) { direction: ltr; justify-self: end; }
      .reading[data-state="unknown"] .port-direction { color: var(--muted); background: var(--well); }
      .readout--outside { --accent: var(--outside-air); }
      .readout--extract { --accent: var(--extract-air); }
      .readout--exhaust { --accent: var(--exhaust-air); }
      .readout--supply { --accent: var(--supply-air); }
      .readout--supply-fan { --accent: var(--outside-air); left: 36.3%; }
      .readout--extract-fan { --accent: var(--extract-air); left: 63.7%; }
      .readout--bypass { left: 50%; }
      .readout--bypass .reading[data-state="on"] { --accent: var(--outside-air); }
      .readout--compressor { --accent: var(--supply-air); left: 58.7%; }
      .readout--preheat { --accent: var(--outside-air); left: 22.9%; }
      .readout--evaporator { --accent: var(--exhaust-air); left: 28.4%; }
      .readout--condenser { --accent: var(--supply-air); left: 71.6%; }
      .readout--before-evaporator { --accent: var(--exhaust-air); left: 35.26%; }
      .readout--before-condenser { --accent: var(--supply-air); left: 64.74%; }
      :is(.readout--supply-fan, .readout--extract-fan, .readout--bypass, .readout--preheat) {
        bottom: calc(var(--bottom-space) + var(--upper-readout-bottom) * var(--plot-height));
      }
      :is(.readout--evaporator, .readout--compressor, .readout--condenser) {
        top: calc(var(--top-space) + var(--lower-readout-top) * var(--plot-height));
      }
      :is(.readout--supply-fan, .readout--extract-fan, .readout--bypass, .readout--compressor,
        .readout--preheat, .readout--evaporator, .readout--condenser) { translate: -50% 0; }
      .readout:not(:is(${PORTS}, ${INLINE_PROBES})) {
        border: 1px solid var(--line);
        border-radius: 10px;
        background: linear-gradient(145deg, var(--surface), var(--well));
        box-shadow: 0 4px 12px rgb(0 0 0 / .09);
        padding-bottom: 3px;
      }
      .readout:not(:is(${PORTS}, ${INLINE_PROBES})) .reading { border-radius: inherit; }
      :is(${INLINE_PROBES}) {
        translate: -50% -100%;
        top: calc(var(--top-space) + var(--probe-top) * var(--plot-height));
        border-radius: 7px;
        color: #f0f6fc;
        --muted: #b7c7d6;
      }
      :is(${INLINE_PROBES}) .reading {
        align-content: center;
        gap: 2px;
        min-height: 39px;
        padding: 3px 6px;
        background: #182533;
        border: 1px solid #4a6073;
        border-radius: inherit;
      }
      :is(${INLINE_PROBES}) .reading:not(:disabled):hover { background: #253c50; }
      :is(${INLINE_PROBES}) .metric-name { color: var(--muted); font-size: .66rem; }
      :is(${INLINE_PROBES}) .metric-value { font-size: .91rem; }
      :is(${INLINE_PROBES}) .metric-status {
        position: absolute; clip-path: inset(50%);
        width: 1px; height: 1px; overflow: hidden;
      }
      :is(${INLINE_PROBES}):has(.reading[data-state="unknown"]) { --accent: var(--muted); }
      .metric-name {
        display: flex; align-items: center; gap: 6px; color: var(--muted); white-space: nowrap;
        font-size: .75rem; font-weight: 620; line-height: 1.15;
      }
      .metric-name::before {
        content: ""; flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--accent);
      }
      .reading[data-state="unknown"] .metric-name::before { background: var(--muted); opacity: .55; }
      .metric-value {
        font-size: clamp(.94rem, 1.8cqw, 1.25rem); font-weight: 700; line-height: 1.12;
        font-variant-numeric: tabular-nums; white-space: nowrap;
      }
      :is(${PORTS}) .metric-value {
        font-size: clamp(1rem, 2.1cqw, 1.5rem);
      }
      .component-reading .metric-value { font-size: clamp(.85rem, 1.55cqw, 1.05rem); font-weight: 660; }
      .metric-status, .detail-name { color: var(--muted); font-size: .68rem; line-height: 1.1; }
      .detail .metric-value { font-size: .72rem; font-weight: 640; }
      .reading[data-state="running"] .metric-status { display: none; }
      .diagram[data-receipt="unavailable"] .metric-status { display: none; }
      .case-shadow { fill: #080d15; opacity: .53; filter: url(#case-shadow); }
      .case-wall { fill: url(#shell); stroke: #8795a6; stroke-width: 1.25; }
      .case-edge { fill: none; stroke: url(#case-highlight); stroke-width: 1.45; }
      .case-interior { fill: url(#interior); stroke: #080d16; stroke-width: 2; }
      .case-texture { fill: url(#perforation); opacity: .07; }
      .case-glass { fill: url(#front-glass); }
      .case-bay { fill: url(#lower-bay); }
      .case-flange { fill: none; stroke: #8193a8; stroke-width: 1; opacity: .28; }
      .case-studs { fill: #71869b; stroke: #23364b; stroke-width: 1; }
      .fastener-slot { stroke: #203043; stroke-width: .8; stroke-linecap: round; }
      .rail { fill: none; stroke: #8297ad; stroke-width: 1; opacity: .46; }
      .fastener { fill: #9bacc0; }
      .filter-frame { fill: #273c4d; stroke: #97abbd; stroke-width: 1.25; }
      .filter-pleats { fill: none; stroke: #c6d5e2; stroke-width: 1.55; opacity: .86; }
      .heat-frame { fill: #111923; stroke: #8b9eb5; stroke-width: 1.25; }
      .heat-box { fill: url(#plate); stroke: #8498ac; stroke-width: 1; }
      .heat-detail { fill: url(#fins); opacity: .57; }
      .heat-stamp { fill: #dbe5f2; opacity: .9; paint-order: stroke; stroke: #1a2634; stroke-width: 2px; }
      .duct path { fill: none; stroke-linecap: round; stroke-linejoin: round; }
      .duct { --flow-gradient: url(#supply-flow); }
      .duct.line--extract { --flow-gradient: url(#extract-flow); }
      .duct-halo { stroke: var(--flow-gradient); stroke-width: 28; opacity: 0; filter: url(#flow-glow); }
      .duct[data-state="running"] .duct-halo { opacity: .24; }
      .duct-edge { stroke: #0c121d; stroke-width: 27; }
      .duct-bed { stroke: var(--flow-gradient); stroke-width: 22; opacity: .4; }
      .duct[data-state="running"] .duct-bed { opacity: 1; }
      .duct[data-state="unknown"] .duct-bed { stroke: #495869; opacity: .85; }
      .duct-light { stroke: #fff; stroke-width: 1; opacity: .38; translate: 0 -6px; }
      .duct-flow { stroke: #f9ffff; stroke-width: 2.4; stroke-dasharray: 9 43; opacity: 0; }
      .duct[data-state="running"] .duct-flow { opacity: .58; animation: cross-flow 2.6s linear infinite; }
      .diagram[data-bypass="active"] .duct .duct-flow {
        clip-path: url(#outside-exchanger);
      }
      .terminal--outside { --port-color: var(--outside-air); }
      .terminal--extract { --port-color: var(--extract-air); }
      .terminal--exhaust { --port-color: var(--exhaust-air); }
      .terminal--supply { --port-color: var(--supply-air); }
      .terminal path:first-child {
        fill: color-mix(in srgb, var(--port-color) 43%, #29394b);
        stroke: #111922; stroke-width: 2.4; stroke-linejoin: round; paint-order: stroke;
      }
      .terminal[data-state="running"] path:first-child { fill: var(--port-color); }
      .terminal[data-state="unknown"] path:first-child { fill: #546375; }
      .terminal-edge { fill: none; stroke: #fff; stroke-width: 1; opacity: .35; }
      .port-riser { display: none; fill: none; stroke-linecap: round; stroke-linejoin: round; }
      .diagram:has(:is(.readout--outside, .readout--supply) .reading:enabled:is(:hover, :focus-visible))
        .duct.line--supply[data-state="running"] .duct-halo,
      .diagram:has(:is(.readout--extract, .readout--exhaust) .reading:enabled:is(:hover, :focus-visible))
        .duct.line--extract[data-state="running"] .duct-halo { opacity: .52; }
      .port-collar { fill: url(#collar); stroke: #8ea2b6; stroke-width: 1; opacity: .9; }
      .fan-mount { fill: url(#shell); stroke: #8398ac; stroke-width: 1.2; }
      .fan-ring { fill: url(#interior); stroke: #71899f; stroke-width: 1.6; }
      .fan-groove { fill: none; stroke: #4f657e; stroke-width: .8; }
      .fan-screws { fill: none; stroke: #adc0d3; stroke-width: 1.8; stroke-linecap: round; }
      .fan-blades { transform-box: fill-box; transform-origin: center; }
      .fan-blade { fill: url(#rotor); stroke: #b4c5d5; stroke-width: .55; }
      .fan-hub { fill: #384b60; stroke: #98adc1; stroke-width: 1; }
      .machine-fan[data-state="running"] .fan-blades { animation: fan-turn 4s linear infinite; }
      .machine-fan.line--supply[data-state="running"] .fan-ring { stroke: var(--outside-air); }
      .machine-fan.line--extract[data-state="running"] .fan-ring { stroke: var(--extract-air); }
      .refrigerant-line { fill: none; stroke: #ba8d68; stroke-width: 2.1; opacity: .68; }
      .coil-frame { fill: url(#shell); stroke: #9cadbf; stroke-width: 1.15; }
      .coil-fins { stroke: #92a6bb; stroke-width: 1.35; }
      .coil-tube { fill: none; stroke: #88bff5; stroke-width: 1.5; }
      .coil--hot .coil-tube { stroke: #fe9e7e; }
      .pump-case { fill: url(#shell); stroke: #94abc1; stroke-width: 1.3; }
      .pump-head { fill: #8dabc0; }
      .compressor-mark[data-state="running"] .pump-head {
        fill: var(--supply-air); animation: compressor-pulse 2.5s ease-in-out infinite;
      }
      .damper-frame { fill: #172a39; stroke: #7c93aa; stroke-width: 1.2; }
      .damper-blade { stroke: #9bb1c5; stroke-width: 3; stroke-linecap: round; }
      .bypass-mark[data-state="active"] .damper-blade { stroke: var(--outside-air); transform: rotate(-18deg); }
      .bypass-mark[data-state="unknown"] .damper-blade { opacity: .55; }
      .component-label { fill: #c9d6e4; font-size: 13px; font-weight: 590; letter-spacing: .12px; }
      .label-leader { fill: none; stroke: #adbecf; stroke-width: 1; opacity: .6; }
      .reading-leader { fill: none; stroke: var(--muted); stroke-width: 1.2; opacity: .7; }
      .leader-end { fill: var(--muted); opacity: .7; }
      .component-probe { display: none; }
      .component-probe path { fill: none; stroke: var(--muted); stroke-width: 1.2; opacity: .72; }
      .component-probe .probe-medium { display: none; }
      .component-probe circle { fill: var(--probe); stroke: #132031; stroke-width: 1.3; }
      .probe--preheat { --probe: var(--outside-air); }
      .probe--evaporator { --probe: var(--exhaust-air); }
      .probe--condenser { --probe: var(--supply-air); }
      .probe--before-evaporator { --probe: var(--exhaust-air); }
      .probe--before-condenser { --probe: var(--supply-air); }
      .air-probe path { stroke: #8ba6bf; opacity: .9; }
      .diagram:has(.readout--before-evaporator:not([hidden])) .probe--before-evaporator,
      .diagram:has(.readout--before-condenser:not([hidden])) .probe--before-condenser { display: initial; }
      .diagram:has(.readout--before-evaporator .reading[data-state="unknown"]) .probe--before-evaporator,
      .diagram:has(.readout--before-condenser .reading[data-state="unknown"]) .probe--before-condenser { --probe: #8297ad; }
      .diagram:has(.readout--preheat:not([hidden])) .probe--preheat,
      .diagram:has(.readout--evaporator:not([hidden])) .probe--evaporator,
      .diagram:has(.readout--condenser:not([hidden])) .probe--condenser { display: initial; }
      .diagram:has(.readout--preheat:not([hidden])) .label--preheat,
      .diagram:has(.readout--evaporator:not([hidden])) .label--evaporator,
      .diagram:has(.readout--condenser:not([hidden])) .label--condenser { display: none; }
      @keyframes cross-flow { to { stroke-dashoffset: -52; } }
      @keyframes fan-turn { to { transform: rotate(360deg); } }
      @keyframes compressor-pulse { 50% { opacity: .65; } }
      @container schematic (730px < width <= 980px) {
        /* Give the detail rows more room below the unchanged SVG viewport. */
        .diagram {
          --core-top: .04653;
          --inlet-top: .3758;
          --outlet-top: .5834;
          --probe-top: .542;
          --lower-readout-top: .7045;
          --upper-readout-bottom: .777;
          aspect-ratio: 1080 / 447;
        }
        :is(${PORTS}) { min-width: 91px; }
        :is(${PORTS}) .reading { min-height: 50px; column-gap: 3px; padding: 6px; }
        .port-direction { width: 14px; height: 14px; }
        .metric-name { font-size: .68rem; }
        .metric-value, :is(${PORTS}) .metric-value { font-size: 1rem; }
        .detail-name, .detail .metric-value { font-size: .61rem; }
        :is(.readout--supply-fan, .readout--extract-fan) .reading { min-height: 38px; }
        .readout--preheat { left: 19.7%; }
        .readout--condenser { left: 76%; }
        .component-probe .probe-wide { display: none; }
        .component-probe .probe-medium { display: initial; }
      }
      @container schematic (max-width: 730px) {
        .diagram {
          --diagram-gap: 8px;
          aspect-ratio: auto; display: grid; align-items: start;
          grid-template-columns: minmax(0,1fr) minmax(0,.9fr) minmax(0,1fr);
          grid-template-areas: "supply-fan bypass extract-fan" "outside . extract" "device device device"
            "exhaust . supply" var(--probe-row,) var(--component-row,) "compressor compressor compressor";
          gap: var(--diagram-gap) 5px; padding: 9px 7px 12px;
        }
        .core { position: relative; inset: auto; grid-area: device; aspect-ratio: 1080 / 300; overflow: clip; margin-inline: -6px; }
        .machine { position: absolute; left: 0; top: 50%; transform: translateY(-51.6%); }
        .readout { position: relative; inset: auto; translate: none; justify-self: center; }
        .readout--outside { grid-area: outside; justify-self: start; }
        .readout--extract { grid-area: extract; justify-self: end; }
        .readout--exhaust { grid-area: exhaust; justify-self: start; }
        .readout--supply { grid-area: supply; justify-self: end; }
        :is(${PORTS}) {
          width: min(100%, 150px); min-width: 0;
          /* Match the SVG risers at 43 / 1080 of the inset core width. */
          --lead-offset: calc((100cqw - 6px) * .039815 - 6px);
        }
        :is(${PORTS})::after {
          content: ""; position: absolute; width: 2px; height: var(--diagram-gap);
          background: color-mix(in srgb, var(--accent) 65%, var(--surface));
          pointer-events: none;
        }
        :is(.readout--outside,.readout--extract)::after { top: 100%; }
        :is(.readout--exhaust,.readout--supply)::after { bottom: 100%; }
        :is(.readout--outside,.readout--exhaust)::after { left: calc(var(--lead-offset) - 1px); }
        :is(.readout--extract,.readout--supply)::after { right: calc(var(--lead-offset) - 1px); }
        .port-riser { display: initial; stroke: color-mix(in srgb, var(--port-color) 65%, var(--surface)); stroke-width: 2px; vector-effect: non-scaling-stroke; }
        .diagram[data-receipt="unavailable"] .port-riser { stroke: var(--muted); opacity: .55; }
        .diagram[data-receipt="unavailable"] :is(${PORTS})::after { background: var(--muted); opacity: .55; }
        .readout--supply-fan { grid-area: supply-fan; justify-self: end; }
        .readout--extract-fan { grid-area: extract-fan; justify-self: start; }
        .readout--bypass { grid-area: bypass; }
        .readout--compressor {
          grid-area: compressor; width: min(100%, 320px); box-sizing: border-box;
          grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
          align-items: center; align-self: center; padding: 5px 2px;
          border: 1px solid var(--line); border-radius: 10px; background: var(--well);
        }
        .readout--compressor > .reading { grid-row: 1 / span 2; }
        .diagram:has(:is(.readout--preheat,.readout--evaporator,.readout--condenser):not([hidden])) {
          --component-row: "preheat evaporator condenser";
        }
        .readout--preheat { grid-area: preheat; justify-self: start; }
        .readout--evaporator { grid-area: evaporator; }
        .readout--condenser { grid-area: condenser; justify-self: end; }
        .diagram:has(:is(${INLINE_PROBES}):not([hidden])) { --probe-row: "probes probes probes"; }
        :is(${INLINE_PROBES}) {
          grid-area: probes;
          width: calc(50% - 3px);
          color: var(--ink);
          --muted: var(--secondary-text-color, #4d5e6c);
        }
        .readout--before-evaporator { justify-self: start; }
        .readout--before-condenser { justify-self: end; }
        :is(${INLINE_PROBES}) .reading {
          min-height: 44px;
          padding: 5px 8px;
          background: var(--surface);
          border-color: color-mix(in srgb, var(--accent) 32%, var(--surface));
        }
        :is(${INLINE_PROBES}) .reading:not(:disabled):hover { background: var(--tint); }
        .component-probe path, .reading-leader { display: none; }
        .air-probe path {
          display: initial; stroke: var(--probe); stroke-width: 1px;
          vector-effect: non-scaling-stroke;
        }
        .air-probe circle { r: 6px; vector-effect: non-scaling-stroke; }
      }
      @container schematic (max-width: 500px) {
        .diagram { --diagram-gap: 6px; column-gap: 4px; }
        .core { width: min(88%, 365px); margin-inline: 0; justify-self: center; }
        .port-riser, :is(${PORTS})::after { display: none; }
        .reading { padding: 4px 5px; }
        :is(${PORTS}) .reading { min-height: 46px; padding: 5px 6px 5px 7px; }
        .port-direction { width: 15px; height: 15px; }
        :is(${PORTS}) .metric-value { font-size: .95rem; }
        .detail { padding: 4px 5px; gap: 3px; }
        .metric-name { font-size: .67rem; gap: 4px; }
        .metric-name::before { width: 4px; height: 4px; }
        .metric-value { font-size: .875rem; }
        .detail-name, .detail .metric-value { font-size: .60rem; }
        .metric-status { font-size: .62rem; }
        .component-label { font-size: 25px; }
        .component-label--secondary { display: none; }
        .heat-stamp {
          transform: translateY(-132px);
          font-size: 32px;
          opacity: .92;
          paint-order: stroke;
          stroke: #172535;
          stroke-width: 4px;
        }
        .readout--preheat .metric-name { white-space: normal; }
      }
      @container schematic (max-width: 332px) {
        .readout--compressor .reading { padding-inline-start: 8px; }
        :is(${PORTS}) .reading { grid-template-columns: 1fr; }
        .port-direction { display: none; }
        .metric-name::before { display: none; }
        :is(${INLINE_PROBES}) .metric-name::before { display: initial; }
        .metric-value { font-size: .8rem; }
        .detail { flex-wrap: wrap; }
      }
      @container (max-width: 500px) { .heading-icon { display: none; } }
      @media (prefers-reduced-motion: reduce) {
        .duct[data-state="running"] .duct-flow, .machine-fan[data-state="running"] .fan-blades,
        .compressor-mark[data-state="running"] .pump-head { animation: none; }
      }
    </style>
    <ha-card>
      <header>
        <div class="heading">
          <span class="heading-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
              <path d="M3 8.5h12a2.5 2.5 0 1 0-2.5-2.5M3 12h15.5a2.5 2.5 0 1 1-2.5 2.5M3 15.5h8a2 2 0 1 1-2 2"/>
            </svg>
          </span>
          <h2></h2>
        </div>
        <button type="button" class="receiver" disabled></button>
      </header>
      <div class="schematic">
      <div class="diagram" role="group" data-aria-label="Frischluft zur Zuluft, Abluft zur Fortluft">
        ${controls({ ...COMPONENTS[0], optional: true })}
        ${controls(DRIVES[0])}
        ${controls(BYPASS)}
        ${controls(DRIVES[1])}
        ${TEMPERATURES.slice(0, 2).map(controls).join("")}
        <div class="core" role="img" data-aria-label="Zentralgerät mit Filtern, Ventilatoren, Wärmetauscher, Sommerbypass und Verdichter">
          <svg class="machine" viewBox="0 0 1080 459" aria-hidden="true" focusable="false">
            <defs>
              <filter id="case-shadow" x="-10%" y="-30%" width="120%" height="170%"><feGaussianBlur stdDeviation="9"/></filter>
              <filter id="flow-glow" x="-10%" y="-25%" width="120%" height="150%"><feGaussianBlur stdDeviation="6"/></filter>
              <linearGradient id="shell" x2=".48" y2="1">
                <stop stop-color="#9aaabd"/><stop offset=".065" stop-color="#4a5666"/>
                <stop offset=".42" stop-color="#2a3546"/><stop offset="1" stop-color="#202938"/>
              </linearGradient>
              <linearGradient id="case-highlight" x1="0" y1="0" x2="0" y2="1">
                <stop stop-color="#d3deed" stop-opacity=".8"/><stop offset=".45" stop-color="#94aabd" stop-opacity=".14"/>
                <stop offset="1" stop-color="#9bb5cf" stop-opacity=".5"/>
              </linearGradient>
              <radialGradient id="interior" cx=".43" cy=".21" r=".84">
                <stop stop-color="#313b49"/><stop offset=".65" stop-color="#202837"/><stop offset="1" stop-color="#111825"/>
              </radialGradient>
              <linearGradient id="front-glass" x1="0" y1="0" x2="0" y2="1">
                <stop stop-color="#d8e8ff" stop-opacity=".16"/><stop offset="1" stop-color="#a0b5d0" stop-opacity="0"/>
              </linearGradient>
              <linearGradient id="lower-bay" x1="0" y1="0" x2="0" y2="1">
                <stop stop-color="#0a1321" stop-opacity=".35"/><stop offset="1" stop-color="#070e18" stop-opacity=".82"/>
              </linearGradient>
              <linearGradient id="plate" x2=".8" y2="1">
                <stop stop-color="#758898"/><stop offset=".53" stop-color="#395167"/><stop offset="1" stop-color="#263c52"/>
              </linearGradient>
              <linearGradient id="rotor" x2=".72" y2="1">
                <stop stop-color="#c4d5e5"/><stop offset="1" stop-color="#728ca6"/>
              </linearGradient>
              <linearGradient id="collar" x1="0" y1="0" x2="1" y2="0">
                <stop stop-color="#324559"/><stop offset=".42" stop-color="#a4bacb"/>
                <stop offset=".66" stop-color="#9aacbc"/><stop offset="1" stop-color="#405669"/>
              </linearGradient>
              <linearGradient id="supply-flow" gradientUnits="userSpaceOnUse" x1="43" x2="1037">
                <stop stop-color="#19815a"/><stop offset=".13" stop-color="var(--outside-air)"/>
                <stop offset=".44" stop-color="var(--outside-air)"/><stop offset=".51" stop-color="#71e8c4"/>
                <stop offset=".61" stop-color="#ff9d83"/><stop offset=".70" stop-color="var(--supply-air)"/>
                <stop offset=".88" stop-color="var(--supply-air)"/><stop offset="1" stop-color="#bd4456"/>
              </linearGradient>
              <linearGradient id="extract-flow" gradientUnits="userSpaceOnUse" x1="43" x2="1037">
                <stop stop-color="#215eac"/><stop offset=".13" stop-color="var(--exhaust-air)"/>
                <stop offset=".39" stop-color="var(--exhaust-air)"/><stop offset=".50" stop-color="#8dc4ff"/>
                <stop offset=".57" stop-color="#ffe099"/><stop offset=".63" stop-color="var(--extract-air)"/>
                <stop offset=".87" stop-color="var(--extract-air)"/><stop offset="1" stop-color="#aa741a"/>
              </linearGradient>
              <clipPath id="outside-exchanger"><path d="M0 0H400V459H0ZM680 0H1080V459H680Z"/></clipPath>
              <pattern id="perforation" width="6" height="6" patternUnits="userSpaceOnUse">
                <circle cx="2" cy="2" r=".65" fill="#a1b7cb"/>
              </pattern>
              <pattern id="fins" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(-34)">
                <path d="M0 0V7" stroke="#b7cada" stroke-width="1.2"/>
                <path d="M2 0V7" stroke="#0c1829" stroke-width="1.05"/>
              </pattern>
            </defs>
            <rect class="case-shadow" x="138" y="116" width="804" height="253" rx="23"/>
            <rect class="case-wall" x="140" y="107" width="800" height="253" rx="22"/>
            <rect class="case-edge" x="145" y="111" width="790" height="244" rx="19"/>
            <rect class="case-interior" x="152" y="119" width="776" height="229" rx="14"/>
            <rect class="case-flange" x="157" y="124" width="766" height="219" rx="10"/>
            <rect class="case-texture" x="156" y="123" width="768" height="220" rx="11"/>
            <path class="case-bay" d="M157 244H923V332Q923 343 912 343H168Q157 343 157 332Z"/>
            <path class="case-glass" d="M168 125H912Q921 125 921 135V162Q544 198 159 214V135Q159 125 168 125Z"/>
            <path class="rail" d="M162 241H419M661 241H918M164 337H919M169 131H459M621 131H911"/>
            ${[[150, 118], [930, 118], [150, 349], [930, 349], [410, 116], [670, 116], [490, 351], [590, 351]].map(([cx, cy]) =>
              `<g transform="translate(${cx} ${cy})">
                <circle class="case-studs" r="3.4"/><path class="fastener-slot" d="M-1.2 1.2l2.4-2.4"/>
              </g>`
            ).join("")}
            <path class="heat-frame" d="M480 152H600L660 241L600 323H480L420 241Z"/>
            <path class="heat-box" d="M484 158H596L653 241L596 317H484L427 241Z"/>
            <path class="heat-detail" d="M487 163H593L647 241L593 312H487L433 241Z"/>
            <path class="rail" d="M488 168H592L641 241L592 307H488L439 241Z"/>
            <path class="refrigerant-line" d="M248 325V334Q248 342 257 342H823Q832 342 832 334V325M658 328V342"/>
            ${portRisers}
            ${ROUTES.map(duct).join("")}
            ${[140, 940].flatMap((x) => [184, 300].map((y) =>
              `<rect class="port-collar" x="${x - 5}" y="${y - 15}" width="10" height="30" rx="2"/>`
            )).join("")}
            ${terminals}
            ${filter(191)}${filter(869)}
            ${coil(252, 184, "hot")}
            ${fan(355, "supply")}${fan(725, "extract")}
            ${coil(248, 300, "cold")}${coil(832, 300, "hot")}
            <g class="bypass-mark" transform="translate(540 132)">
              <rect class="damper-frame" x="-30" y="-11" width="60" height="22" rx="5"/>
              <path class="damper-blade" d="M-18 0H18"/>
              <circle class="fastener" r="2.4"/>
            </g>
            <g class="compressor-mark" transform="translate(658 324)">
              <path class="pump-case" d="M-18 8V-9Q-18-15 0-15Q18-15 18-9V8Q18 14 0 14Q-18 14-18 8Z"/>
              <ellipse class="pump-head" cy="-8" rx="14" ry="5"/>
              <path class="rail" d="M-11 6H11M-2-15V-21H17"/>
            </g>
            <path class="label-leader" d="M201 144V149M879 144V149"/>
            <path class="label-leader label--preheat" d="M252 215V220"/>
            <path class="label-leader label--evaporator" d="M248 270V275"/>
            <path class="label-leader label--condenser" d="M832 270V275"/>
            <text class="component-label component-label--secondary" x="201" y="140" text-anchor="middle" data-label="Frischluftfilter"></text>
            <text class="component-label component-label--secondary" x="879" y="140" text-anchor="middle" data-label="Abluftfilter"></text>
            <text class="component-label component-label--secondary label--preheat" x="252" y="233" text-anchor="middle" data-label="Vorwärmung"></text>
            <text class="component-label component-label--secondary label--evaporator" x="248" y="266" text-anchor="middle" data-label="Verdampfer"></text>
            <text class="component-label component-label--secondary label--condenser" x="832" y="266" text-anchor="middle" data-label="Verflüssiger"></text>
            <text class="component-label heat-stamp" x="540" y="305" text-anchor="middle" data-label="Wärmetauscher"></text>
            <path class="reading-leader" d="M355 87V144M725 87V144M540 87V120M658 349V365"/>
            <circle class="leader-end" cx="355" cy="144" r="2.2"/>
            <circle class="leader-end" cx="725" cy="144" r="2.2"/>
            <circle class="leader-end" cx="540" cy="120" r="2.2"/>
            <g class="component-probe probe--preheat">
              <path class="probe-wide" d="M174 87V92H248L273 117V173"/>
              <path class="probe-medium" d="M131 91H244L273 117V173"/>
              <circle cx="273" cy="173" r="4"/>
            </g>
            <g class="component-probe probe--evaporator">
              <path d="M248 321V365"/>
              <circle cx="248" cy="321" r="4"/>
            </g>
            <g class="component-probe probe--condenser">
              <path class="probe-wide" d="M832 321V365"/>
              <path class="probe-medium" d="M832 321V346L852 365H891"/>
              <circle cx="832" cy="321" r="4"/>
            </g>
            ${AIR_PROBES.map(({ position, x }) => `
              <g class="component-probe air-probe probe--${position}">
                <path d="M${x} 276V298"/>
                <circle cx="${x}" cy="300" r="4.2"/>
              </g>`).join("")}
          </svg>
        </div>
        ${TEMPERATURES.slice(2).map(controls).join("")}
        ${AIR_PROBES.map((field) => controls({ ...field, optional: true })).join("")}
        ${COMPONENTS.slice(1).map((field) => controls({ ...field, optional: true })).join("")}
        ${controls(DRIVES[2])}
      </div>
      </div>
    </ha-card>`;

  function resolveBindings(registry, { deviceId, overrides }) {
    const devices = new Map();
    for (const entity of Object.values(registry ?? {})) {
      if (entity.platform !== DOMAIN || !entity.device_id) continue;
      const role = ROLES.get(entity.translation_key);
      if (!role) continue;
      const domain = role === "connection" || role === "bypass_status" ? "binary_sensor" : "sensor";
      if (!entity.entity_id.startsWith(`${domain}.`)) continue;
      if (!devices.has(entity.device_id)) devices.set(entity.device_id, {});
      devices.get(entity.device_id)[role] = entity.entity_id;
    }
    for (const [id, entities] of devices) {
      if (!GATEWAY_ROLES.some((key) => entities[key])) devices.delete(id);
    }
    const detected = devices.get(deviceId ?? (devices.size === 1 ? devices.keys().next().value : undefined));
    return {
      detected,
      entities: { ...detected, ...overrides },
      missingDevice: !detected && !Object.keys(overrides).length
        ? !deviceId && devices.size > 1 ? "Bitte PROXON-Zentralgerät auswählen" : "Kein PROXON-Zentralgerät gefunden"
        : undefined,
    };
  }

  function receiverState(states, bindings, now, maximumAge) {
    const { entities, detected, missingDevice } = bindings;
    if (missingDevice) return { status: missingDevice };
    if (entities.connection) {
      const connection = states[entities.connection]?.state;
      if (connection === "off") return { status: "Verbindung getrennt" };
      if (connection !== "on") return { status: "Verbindung unbekannt" };
    }
    if (!entities.last_update && detected) {
      // PROXON's enabled measurement entities already expire per data point.
      const available = FIELDS.some(({ key }) => {
        const state = states[entities[key]];
        return key === "bypass_status"
          ? state?.state === "on" || state?.state === "off"
          : numericState(state) !== null;
      });
      return available ? { status: "Messwerte verfügbar", fresh: true } : { status: "Keine Daten" };
    }
    const receipt = states[entities.last_update]?.state;
    const received = /^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/.test(receipt ?? "")
      ? Date.parse(receipt)
      : NaN;
    if (!Number.isFinite(received) || received > now) return { status: "Empfangszeit fehlt" };
    const expires = received + maximumAge;
    if (expires <= now) return { status: "Daten veraltet" };
    return { status: "Empfang aktiv", fresh: true, expires };
  }

  function numericState(entity) {
    const value = entity?.state;
    if (typeof value !== "string" || !value.trim()) return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  class ProxonAirflowCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" }).innerHTML = TEMPLATE;
      this.heading = this.shadowRoot.querySelector("h2");
      this.receiver = this.shadowRoot.querySelector(".receiver");
      this.receiver.addEventListener("click", () => this.openDetails("connection"));
      this.diagram = this.shadowRoot.querySelector(".diagram");
      this.fields = new Map();
      const optionalComponents = new Map(OPTIONAL_READINGS.map(({ key, position }) => [
        key, this.shadowRoot.querySelector(`.readout--${position}`),
      ]));
      const optionalDetails = new Set(DRIVES.flatMap(({ details }) => details.map(({ key }) => key)));
      for (const { key, name, rawKey } of FIELDS) {
        const field = this.bindReading(key);
        const { button } = field;
        Object.assign(field, {
          name, rawKey,
          status: button.querySelector(".metric-status"),
          detailName: optionalDetails.has(key) ? button.querySelector(".detail-name") : null,
          optionalControl: optionalComponents.get(key) ?? (optionalDetails.has(key) ? button : null),
        });
        this.fields.set(key, field);
      }
      this.compressor = this.shadowRoot.querySelector(".compressor-mark");
      this.bypass = this.shadowRoot.querySelector(".bypass-mark");
      this.airPaths = {
        supply_rpm: this.shadowRoot.querySelectorAll(".line--supply"),
        extract_rpm: this.shadowRoot.querySelectorAll(".line--extract"),
      };
    }

    static getConfigForm() {
      const language = document.documentElement.lang || navigator.language;
      return {
        schema: [
          {
            name: "device_id",
            selector: { device: { filter: [
              { integration: DOMAIN, model: "PROXON (HESP)" },
              { integration: DOMAIN, model: "PROXON P2 (HESP)" },
            ] } },
          },
          { name: "name", selector: { text: {} } },
        ],
        computeLabel: (field) => field.name === "device_id" ? translate("PROXON-Zentralgerät", language) : undefined,
        computeHelper: (field) => field.name === "device_id"
          ? translate("Bei einer einzelnen Anlage erfolgt die Auswahl automatisch.", language)
          : undefined,
      };
    }

    bindReading(key) {
      const button = this.shadowRoot.querySelector(`[data-entity="${key}"]`);
      button.addEventListener("click", () => this.openDetails(key));
      return { button, value: button.querySelector(".metric-value") };
    }

    openDetails(key) {
      const entityId = this.fields.get(key)?.entityId ?? this.bindings?.entities[key];
      if (!this.ha?.states[entityId]) return;
      this.dispatchEvent(new CustomEvent("hass-more-info", {
        detail: { entityId },
        bubbles: true,
        composed: true,
      }));
    }

    setConfig(config) {
      const maximumAge = config.max_age_seconds ?? PROXON_MAX_AGE_SECONDS;
      if (typeof maximumAge !== "number" || !Number.isFinite(maximumAge) || maximumAge < 1
        || maximumAge > PROXON_MAX_AGE_SECONDS) {
        throw new Error("max_age_seconds must be between 1 and 30");
      }
      if (config.device_id != null && (typeof config.device_id !== "string" || !config.device_id.trim())) {
        throw new Error("Invalid PROXON device_id");
      }
      const overrides = {};
      for (const key of KEYS) {
        const id = config.entities?.[key];
        if (id === undefined) continue;
        if (id !== null && (typeof id !== "string" || !/^[a-z0-9_]+\.[a-z0-9_]+$/.test(id))) {
          throw new Error(`Invalid entity ID for ${key}`);
        }
        overrides[key] = id;
      }
      this.config = {
        name: typeof config.name === "string" && config.name.trim() ? config.name : undefined,
        deviceId: config.device_id,
        overrides,
        maximumAge: maximumAge * SECOND,
      };
      this.bindings = undefined;
      this.heading.textContent = this.config.name ?? this.text(TITLE);
      this.render();
    }

    text(label) {
      return translate(label, this.ha?.language ?? "de");
    }

    set hass(hass) {
      this.ha = hass;
      if (this.language !== hass.language) {
        this.language = hass.language;
        this.heading.textContent = this.config?.name ?? this.text(TITLE);
        for (const element of this.shadowRoot.querySelectorAll("[data-label]")) {
          element.textContent = this.text(element.dataset.label);
        }
        for (const element of this.shadowRoot.querySelectorAll("[data-aria-label]")) {
          element.setAttribute("aria-label", this.text(element.dataset.ariaLabel));
        }
        this.receiver.title = this.text("Gateway-Details öffnen");
      }
      this.render();
    }

    connectedCallback() {
      this.render();
    }

    disconnectedCallback() {
      clearTimeout(this.timer);
      this.timer = undefined;
    }

    getCardSize() {
      return 5;
    }

    getGridOptions() {
      return { columns: 12, rows: "auto" };
    }

    render() {
      if (!this.config || !this.ha || !this.isConnected) return;
      const { states, entities: registry } = this.ha;
      if (!this.bindings || this.registry !== registry) {
        this.registry = registry;
        this.bindings = resolveBindings(registry, this.config);
      }
      const now = Date.now();
      const receiver = receiverState(states, this.bindings, now, this.config.maximumAge);
      this.renderReadings(states, this.bindings.entities, receiver, receiver.fresh === true);
      clearTimeout(this.timer);
      this.timer = receiver.expires === undefined ? undefined : setTimeout(() => this.render(), receiver.expires - now);
    }

    renderReadings(states, entities, receiver, fresh) {
      this.receiver.textContent = this.text(receiver.status);
      this.receiver.disabled = !states[entities.connection];

      // PROXON marks each source unavailable when its own reading expires.
      // HA's last_updated can stay unchanged even as a stable value is received.
      this.receiver.dataset.state = fresh ? "fresh" : "unknown";
      this.diagram.dataset.receipt = fresh ? "fresh" : "unavailable";
      for (const [key, field] of this.fields) {
        const { button, value, status, optionalControl, name, rawKey, detailName } = field;
        const entityId = entities[key];
        const rawEntityId = entities[rawKey];
        const source = states[entityId];
        const isBypass = key === "bypass_status";
        const isPercent = key.endsWith("_percent");
        const isDrive = key.endsWith("_rpm");
        if (optionalControl) optionalControl.hidden = !entityId && !rawEntityId;
        const reading = fresh && !isBypass ? numericState(source) : null;
        const known = reading !== null && (!isDrive || reading >= 0)
          && (!isPercent || (reading >= 0 && reading <= 100));
        const rawReading = fresh && rawEntityId ? numericState(states[rawEntityId]) : null;
        const rawKnown = rawReading !== null && rawReading >= 0 && rawReading <= 10000;
        const showRaw = rawEntityId && (!entityId || (!known && rawKnown));
        field.entityId = showRaw ? rawEntityId : entityId;
        if (detailName) detailName.textContent = this.text(showRaw ? "Stellwert (Rohwert)" : name);
        const bypassKnown = isBypass && fresh && (source?.state === "on" || source?.state === "off");
        const state = !(known || (showRaw && rawKnown)) ? "unknown" : isDrive && reading > 0 ? "running" : "stopped";
        button.disabled = !states[field.entityId];
        button.dataset.state = bypassKnown ? source.state : state;
        if (showRaw && rawKnown) {
          value.textContent = new Intl.NumberFormat(this.ha.language || "de", { maximumFractionDigits: 1 }).format(rawReading);
        } else {
          value.textContent = bypassKnown ? this.text(source.state === "on" ? "Ein" : "Aus")
            : known ? this.format(source, reading, isDrive, isPercent) : "–";
        }
        if (status) {
          status.textContent = this.text(known || bypassKnown
            ? (isDrive ? (state === "running" ? "Läuft" : "Stillstand") : "")
            : fresh ? "Keine Daten" : receiver.status);
          status.hidden = !status.textContent;
        }
        if (key === "compressor_rpm") this.compressor.dataset.state = state;
        if (isBypass) {
          const bypass = !bypassKnown ? "unknown" : source.state === "on" ? "active" : "inactive";
          this.diagram.dataset.bypass = bypass;
          this.bypass.dataset.state = bypass;
        }
        for (const path of this.airPaths[key] ?? []) path.dataset.state = state;
      }
    }

    format(source, reading, isDrive, isPercent) {
      if (typeof this.ha.formatEntityState === "function") return this.ha.formatEntityState(source);
      const language = this.ha.language || "de";
      const number = new Intl.NumberFormat(language, { maximumFractionDigits: isDrive ? 0 : 1 }).format(reading);
      const unit = source.attributes?.unit_of_measurement || (isDrive ? this.text("U/min") : isPercent ? "%" : "°C");
      return `${number} ${unit}`;
    }
  }

  if (!customElements.get(TAG)) customElements.define(TAG, ProxonAirflowCard);

  const cards = window.customCards ??= [];
  if (!cards.some(({ type }) => type === TAG)) {
    const language = document.documentElement.lang || navigator.language;
    cards.push({
      type: TAG,
      name: translate("PROXON – Luftstrom", language),
      description: translate("Luftwege und Messwerte des PROXON-Zentralgeräts", language),
      preview: true,
    });
  }
})();
