(() => {
  const TAG = "proxon-airflow-card";
  const DOMAIN = "proxon_hesp";
  const TITLE = "Luftstrom im Zentralgerät";
  const TEMPERATURES = [
    { key: "outside_temperature", name: "Frischluft", position: "outside" },
    { key: "extract_temperature", name: "Abluft", position: "extract" },
    { key: "exhaust_temperature", name: "Fortluft", position: "exhaust" },
    { key: "supply_temperature", name: "Zuluft", position: "supply" },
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
  const COILS = [
    { key: "evaporator_temperature", name: "Verdampfer", position: "evaporator",
      inlet: "temperature_before_evaporator", fan: "extract_rpm" },
    { key: "condenser_temperature", name: "Verflüssiger", position: "condenser",
      inlet: "temperature_before_condenser", fan: "supply_rpm" },
  ];
  const COMPONENTS = [
    { key: "preheat_outlet_temperature", name: "Nach Vorwärme", position: "preheat" },
    ...COILS,
  ];
  const AIR_PROBES = [
    { key: "temperature_before_evaporator", name: "Vor Verdampfer", position: "before-evaporator", x: 341 },
    { key: "temperature_before_condenser", name: "Vor Verflüssiger", position: "before-condenser", x: 739 },
  ];
  const BYPASS = { key: "bypass_status", name: "Bypass", position: "bypass" };
  const SWITCH_STATES = [
    { key: "bde_green_led", name: "BDE-LED" },
    { key: "compressor_running", name: "Verdichter" },
    { key: "defrost_valve", name: "Abtauventil" },
    { key: "heat_cool_valve", name: "Umschaltventil" },
  ];
  const BINARY_KEYS = new Set(["connection", "bypass_status", ...SWITCH_STATES.map(({ key }) => key)]);
  const PANEL = [
    ["mode", "select", "Betriebsart", "tune-variant"],
    ["target", "number", "Solltemperatur", "thermostat"],
    ["eco_level", "select", "Eco-Stufe", "fan"],
    ["boost", "switch", "Intensivlüftung", "fan-plus"],
    ["duration", "number", "Intensivdauer", "timer-outline"],
    ["ptc", "switch", "Wärmeelemente", "radiator"],
    ["cooling", "switch", "Aktive Kühlung", "snowflake"],
  ];
  const MODES = { comfort: "Komfort", eco_winter: "Eco Winter", eco_summer: "Eco Sommer", stove: "Ofen", off: "Aus" };
  const MENUS = {
    comfort: ["target", "boost", "duration", "ptc", "cooling"],
    eco_winter: ["target", "eco_level", "ptc"],
    eco_summer: ["target", "eco_level", "cooling"],
    stove: ["target", "ptc"],
    off: [],
  };
  const BASELINES = { duration: "read_bde_boost_preset", ptc: "read_bde_permissions", cooling: "read_bde_permissions" };
  const panelButtons = rows => rows.map(([key, , label, icon]) => `
    <button type="button" data-panel="${key}" hidden disabled>
      <ha-icon icon="mdi:${icon}" aria-hidden="true"></ha-icon>
      <div><small data-label="${label}"></small><b></b></div>
      <ha-icon class="read-only" icon="mdi:lock-outline" aria-hidden="true" hidden></ha-icon>
    </button>`).join("");
  const PRIMARY = [...TEMPERATURES, ...DRIVES, BYPASS];
  const OPTIONAL_READINGS = [...COMPONENTS, ...AIR_PROBES];
  const COMPRESSOR_DETAILS = DRIVES[2].details;
  // An inclusive whole-pixel cutoff keeps fractional widths in sync with WebKit.
  const WIDE_DIAGRAM_MIN = 731;
  const FIELDS = [...PRIMARY, ...OPTIONAL_READINGS, ...DRIVES.flatMap(({ details }) => details)];
  const KEYS = [
    "connection", "last_update", "controller_fan_level", "filter_days",
    ...SWITCH_STATES.map(({ key }) => key),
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
    ["controller_fan_level", "controller_fan_level"],
    ["fan_supply_control_percent", "supply_control_percent"],
    ["fan_extract_control_percent", "extract_control_percent"],
    ["compressor_rpm", "compressor_rpm"],
    ["compressor_command_percent", "compressor_command_percent"],
    ["bypass_status", "bypass_status"],
    ["filter_days", "filter_days"],
    ["operating_mode", "operating_mode"],
    ["bde_command_status", "command_status"],
    ...PANEL.map(([key]) => [`bde_control_${key}`, `control_${key}`]),
    ...SWITCH_STATES.map(({ key }) => [key, key]),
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
    "Weitere Messwerte": "More readings",
    "Nach Vorwärme": "After preheater",
    "Vor Verdampfer": "Before evaporator",
    "Vor Verflüssiger": "Before condenser",
    "Verdampfer": "Evaporator",
    "Verflüssiger": "Condenser",
    "Frischluftfilter": "Fresh air filter",
    "Abluftfilter": "Extract air filter",
    "Filterwechsel fällig": "Filter replacement due",
    "Vorwärmung": "Preheater",
    "Wärmetauscher": "Heat exchanger",
    "Frischluft zur Zuluft, Abluft zur Fortluft": "Fresh air to supply air, extract air to exhaust air",
    "Zentralgerät mit Filtern, Ventilatoren, Wärmetauscher, Sommerbypass und Verdichter":
      "Central unit with filters, fans, heat exchanger, summer bypass and compressor",
    "Gateway-Details öffnen": "Open gateway details",
    "Verbindung getrennt": "Disconnected",
    "HA getrennt": "HA disconnected",
    "Verbindung unbekannt": "Connection unknown",
    "Empfangszeit fehlt": "No receipt timestamp",
    "Daten veraltet": "Data is stale",
    "Empfang aktiv": "Reception active",
    "Schaltzustände anzeigen": "Show switching states",
    "Bedienung ausblenden": "Hide controls",
    "Betriebsart": "Operating mode",
    "Solltemperatur": "Room setpoint",
    "Eco-Stufe": "Eco level",
    "Intensivlüftung": "Boost ventilation",
    "Intensivdauer": "Boost duration",
    "Wärmeelemente": "Heating elements",
    "Aktive Kühlung": "Active cooling",
    "Weitere Einstellungen": "More settings",
    "Freigegeben": "Allowed",
    "Gesperrt": "Blocked",
    "Nur Anzeige": "Read only",
    "BDE-Auftrag": "Panel request",
    "Voraussetzungen werden geprüft …": "Checking prerequisites …",
    "Bestätigung steht aus …": "Awaiting confirmation …",
    "Abgebrochen. Kein Stellbefehl gesendet.": "Aborted. No change was sent.",
    "Auftrag abgelehnt.": "Request declined.",
    "Wirkung unklar. Bitte am BDE prüfen.": "Outcome uncertain. Check the panel.",
    "Auslesen": "Read from panel",
    "Wird gelesen …": "Reading …",
    "Wert konnte nicht gelesen werden.": "Could not read the value.",
    "Nicht verfügbar": "Unavailable",
    "Komfort": "Comfort", "Eco Winter": "Eco winter", "Eco Sommer": "Eco summer", "Ofen": "Stove",
    "Schaltzustände": "Switching states",
    "BDE-LED": "BDE LED",
    "Abtauventil": "Defrost valve",
    "Umschaltventil": "Reversing valve",
    "Abgeleitet": "Inferred",
    "Messwerte verfügbar": "Readings available",
    "Keine Daten": "No data",
    "Wärmer als Abluft": "Warmer than extract air",
    "Kühler als Abluft": "Cooler than extract air",
    "Ähnlich wie Abluft": "Close to extract air",
    "Vergleich fehlt": "No comparison",
    "Wärmer als Luft davor": "Warmer than entering air",
    "Kühler als Luft davor": "Cooler than entering air",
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
  const TEMPERATURE_NEUTRAL_BAND_C = 1;
  const OUTLET_STATUS = {
    warm: "Wärmer als Abluft",
    cool: "Kühler als Abluft",
    balanced: "Ähnlich wie Abluft",
    unknown: "Vergleich fehlt",
  };
  const COIL_STATUS = {
    warm: "Wärmer als Luft davor",
    cool: "Kühler als Luft davor",
  };

  const detailControls = (details) => details.map(({ key }) =>
    `<button type="button" class="detail" data-entity="${key}" hidden>
      <span class="detail-name"></span><span class="metric-value"></span>
    </button>`).join("");

  const controls = ({ key, name, position, details = [], optional = false }) => `
    <div class="readout readout--${position}${optional ? " component-reading" : ""}"${details.length ? ` role="group" data-aria-label="${name}"` : ""}${optional ? " hidden" : ""}>
      <button type="button" class="reading" data-entity="${key}" disabled>
        <span class="metric-name" data-label="${name}"></span>
        <span class="metric-value">–</span>
        <span class="metric-status"></span>
      </button>
      ${detailControls(details)}
    </div>`;

  const PORTS = ".readout--outside, .readout--extract, .readout--exhaust, .readout--supply";
  const INLINE_PROBES = AIR_PROBES.map(({ position }) => `.readout--${position}`).join(", ");
  const ROUTES = [
    ["supply", "M43 184H374C436 184 455 198 495 219L589 270C631 293 646 300 702 300H1037"],
    ["extract", "M1037 184H706C645 184 627 198 586 220L495 269C451 292 436 300 378 300H43"],
  ];

  const TERMINALS = {
    supply: [
      { port: "outside", x: 106, y: 184, direction: 1 },
      { port: "supply", x: 974, y: 300, direction: 1 },
    ],
    extract: [
      { port: "extract", x: 974, y: 184, direction: -1 },
      { port: "exhaust", x: 106, y: 300, direction: -1 },
    ],
  };

  const duct = ([circuit, path]) => `
    <g class="duct line--${circuit}">
      <path class="duct-edge" d="${path}"/>
      <path class="duct-bed" d="${path}"/>
      <path class="duct-flow" d="${path}"/>
    </g>`;

  const terminals = Object.entries(TERMINALS).map(([circuit, ports]) =>
    ports.map(({ port, x, y, direction }) => `
      <g class="terminal terminal--${port} line--${circuit}" transform="translate(${x} ${y}) scale(${direction} 1)">
        <path class="terminal-fill" d="M-18-10H-5V-18L17 0-5 18V10H-18Z" mask="url(#terminal-joint)"/>
        <path class="terminal-edge" d="M-12-11H-5V-18L17 0-5 18V11H-12"/>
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
    </g>`;

  const filter = (x, badgeX) => `
    <g class="filter-mark" transform="translate(${x} 150)">
      <rect class="filter-frame" width="20" height="68" rx="3"/>
      <path class="filter-pleats" d="M4 4L16 10 4 16 16 22 4 28 16 34 4 40 16 46 4 52 16 58 4 64"/>
      <path class="rail" d="M2 3V65M18 3V65"/>
      <g class="filter-alert" transform="translate(${badgeX} 7)">
        <circle r="13"/>
        <path d="M0-6V1m0 4v.5"/>
      </g>
    </g>`;

  const coil = (x, y, role) => `
    <g class="coil${role ? ` coil--${role}` : ""}" transform="translate(${x} ${y})">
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
        --warm-outlet-air: #ff686b;
        --extract-air: #ffcc56;
        --cool-outlet-air: #55b6ff;
        --balanced-air: #a7bbc4;
        --unknown-air: #748895;
        --filter-accent: #ebb658;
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
        box-sizing: border-box; flex: 1 1 150px; min-width: 0; min-height: 58px; cursor: pointer;
        color: var(--ink); background: var(--well); border: 1px solid var(--line); border-radius: 12px;
        padding: 9px 12px;
      }
      .panel ha-icon { color: var(--primary-color, #4684b3); --mdc-icon-size: 21px; flex: none; }
      .panel small, .panel b { display: block; overflow-wrap: anywhere; }
      .panel small { color: var(--muted); font-size: .76rem; }
      .panel b { margin-top: 2px; font-size: .95rem; font-weight: 620; font-variant-numeric: tabular-nums; }
      .panel button:disabled { cursor: default; color: var(--muted); }
      .panel button:disabled ha-icon { color: inherit; }
      .panel button:disabled::after { display: none; }
      .panel .read-only { margin-inline-start: auto; --mdc-icon-size: 16px; }
      .panel button:enabled:hover { background: var(--tint); }
      .panel :focus-visible { outline: 2px solid var(--primary-color, #4684b3); outline-offset: -2px; }
      @container (width < 490px) {
        .panel button { flex-basis: 124px; padding: 8px; gap: 6px; }
        .panel ha-icon { --mdc-icon-size: 18px; }
      }
      .panel [role="status"] { font-size: .86rem; color: var(--error-color, #c73a43); }
      .panel .command:not(:empty) {
        margin-bottom: 8px; padding: 9px 12px; border-radius: 10px; background: var(--well);
      }
      .panel .command[data-busy="true"] { background: var(--tint); color: var(--ink); }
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
      .switch-states {
        display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr);
        margin: 6px 0 -10px; gap: 2px;
      }
      .switch-states:has(+ .filter-notice:not([hidden])) { margin-bottom: 0; }
      .switch-state {
        position: relative; display: flex; align-items: center; justify-content: center;
        gap: 7px; padding: 4px 6px; min-width: 0; min-height: 44px;
        border: 0; border-radius: 8px; background: none; font: inherit;
        font-size: .82rem; color: var(--muted); cursor: pointer;
      }
      .switch-state::before {
        content: ""; flex: none; width: 7px; height: 7px; box-sizing: border-box;
        border: 1px solid currentColor; border-radius: 50%;
      }
      .switch-state[data-state="on"]::before { background: var(--outside-air); border-color: var(--outside-air); }
      .switch-state[data-state="off"]::before { background: currentColor; opacity: .65; }
      .switch-state .metric-value { font-size: .86rem; font-weight: 650; color: var(--ink); }
      .switch-state:disabled { cursor: default; opacity: 1; }
      .switch-state:enabled:hover { background: var(--tint); }
      .switch-state:focus-visible { outline: 2px solid var(--primary-color, #4288b2); outline-offset: -2px; }
      @container (width < 700px) {
        .switch-states { grid-auto-flow: row; grid-template-columns: repeat(2, minmax(0, 1fr));
          border-top: 1px solid var(--line); margin-top: 10px; }
        .switch-state { justify-content: flex-start; font-size: .8rem; gap: 5px; padding-inline: 5px; }
        .switch-state .metric-value { margin-inline-start: auto; }
      }
      @container (width < 350px) {
        .switch-state { display: grid; grid-template-columns: auto 1fr; gap: 2px 6px; text-align: start; }
        .switch-state .metric-value { grid-column: 2; margin: 0; }
      }
      .diagram {
        --supply-outlet: var(--unknown-air);
        --exhaust-outlet: var(--unknown-air);
        --supply-probe-air: var(--supply-outlet);
        --exhaust-probe-air: var(--exhaust-outlet);
        --top-space: 12px;
        --bottom-space: 14px;
        --plot-height: calc(100% - var(--top-space) - var(--bottom-space));
        --core-top: .05;
        --inlet-top: .4038;
        --outlet-top: .6269;
        --probe-top: .581;
        --lower-readout-top: .757;
        --upper-readout-bottom: .783;
        --coil-warm: #ff8587;
        --coil-cool: #68bfff;
        --preheat-wiring: #ee947f;
        --filter-due: var(--filter-accent);
        --filter-alert-ink: #321e09;
        position: relative; isolation: isolate; aspect-ratio: 1080 / 416;
        box-sizing: content-box; padding-block: var(--top-space) var(--bottom-space);
        border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px);
        background: var(--well);
      }
      .diagram[data-theme="light"] {
        --outside-air: #20b47a;
        --warm-outlet-air: #ed6469;
        --extract-air: #e8aa2a;
        --cool-outlet-air: #36a0e3;
        --balanced-air: #89a6b5;
        --unknown-air: #a1b3be;
        --machine-wall: #d7e5ed;
        --machine-interior: #f5f9fb;
        --machine-chamber: #e8f0f5;
        --machine-metal: #d0e0e9;
        --machine-inset: #c3d6e1;
        --machine-edge: #99afbd;
        --machine-line: #b7cbd6;
        --machine-detail: #688595;
        --machine-ink: #304d5e;
        --fin-light: #f8fcff;
        --fin-dark: #6f899b;
        --duct-edge-color: #9eb4bf;
        --duct-highlight: #52778a;
        --duct-idle-mix: #dce7ed;
        --duct-unknown: #adbfc9;
        --outside-tail: #188a62;
        --extract-tail: #c28a1c;
        --coil-tube: #526977;
        --coil-warm: #be393e;
        --coil-cool: #146ba5;
        --preheat-wiring: #ab4133;
        --filter-due: #965312;
        --filter-alert-ink: #fff;
      }
      .diagram[data-supply-tone="warm"] { --supply-outlet: var(--warm-outlet-air); }
      .diagram[data-supply-tone="cool"] { --supply-outlet: var(--cool-outlet-air); }
      .diagram[data-supply-tone="balanced"] { --supply-outlet: var(--balanced-air); }
      .diagram[data-exhaust-tone="warm"] { --exhaust-outlet: var(--warm-outlet-air); }
      .diagram[data-exhaust-tone="cool"] { --exhaust-outlet: var(--cool-outlet-air); }
      .diagram[data-exhaust-tone="balanced"] { --exhaust-outlet: var(--balanced-air); }
      .diagram:has(.duct.line--supply[data-state="stopped"]) {
        --supply-probe-air: color-mix(in srgb, var(--supply-outlet) 44%, var(--duct-edge-color, #22303a));
      }
      .diagram:has(.duct.line--extract[data-state="stopped"]) {
        --exhaust-probe-air: color-mix(in srgb, var(--exhaust-outlet) 44%, var(--duct-edge-color, #22303a));
      }
      .diagram:has(.duct.line--supply[data-state="unknown"]) { --supply-probe-air: var(--duct-unknown, #526571); }
      .diagram:has(.duct.line--extract[data-state="unknown"]) { --exhaust-probe-air: var(--duct-unknown, #526571); }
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
        border-radius: 9px;
        --port-fill: color-mix(in srgb, var(--accent) 9%, var(--surface));
        --port-edge: color-mix(in srgb, var(--accent) 37%, var(--surface));
      }
      :is(${PORTS}) .reading {
        min-height: 62px; padding: 8px 9px 8px 10px; border-radius: inherit;
        border: 1px solid var(--port-edge);
        background: var(--port-fill);
      }
      :is(${PORTS}) .reading:not(:disabled):hover { background: color-mix(in srgb, var(--accent) 7%, var(--port-fill)); }
      :is(${PORTS}) .metric-name::before { display: none; }
      :is(.readout--extract, .readout--supply) .reading { text-align: end; justify-items: end; }
      .readout--outside { --accent: var(--outside-air); }
      .readout--extract { --accent: var(--extract-air); }
      .readout--exhaust { --accent: var(--exhaust-outlet); }
      .readout--supply { --accent: var(--supply-outlet); }
      .readout--supply-fan { --accent: var(--outside-air); left: 36.3%; }
      .readout--extract-fan { --accent: var(--extract-air); left: 63.7%; }
      .readout--bypass { left: 50%; }
      .readout--bypass .reading[data-state="on"] { --accent: var(--outside-air); }
      .readout--compressor { left: 58.7%; }
      .readout--compressor .reading[data-state="running"] { --accent: var(--coil-warm); }
      .readout--preheat { --accent: var(--outside-air); left: 22.9%; }
      .readout--evaporator { left: 28.4%; }
      .readout--condenser { left: 71.6%; }
      .readout--before-evaporator { left: 35.26%; }
      .readout--before-condenser { left: 64.74%; }
      :is(.readout--before-evaporator, .probe--before-evaporator) { --probe-air: var(--exhaust-probe-air); }
      :is(.readout--before-condenser, .probe--before-condenser) { --probe-air: var(--supply-probe-air); }
      :is(.readout--supply-fan, .readout--extract-fan, .readout--bypass, .readout--preheat) {
        bottom: calc(var(--bottom-space) + var(--upper-readout-bottom) * var(--plot-height));
      }
      :is(.readout--evaporator, .readout--compressor, .readout--condenser) {
        top: calc(var(--top-space) + var(--lower-readout-top) * var(--plot-height));
      }
      :is(.readout--supply-fan, .readout--extract-fan, .readout--bypass, .readout--compressor,
        .readout--preheat, .readout--evaporator, .readout--condenser) { translate: -50% 0; }
      .readout:not(:is(${PORTS})) {
        border: 1px solid var(--line);
        border-radius: 8px;
        background: var(--surface);
      }
      .readout:not(:is(${PORTS})) .reading { border-radius: inherit; }
      :is(${INLINE_PROBES}) {
        --accent: var(--probe-air);
        translate: -50% -100%;
        top: calc(var(--top-space) + var(--probe-top) * var(--plot-height));
      }
      :is(${INLINE_PROBES}) .reading {
        align-content: center;
        gap: 2px;
        min-height: 39px;
        padding: 3px 6px;
      }
      :is(${INLINE_PROBES}) .metric-name { color: var(--muted); font-size: .66rem; }
      :is(${INLINE_PROBES}) .metric-value { font-size: .91rem; }
      :is(${INLINE_PROBES}) .metric-status {
        position: absolute; clip-path: inset(50%);
        width: 1px; height: 1px; overflow: hidden;
      }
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
        font-size: clamp(1.05rem, 2.1cqw, 1.5rem);
      }
      .component-reading .metric-value { font-size: clamp(.85rem, 1.55cqw, 1.05rem); font-weight: 660; }
      .metric-status, .detail-name { color: var(--muted); font-size: .68rem; line-height: 1.1; }
      .detail .metric-value { font-size: .72rem; font-weight: 640; }
      .reading[data-state="running"] .metric-status { display: none; }
      .readout--compressor .reading[data-state="running"] .metric-status { display: initial; }
      .diagram[data-receipt="unavailable"] .metric-status { display: none; }
      .filter-notice {
        display: flex; align-items: center; gap: 7px; width: fit-content; min-height: 44px;
        margin-top: 8px; padding: 5px 10px; border-radius: 8px;
        border: 1px solid color-mix(in srgb, var(--filter-accent) 48%, var(--line));
        background: color-mix(in srgb, var(--filter-accent) 13%, var(--surface));
        color: var(--ink); font: inherit; font-size: .82rem; font-weight: 620; cursor: pointer;
      }
      .filter-notice:hover { background: color-mix(in srgb, var(--filter-accent) 25%, var(--surface)); }
      .filter-notice:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
      .filter-notice svg { width: 18px; height: 18px; flex: none; }
      .diagnostics { grid-area: diagnostics; min-width: 0; }
      .diagnostic-readings h3 { display: none; }
      .diagnostics[data-layout="wide"], .diagnostics[data-layout="wide"] .diagnostic-readings { display: contents; }
      .diagnostics[data-layout="wide"] > summary { display: none; }
      .diagnostics > summary {
        display: flex; align-items: center; justify-content: space-between; gap: 8px;
        min-height: 44px; padding-inline: 10px; box-sizing: border-box;
        border: 1px solid var(--line); border-radius: 8px;
        background: var(--surface); color: var(--ink); cursor: pointer;
        font-size: .8rem; font-weight: 600; list-style: none;
      }
      .diagnostics > summary::-webkit-details-marker { display: none; }
      .diagnostics > summary::after {
        content: ""; flex: none; width: 6px; height: 6px; margin-inline-end: 2px;
        border-inline-end: 1.5px solid var(--muted); border-block-end: 1.5px solid var(--muted);
        transform: rotate(45deg);
      }
      .diagnostics[open] > summary::after { transform: rotate(225deg); }
      .diagnostics > summary:hover { background: var(--tint); }
      .diagnostics > summary:focus-visible { outline: 2px solid var(--primary-color, #4288b2); outline-offset: -2px; }
      .case-wall { fill: var(--machine-wall, #354653); stroke: var(--machine-edge, #738592); stroke-width: 1.5; }
      .case-interior { fill: var(--machine-interior, #27343e); stroke: var(--machine-line, #1e2b34); stroke-width: 1.5; }
      .case-bay { fill: var(--machine-chamber, #232f39); }
      .rail { fill: none; stroke: var(--machine-detail, #778a98); stroke-width: 1; opacity: .46; }
      .fastener { fill: var(--machine-detail, #9babb7); }
      .filter-frame { fill: var(--machine-metal, #314551); stroke: var(--machine-detail, #92a7b3); stroke-width: 1.25; }
      .filter-pleats { fill: none; stroke: var(--machine-detail, #c6d5dd); stroke-width: 1.55; opacity: .86; }
      .filter-alert { display: none; }
      .diagram[data-filter-state="due"] .filter-alert { display: initial; }
      .diagram[data-filter-state="due"] .filter-frame {
        fill: color-mix(in srgb, var(--filter-due) 22%, var(--machine-metal, #314551));
        stroke: var(--filter-due); stroke-width: 2.4;
      }
      .diagram[data-filter-state="due"] .filter-pleats { stroke: var(--filter-due); opacity: 1; }
      .filter-alert circle { fill: var(--filter-due); }
      .filter-alert path { stroke: var(--filter-alert-ink); stroke-width: 3; stroke-linecap: round; }
      .heat-frame { fill: var(--machine-inset, #22323d); stroke: var(--machine-edge, #8b9fab); stroke-width: 1.25; }
      .heat-box { fill: var(--machine-metal, #3e5260); stroke: var(--machine-line, #657f8e); stroke-width: 1; }
      .heat-detail { fill: url(#fins); opacity: .45; }
      .heat-stamp { fill: var(--machine-ink, #dbe5eb); paint-order: stroke; stroke: var(--machine-chamber, #2a3943); stroke-width: 2px; }
      .duct path { fill: none; stroke-linecap: round; stroke-linejoin: round; }
      .duct { --flow-gradient: url(#supply-flow); }
      .duct.line--extract { --flow-gradient: url(#extract-flow); }
      .duct-edge { stroke: var(--duct-edge-color, #22303a); stroke-width: 24; }
      .duct-bed { stroke: var(--flow-gradient); stroke-width: 20; opacity: .44; }
      .duct[data-state="running"] .duct-bed { opacity: 1; }
      .duct[data-state="unknown"] .duct-bed { stroke: var(--duct-unknown, #526571); opacity: .85; }
      .duct-flow { stroke: #f9ffff; stroke-width: 2; stroke-dasharray: 7 45; opacity: 0; }
      .duct[data-state="running"] .duct-flow {
        opacity: .55;
        animation: cross-flow calc(var(--duct-period) * var(--stage-period-factor, 1)) linear infinite;
      }
      .diagram[data-fan-stage="1"] { --stage-period-factor: 1.22; }
      .diagram[data-fan-stage="2"] { --stage-period-factor: 1.10; }
      .diagram[data-fan-stage="4"] { --stage-period-factor: .83; }
      .terminal--outside { --port-color: var(--outside-air); }
      .terminal--extract { --port-color: var(--extract-air); }
      .terminal--exhaust { --port-color: var(--exhaust-outlet); }
      .terminal--supply { --port-color: var(--supply-outlet); }
      .terminal-fill { fill: color-mix(in srgb, var(--port-color) 43%, var(--duct-idle-mix, #29394b)); }
      .terminal[data-state="running"] .terminal-fill { fill: var(--port-color); }
      .terminal[data-state="unknown"] .terminal-fill { fill: var(--duct-unknown, #526571); }
      .terminal-edge { fill: none; stroke: var(--duct-edge-color, #22303a); stroke-width: 2.4; stroke-linejoin: round; }
      .port-riser { display: none; fill: none; stroke-linecap: round; stroke-linejoin: round; }
      .diagram:has(:is(.readout--outside, .readout--supply) .reading:enabled:is(:hover, :focus-visible))
        .line--supply[data-state="running"] :is(.duct-edge, .terminal-edge),
      .diagram:has(:is(.readout--extract, .readout--exhaust) .reading:enabled:is(:hover, :focus-visible))
        .line--extract[data-state="running"] :is(.duct-edge, .terminal-edge) { stroke: var(--duct-highlight, #91a4af); }
      .port-collar { fill: var(--machine-inset, #586d79); stroke: var(--machine-detail, #879ca8); stroke-width: 1; }
      .fan-mount { fill: var(--machine-metal, #405560); stroke: var(--machine-edge, #81939d); stroke-width: 1.2; }
      .fan-ring { fill: var(--machine-interior, #263640); stroke: var(--machine-edge, #718591); stroke-width: 1.6; }
      .fan-groove { fill: none; stroke: var(--machine-line, #4e6571); stroke-width: .8; }
      .fan-blades { transform-box: fill-box; transform-origin: center; }
      .fan-blade { fill: var(--machine-detail, #a4b8c2); }
      .fan-hub { fill: var(--machine-metal, #506673); stroke: var(--machine-detail, #98adb8); stroke-width: 1; }
      .machine-fan[data-state="running"] .fan-blades { animation: fan-turn var(--fan-period) linear infinite; }
      .machine-fan.line--supply[data-state="running"] .fan-ring { stroke: var(--outside-air); }
      .machine-fan.line--extract[data-state="running"] .fan-ring { stroke: var(--extract-air); }
      .refrigerant-line { fill: none; stroke: var(--machine-detail, #91a7b3); stroke-width: 2.1; opacity: .68; }
      .diagram[data-evaporator-tone="warm"] :is(.coil--evaporator, .readout--evaporator, .probe--evaporator),
      .diagram[data-condenser-tone="warm"] :is(.coil--condenser, .readout--condenser, .probe--condenser) {
        --coil-accent: var(--coil-warm);
      }
      .diagram[data-evaporator-tone="cool"] :is(.coil--evaporator, .readout--evaporator, .probe--evaporator),
      .diagram[data-condenser-tone="cool"] :is(.coil--condenser, .readout--condenser, .probe--condenser) {
        --coil-accent: var(--coil-cool);
      }
      :is(.readout--evaporator, .readout--condenser) { --accent: var(--coil-accent, var(--muted)); }
      .coil-frame {
        fill: var(--machine-metal, #364852);
        stroke: var(--coil-accent, var(--machine-detail, #90a5b1)); stroke-width: 1.15;
      }
      .coil-fins { stroke: var(--machine-detail, #90a5b1); stroke-width: 1.35; }
      .coil-tube { fill: none; stroke: var(--coil-accent, var(--coil-tube, #c0cdd4)); stroke-width: 1.5; }
      :is(.coil--evaporator, .coil--condenser) .coil-tube { stroke-width: 2.4; }
      .coil--preheater .coil-tube { stroke: var(--preheat-wiring); stroke-width: 2.2; }
      .pump-case { fill: var(--machine-metal, #374c58); stroke: var(--machine-edge, #91a7b4); stroke-width: 1.4; }
      .pump-head { fill: var(--machine-inset, #263846); stroke: var(--machine-detail, #8dabc0); stroke-width: 1.15; }
      .pump-mount { fill: none; stroke: var(--machine-detail, #8dabc0); stroke-width: 1.25; stroke-linecap: round; }
      .compressor-mark[data-state="running"] .pump-head { fill: var(--coil-warm); }
      .compressor-mark[data-state="unknown"] .pump-head { opacity: .4; }
      .bypass-frame { fill: var(--machine-inset, #172a39); stroke: var(--machine-detail, #7c93aa); stroke-width: 1.2; }
      .bypass-indicator { fill: var(--machine-detail, #9bb1c5); }
      .bypass-mark[data-state="active"] .bypass-indicator { fill: var(--outside-air); }
      .bypass-mark[data-state="unknown"] .bypass-indicator { opacity: .4; }
      .component-label { fill: var(--machine-ink, #c9d6e4); font-size: 13px; font-weight: 590; letter-spacing: .12px; }
      .label-leader { fill: none; stroke: var(--machine-detail, #adbecf); stroke-width: 1; opacity: .6; }
      .reading-leader { fill: none; stroke: var(--muted); stroke-width: 1.2; opacity: .7; }
      .leader-end { fill: var(--muted); opacity: .7; }
      .component-probe { --probe: var(--machine-detail, #9aadb8); display: none; }
      .component-probe path { fill: none; stroke: var(--muted); stroke-width: 1.2; opacity: .72; }
      .component-probe .probe-medium { display: none; }
      .component-probe circle { fill: var(--probe); stroke: #132031; stroke-width: 1.3; }
      :is(.probe--evaporator, .probe--condenser) {
        --probe: var(--coil-accent, var(--machine-detail, #9aadb8));
      }
      .probe--preheat { --probe: var(--outside-air); }
      .air-probe { --probe: var(--probe-air); }
      .air-probe path { stroke: var(--probe); opacity: .9; }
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
      @container schematic (${WIDE_DIAGRAM_MIN}px <= width <= 1150px) {
        /* Give the detail rows more room below the unchanged SVG viewport. */
        .diagram {
          --bottom-space: 22px;
          --core-top: .04653;
          --inlet-top: .3758;
          --outlet-top: .5834;
          --probe-top: .542;
          --lower-readout-top: .7045;
          --upper-readout-bottom: .777;
          aspect-ratio: 1080 / 447;
        }
        :is(${PORTS}) { min-width: 91px; }
        /* Leave space between the two touch targets even with a two-line status. */
        :is(${PORTS}) .reading { min-height: 50px; padding: 3px 5px; gap: 2px; }
        .readout--outside, .readout--extract { translate: 0 calc(-50% - 5px); }
        .readout--exhaust, .readout--supply { translate: 0 calc(-50% + 5px); }
        .metric-name { font-size: .68rem; }
        .metric-value { font-size: .95rem; }
        :is(${PORTS}) .metric-value { font-size: 1.13rem; }
        .detail-name, .detail .metric-value { font-size: .61rem; }
        :is(.readout--evaporator, .readout--condenser) .metric-status { max-inline-size: 13cqw; }
        :is(.readout--supply-fan, .readout--extract-fan) .reading { min-height: 38px; }
        .readout--preheat { left: 19.7%; }
        .readout--condenser { left: 76%; }
        .component-probe .probe-wide { display: none; }
        .component-probe .probe-medium { display: initial; }
      }
      @container schematic (width < ${WIDE_DIAGRAM_MIN}px) {
        .diagram {
          --diagram-gap: 6px;
          aspect-ratio: auto; display: grid;
          grid-template-columns: repeat(2, minmax(0, 1fr));
          grid-template-areas:
            "outside extract"
            "device device"
            "exhaust supply"
            "supply-fan extract-fan"
            "compressor bypass"
            "diagnostics diagnostics";
          gap: var(--diagram-gap) 12px;
          padding: 0; border: 0; background: none;
        }
        .core { position: relative; inset: auto; grid-area: device; width: 100%; aspect-ratio: 1080 / 300; overflow: clip; }
        .machine { position: absolute; left: 0; top: 50%; transform: translateY(-51.6%); }
        .readout { position: relative; inset: auto; translate: none; }
        .readout--outside { grid-area: outside; }
        .readout--extract { grid-area: extract; }
        .readout--exhaust { grid-area: exhaust; }
        .readout--supply { grid-area: supply; }
        .reading { min-height: 48px; padding: 5px 8px; gap: 4px; }
        .metric-name { font-size: .92rem; white-space: normal; overflow-wrap: anywhere; }
        .metric-value { font-size: 1.2rem; white-space: normal; overflow-wrap: anywhere; }
        .metric-status, .detail-name { font-size: .82rem; line-height: 1.25; }
        :is(${PORTS}) {
          width: 100%; min-width: 0;
          /* The four leads meet the SVG risers at x = 43 and 1037. */
          --lead-offset: calc(100cqw * 43 / 1080);
        }
        :is(${PORTS}) .reading {
          height: 100%; min-height: 58px; padding: 8px 12px;
          align-content: start; border: none;
        }
        :is(${PORTS}) .metric-name { color: var(--ink); font-weight: 500; }
        :is(${PORTS}) .metric-value { font-size: clamp(1.38rem, 6.4cqw, 1.75rem); }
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
        .diagram[data-receipt="unavailable"] :is(${PORTS}) .reading { background: var(--well); }

        .readout--supply-fan { grid-area: supply-fan; }
        .readout--extract-fan { grid-area: extract-fan; }
        .readout--compressor { grid-area: compressor; }
        .readout--bypass { grid-area: bypass; }
        .diagram > .readout:not(:is(${PORTS})) { background: none; border: none; }
        :is(.readout--supply-fan, .readout--extract-fan) {
          margin-top: 6px; grid-template-rows: 1fr auto;
        }
        :is(.readout--supply-fan, .readout--extract-fan) .reading { align-content: start; }
        :is(.readout--supply-fan, .readout--extract-fan) .detail {
          position: relative; min-height: 44px; padding: 4px 8px 15px;
          gap: 2px 6px; flex-wrap: wrap;
        }
        .detail .metric-value { font-size: .86rem; }
        /* No gradient when a fan percentage is missing or replaced by a raw value. */
        :is(.readout--supply-fan, .readout--extract-fan) .detail::after {
          content: ""; position: absolute; inset: auto 8px 6px; height: 4px; border-radius: 2px;
          background: linear-gradient(to right, var(--accent) var(--fan-control), var(--line) 0);
        }
        :is(.readout--compressor, .readout--bypass) { align-content: stretch; }
        :is(.readout--compressor, .readout--bypass) .reading {
          display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px;
          background: var(--well); padding: 9px 10px; align-content: start;
        }
        :is(.readout--compressor, .readout--bypass) .metric-name { width: 100%; }
        :is(.readout--compressor, .readout--bypass) .metric-value { font-size: 1.06rem; }
        .diagnostics > summary {
          border: 0; padding-inline: 8px; font-size: .95rem;
        }
        .diagnostic-readings {
          display: grid; grid-template-columns: repeat(2, minmax(0,1fr));
          gap: 8px; margin-top: 4px;
        }
        /* Keep inlet and coil readings in matching columns, even with missing sensors. */
        .diagnostic-readings .readout--preheat { grid-column: 1 / -1; }
        .diagnostic-readings :is(.readout--before-evaporator, .readout--evaporator) { grid-column: 1; }
        .diagnostic-readings :is(.readout--before-condenser, .readout--condenser) { grid-column: 2; }
        .diagnostic-readings .readout--preheat .reading {
          display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
        }
        .diagnostic-readings h3:has(~ .detail:not([hidden])) {
          display: block; grid-column: 1 / -1; font-size: .92rem; margin: 6px 8px 0;
        }
        .diagnostic-readings .reading, .diagnostic-readings .detail {
          min-height: 48px; padding: 8px; align-content: center;
        }
        .diagnostic-readings .detail {
          display: grid; gap: 3px; border: 1px solid var(--line);
          border-radius: 8px; background: var(--surface);
        }
        .diagnostic-readings .detail:not(:disabled):hover { background: var(--tint); }
        .diagnostic-readings :is(.metric-name, .detail-name) { font-size: .86rem; white-space: normal; }
        .diagnostic-readings .metric-value { font-size: 1.06rem; }
        .diagnostic-readings .metric-status {
          position: static; clip-path: none; width: auto; height: auto;
        }
        .component-probe path, .reading-leader, .leader-end { display: none; }
        .air-probe path {
          display: initial; stroke: var(--probe); stroke-width: 1px;
          vector-effect: non-scaling-stroke;
        }
        .air-probe circle { r: 6px; vector-effect: non-scaling-stroke; }
        :is(.probe--evaporator, .probe--condenser) circle { r: 6px; }
        .component-label--secondary, .label-leader { display: none; }
        .heat-stamp {
          transform: translateY(-132px); font-size: 32px;
          stroke: var(--machine-chamber, #172535); stroke-width: 4px;
        }
      }
      @container schematic (max-width: 285px) {
        .reading, .detail { overflow-wrap: anywhere; }
        .metric-value { font-size: 1.05rem; }
        .metric-name { gap: 4px; }
        :is(.readout--compressor, .readout--bypass) .reading { padding-inline: 6px; }
      }
      ha-card:has(.diagnostics[data-layout="compact"]) .receiver {
        border: 0; padding: 4px; min-height: 44px; font-size: .82rem; max-width: 44%;
      }
      @container (width > 500px) {
        /* Keep the header aligned with the 38px icon while retaining a 44px touch target. */
        ha-card:has(.diagnostics[data-layout="compact"]) .receiver { margin-block: -3px; }
      }
      @container (max-width: 500px) {
        header { gap: 6px; margin-block: -6px 6px; overflow-wrap: anywhere; }
        .heading-icon { display: none; }
      }
      @media (prefers-reduced-motion: reduce) {
        .duct[data-state="running"] .duct-flow, .machine-fan[data-state="running"] .fan-blades { animation: none; }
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
      <div class="layout-width" aria-hidden="true"></div>
      <div class="diagram" role="group" data-aria-label="Frischluft zur Zuluft, Abluft zur Fortluft">
        ${TEMPERATURES.slice(0, 2).map(controls).join("")}
        <div class="core" role="img" data-aria-label="Zentralgerät mit Filtern, Ventilatoren, Wärmetauscher, Sommerbypass und Verdichter">
          <svg class="machine" viewBox="0 0 1080 459" aria-hidden="true" focusable="false">
            <defs>
              <linearGradient id="supply-flow" gradientUnits="userSpaceOnUse" x1="43" x2="1037">
                <stop stop-color="var(--outside-tail, #19815a)"/><stop offset=".13" stop-color="var(--outside-air)"/>
                <stop offset=".44" stop-color="var(--outside-air)"/>
                <stop offset=".68" stop-color="var(--supply-outlet)"/><stop offset="1" stop-color="var(--supply-outlet)"/>
              </linearGradient>
              <linearGradient id="extract-flow" gradientUnits="userSpaceOnUse" x1="43" x2="1037">
                <stop stop-color="var(--exhaust-outlet)"/><stop offset=".37" stop-color="var(--exhaust-outlet)"/>
                <stop offset=".60" stop-color="var(--extract-air)"/>
                <stop offset=".87" stop-color="var(--extract-air)"/><stop offset="1" stop-color="var(--extract-tail, #aa741a)"/>
              </linearGradient>
              <linearGradient id="terminal-blend" gradientUnits="userSpaceOnUse" x1="-18" y1="0" x2="-6" y2="0">
                <stop stop-color="#000"/><stop offset="1" stop-color="#fff"/>
              </linearGradient>
              <mask id="terminal-joint" x="-18" y="-18" width="35" height="36" maskUnits="userSpaceOnUse">
                <rect x="-18" y="-18" width="35" height="36" fill="url(#terminal-blend)"/>
              </mask>
              <pattern id="fins" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(-34)">
                <path d="M0 0V7" stroke="var(--fin-light, #b7cada)" stroke-width="1.2"/>
                <path d="M2 0V7" stroke="var(--fin-dark, #0c1829)" stroke-width="1.05"/>
              </pattern>
            </defs>
            <rect class="case-wall" x="140" y="107" width="800" height="253" rx="18"/>
            <rect class="case-interior" x="152" y="119" width="776" height="229" rx="14"/>
            <path class="case-bay" d="M157 244H923V332Q923 343 912 343H168Q157 343 157 332Z"/>
            <path class="rail" d="M162 241H419M661 241H918M164 337H919M169 131H459M621 131H911"/>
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
            ${filter(191, -34)}${filter(869, 54)}
            ${coil(252, 184, "preheater")}
            ${fan(355, "supply")}${fan(725, "extract")}
            ${coil(248, 300, "evaporator")}${coil(832, 300, "condenser")}
            <g class="bypass-mark" transform="translate(540 132)">
              <rect class="bypass-frame" x="-26" y="-10" width="52" height="20" rx="5"/>
              <circle class="bypass-indicator" r="3.5"/>
            </g>
            <g class="compressor-mark" transform="translate(658 324)">
              <path class="pump-mount" d="M-12 11V16M12 11V16M-16 16H16"/>
              <path class="pump-case" d="M-17-6H17V7C17 11 9 14 0 14S-17 11-17 7Z"/>
              <ellipse class="pump-head" cy="-6" rx="17" ry="6"/>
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
            <path class="reading-leader" d="M355 87V144M725 87V144M540 87V120M658 342V365"/>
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
              <circle cx="248" cy="321" r="5"/>
            </g>
            <g class="component-probe probe--condenser">
              <path class="probe-wide" d="M832 321V365"/>
              <path class="probe-medium" d="M832 321V346L852 365H891"/>
              <circle cx="832" cy="321" r="5"/>
            </g>
            ${AIR_PROBES.map(({ position, x }) => `
              <g class="component-probe air-probe probe--${position}">
                <path d="M${x} 276V298"/>
                <circle cx="${x}" cy="300" r="4.2"/>
              </g>`).join("")}
          </svg>
        </div>
        ${TEMPERATURES.slice(2).map(controls).join("")}
        ${controls(DRIVES[0])}
        ${controls(DRIVES[1])}
        ${controls({ ...DRIVES[2], details: [] })}
        ${controls(BYPASS)}
        <details class="diagnostics" hidden>
          <summary data-label="Weitere Messwerte">Weitere Messwerte</summary>
          <div class="diagnostic-readings">
            ${[COMPONENTS[0], ...AIR_PROBES, ...COMPONENTS.slice(1)].map((field) =>
              controls({ ...field, optional: true })).join("")}
            <h3 data-label="${DRIVES[2].name}"></h3>
            ${detailControls(COMPRESSOR_DETAILS)}
          </div>
        </details>
      </div>
      </div>
      <div class="switch-states" role="group" data-aria-label="Schaltzustände" hidden>
        ${SWITCH_STATES.map(({ key, name }) => `
          <button type="button" class="switch-state" data-entity="${key}" disabled hidden>
            <span data-label="${name}"></span><span class="metric-value">–</span>
          </button>`).join("")}
      </div>
      <button type="button" class="filter-notice" data-entity="filter_days" hidden>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 3 2 20h20ZM12 9v4m0 3v.5"/>
        </svg>
        <span data-label="Filterwechsel fällig"></span>
      </button>
      <div class="panel" hidden>
        <div class="command" role="status" aria-atomic="true"></div>
        <div class="panel-grid">${panelButtons(PANEL.slice(0, 4))}</div>
        <details>
          <summary data-label="Weitere Einstellungen"></summary>
          <div class="panel-grid">${panelButtons(PANEL.slice(4))}</div>
          <div role="status"></div>
        </details>
      </div>
    </ha-card>`;

  function resolveBindings(registry, { deviceId, overrides }) {
    const devices = new Map();
    const sources = new Map();
    for (const entity of Object.values(registry ?? {})) {
      if (entity?.platform !== DOMAIN || !entity.device_id || typeof entity.entity_id !== "string") continue;
      const role = ROLES.get(entity.translation_key);
      if (!role) continue;
      const domain = PANEL.find(([key]) => role === `control_${key}`)?.[1]
        ?? (BINARY_KEYS.has(role) ? "binary_sensor" : "sensor");
      if (!entity.entity_id.startsWith(`${domain}.`)) continue;
      // The registry can move an ID to the selected unit before the new
      // state arrives. Track its source even while another unit is selected.
      sources.set(entity.entity_id, [entity.device_id, role, entity.config_entry_id, entity.disabled_by]);
      if (entity.disabled_by) continue;
      if (!devices.has(entity.device_id)) devices.set(entity.device_id, {});
      const fields = devices.get(entity.device_id);
      // During a registry transition the old and new entity may coexist.
      // Insertion order cannot identify the current source.
      fields[role] = Object.hasOwn(fields, role) ? null : entity.entity_id;
    }
    for (const [id, entities] of devices) {
      if (!GATEWAY_ROLES.some((key) => Object.hasOwn(entities, key))) devices.delete(id);
    }
    const selected = deviceId ?? (devices.size === 1 ? devices.keys().next().value : undefined);
    const detected = devices.get(selected);
    const entities = { ...detected, ...overrides };
    // Explicit bindings still identify their gateway if auto-selection
    // becomes ambiguous when a second installation appears.
    const gatewayUnit = sources.get(entities.connection)?.[0] ?? deviceId ?? overrides.connection ?? selected;
    const connections = new Map();
    for (const [device, fields] of devices) {
      if (device !== gatewayUnit && fields.connection) connections.set(fields.connection, device);
    }
    if (entities.connection) connections.set(entities.connection, gatewayUnit);
    for (const [key, id] of Object.entries(overrides)) {
      if (!id || sources.has(id)) continue;
      // An explicit external entity still belongs to its own registry entry.
      const external = registry?.[id];
      sources.set(id, [external?.device_id ?? gatewayUnit, key, external?.config_entry_id, external?.disabled_by]);
    }
    return {
      selected,
      // YAML overrides are readings only. Never offer operating controls for a
      // different unit when the displayed measurements span multiple devices.
      panelDevice: detected && selected === gatewayUnit && Object.values(overrides).every(id =>
        !id || registry?.[id]?.platform !== DOMAIN || registry[id].device_id === selected) ? selected : undefined,
      detected,
      gatewayUnit,
      connections,
      sources,
      displayed: new Set(Object.values(entities)),
      // Duplicate diagnostics are not equivalent to disabled diagnostics.
      ambiguousGateway: ["connection", "last_update"].some(key =>
        detected?.[key] === null && !Object.hasOwn(overrides, key)),
      entities,
      missingDevice: !detected && !Object.keys(overrides).length
        ? !deviceId && devices.size > 1 ? "Bitte PROXON-Zentralgerät auswählen" : "Kein PROXON-Zentralgerät gefunden"
        : undefined,
    };
  }

  function receiptTime(value) {
    if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return NaN;
    // Validate the calendar day before adjusting for the supplied offset.
    // Date.parse alone silently rolls a nonexistent day into the next month.
    const time = Date.parse(value);
    const day = value.slice(0, 10);
    return Number.isFinite(time) && new Date(day).toISOString().startsWith(day) ? time : NaN;
  }

  function receiverState(states, bindings, now, { maximumAge, showSwitchStates }, gateway) {
    const { entities, detected, missingDevice } = bindings;
    if (missingDevice) return { status: missingDevice };
    const received = receiptTime(stateOf(states[entities.last_update]));
    const valid = Number.isFinite(received) && received <= now;
    if (entities.connection) {
      const connection = stateOf(states[entities.connection]);
      if (connection === "off") {
        if (valid && !(received <= gateway.lastSeen)) gateway.lastSeen = received;
        gateway.disconnected = true;
        return { status: "Verbindung getrennt" };
      }
      if (connection !== "on") return { status: "Verbindung unbekannt" };
    }
    if (bindings.ambiguousGateway) return { status: "Verbindung unbekannt" };
    if (!entities.last_update && detected) {
      // PROXON's enabled measurement entities already expire per data point.
      gateway.disconnected = false;
      gateway.lastSeen = undefined;
      const available = FIELDS.some(({ key, rawKey }) => {
        const source = states[entities[key]];
        if (key === "bypass_status") return ["on", "off"].includes(stateOf(source));
        return measurement(key, source) !== null
          || (rawKey && measurement(rawKey, states[entities[rawKey]]) !== null);
      }) || measurement("filter_days", states[entities.filter_days]) === 0
        || (showSwitchStates && SWITCH_STATES.some(({ key }) => ["on", "off"].includes(stateOf(states[entities[key]]))));
      return available ? { status: "Messwerte verfügbar", fresh: true } : { status: "Keine Daten" };
    }
    if (!valid) return { status: "Empfangszeit fehlt" };
    // Connection is TCP only. On reconnect the diagnostic timestamp can
    // still describe the previous session until a new message arrives.
    if (gateway.disconnected && gateway.lastSeen !== undefined && received <= gateway.lastSeen) {
      return { status: "Daten veraltet" };
    }
    // A delayed HA update must not lower the threshold for the next reconnect.
    if (gateway.lastSeen === undefined || received > gateway.lastSeen) gateway.lastSeen = received;
    gateway.disconnected = false;
    const expires = received + maximumAge;
    if (expires <= now) return { status: "Daten veraltet" };
    return { status: "Empfang aktiv", fresh: true, expires };
  }

  function stateOf(entity) {
    // A registry placeholder can carry a previous value while HA reloads.
    const value = entity?.state;
    return !entity?.attributes?.restored && typeof value === "string" ? value : undefined;
  }

  function panelFeedback(command, now) {
    const phase = stateOf(command);
    if (phase === "preparing") return { busy: true, message: "Voraussetzungen werden geprüft …" };
    if (phase === "confirming") return { busy: true, message: "Bestätigung steht aus …" };
    if (phase === "unconfirmed") return { message: "Wirkung unklar. Bitte am BDE prüfen." };
    // HA retains the last outcome until another command, even after a reload.
    if (phase === "aborted" || phase === "refused") {
      const at = receiptTime(command.last_updated);
      const expires = at + 30 * SECOND;
      if (at <= now && now < expires) {
        return { expires, message: phase === "aborted" ? "Abgebrochen. Kein Stellbefehl gesendet." : "Auftrag abgelehnt." };
      }
    }
    return {};
  }

  function numericState(entity) {
    const value = stateOf(entity);
    // Number() alone accepts whitespace and hexadecimal or binary literals.
    if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value ?? "")) return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function celsiusState(entity, value = numericState(entity)) {
    if (value === null) return null;
    let celsius;
    switch (entity.attributes?.unit_of_measurement ?? "°C") {
      case "°C": celsius = value; break;
      case "°F": celsius = (value - 32) * 5 / 9; break;
      case "K": celsius = value - 273.15; break;
      default: return null;
    }
    return celsius >= -50 && celsius <= 150 ? celsius : null;
  }

  function measurement(key, entity) {
    // Match the receive sanity checks, including explicit YAML assignments.
    const value = numericState(entity);
    if (value === null) return null;
    const unit = entity.attributes?.unit_of_measurement;
    if (unit != null && typeof unit !== "string") return null;
    if (key.endsWith("_rpm")) {
      return (!unit || /^(rpm|U\/min|1\/min|min⁻¹)$/i.test(unit))
        && value >= 0 && value <= 10000 ? value : null;
    }
    if (key.endsWith("_percent")) return (!unit || unit === "%") && value >= 0 && value <= 100 ? value : null;
    if (key.endsWith("_raw")) return !unit && value >= 0 && value <= 10000 ? value : null;
    if (key === "filter_days") {
      return (!unit || ["d", "h", "min", "s", "ms", "μs", "w", "m", "y"].includes(unit))
        && value >= 0 ? value : null;
    }
    if (key === "controller_fan_level") {
      return !unit && Number.isInteger(value) && value >= 1 && value <= 4 ? value : null;
    }
    return celsiusState(entity, value) === null ? null : value;
  }

  function temperatureTone(temperature, reference) {
    if (temperature === null || reference === null) return "unknown";
    // Keep unit conversion noise from changing the color at the ±1 °C boundary.
    const difference = Math.round((temperature - reference) * 1000) / 1000;
    if (difference > TEMPERATURE_NEUTRAL_BAND_C) return "warm";
    if (difference < -TEMPERATURE_NEUTRAL_BAND_C) return "cool";
    return "balanced";
  }

  function fanMotion(rpm) {
    // Bucket small RPM changes so each telemetry update doesn't shift the animation phase.
    const speed = Math.max(450, Math.min(3200, Math.round(rpm / 100) * 100));
    return {
      ductPeriod: `${(52 / (7 + speed / 135)).toFixed(2)}s`,
      fanPeriod: `${(5600 / speed).toFixed(2)}s`,
    };
  }

  // Keep the receipt deadline live, but leave unchanged DOM nodes alone.
  function setIfChanged(target, key, value) {
    if (target[key] !== value) target[key] = value;
  }

  function setAriaLabel(element, label) {
    if (element.getAttribute("aria-label") !== label) element.setAttribute("aria-label", label);
  }

  function setStyle(style, name, value = "") {
    if (style.getPropertyValue(name) === value) return;
    if (value) style.setProperty(name, value);
    else style.removeProperty(name);
  }

  class ProxonAirflowCard extends HTMLElement {
    constructor() {
      super();
      this.origins = new WeakMap();
      this.revocations = new Map();
      this.session = 0;
      this.gateways = new Map();
      this.measurementPeriods = new Map();
      this.attachShadow({ mode: "open" }).innerHTML = TEMPLATE;
      this.heading = this.shadowRoot.querySelector("h2");
      this.receiver = this.shadowRoot.querySelector(".receiver");
      this.receiver.addEventListener("click", () => this.openDetails("connection"));
      this.switchRow = this.shadowRoot.querySelector(".switch-states");
      this.panel = this.shadowRoot.querySelector(".panel");
      this.panelButtons = PANEL.map(([key, domain, name]) => {
        const button = this.shadowRoot.querySelector(`[data-panel="${key}"]`);
        button.addEventListener("click", () => this.openControl(key));
        return { key, domain, name, button, value: button.querySelector("b") };
      });
      this.switches = SWITCH_STATES.map(({ key, name }) => ({ key, name, ...this.bindReading(key) }));
      this.filterNotice = this.shadowRoot.querySelector(".filter-notice");
      this.filterNotice.addEventListener("click", () => this.openDetails("filter_days"));
      this.layoutWidth = this.shadowRoot.querySelector(".layout-width");
      this.diagram = this.shadowRoot.querySelector(".diagram");
      this.diagnostics = this.shadowRoot.querySelector(".diagnostics");
      this.diagnosticReadings = this.shadowRoot.querySelector(".diagnostic-readings");
      this.compressorReadout = this.shadowRoot.querySelector(".readout--compressor");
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
      this.airPaths = {};
      this.motionStyles = {};
      for (const circuit of ["supply", "extract"]) {
        const key = `${circuit}_rpm`;
        const line = `.line--${circuit}`;
        this.airPaths[key] = this.shadowRoot.querySelectorAll(line);
        this.motionStyles[key] = {
          duct: this.shadowRoot.querySelector(`.duct${line}`).style,
          fan: this.shadowRoot.querySelector(`.machine-fan${line}`).style,
        };
      }
      this.compressorDetails = COMPRESSOR_DETAILS.map(({ key }) => this.fields.get(key).button);
      this.diagnosticFields = [...OPTIONAL_READINGS, ...COMPRESSOR_DETAILS].map(({ key }) => this.fields.get(key));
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
          { name: "show_switch_states", selector: { boolean: {} } },
          { name: "hide_controls", selector: { boolean: {} } },
        ],
        computeLabel: (field) => {
          if (field.name === "show_switch_states") return translate("Schaltzustände anzeigen", language);
          if (field.name === "hide_controls") return translate("Bedienung ausblenden", language);
          if (field.name === "device_id") return translate("PROXON-Zentralgerät", language);
          return undefined;
        },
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
      if (!this.reports?.[entityId]) return;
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
        showSwitchStates: config.show_switch_states === true,
        hideControls: config.hide_controls === true,
        overrides,
        maximumAge: maximumAge * SECOND,
      };
      this.bindings = undefined;
      setIfChanged(this.heading, "textContent", this.config.name ?? this.text(TITLE));
      this.render();
    }

    text(label) {
      return translate(label, this.ha?.language ?? "de");
    }

    set hass(hass) {
      hass ??= { connected: false, language: this.ha?.language, themes: this.ha?.themes };
      const previous = this.ha;
      this.ha = hass;
      setIfChanged(this.diagram.dataset, "theme", hass.themes?.darkMode === true ? "dark" : "light");
      if (this.language !== hass.language) {
        this.language = hass.language;
        setIfChanged(this.heading, "textContent", this.config?.name ?? this.text(TITLE));
        for (const element of this.shadowRoot.querySelectorAll("[data-label]")) {
          setIfChanged(element, "textContent", this.text(element.dataset.label));
        }
        for (const element of this.shadowRoot.querySelectorAll("[data-aria-label]")) {
          setAriaLabel(element, this.text(element.dataset.ariaLabel));
        }
        setIfChanged(this.receiver, "title", this.text("Gateway-Details öffnen"));
      }
      this.render(previous);
    }

    connectedCallback() {
      if (typeof ResizeObserver === "function" && !this.layoutObserver) {
        this.layoutObserver = new ResizeObserver(([entry]) => this.updateReadoutLayout(entry.contentRect.width));
        // Moving the diagnostic controls changes the diagram height. Observe width only.
        this.layoutObserver.observe(this.layoutWidth);
      }
      this.render();
    }

    disconnectedCallback() {
      this.layoutObserver?.disconnect();
      this.layoutObserver = undefined;
      clearTimeout(this.timer);
      this.timer = undefined;
    }

    updateReadoutLayout(width) {
      const wide = width >= WIDE_DIAGRAM_MIN;
      if (wide === this.wideLayout) return;
      this.wideLayout = wide;
      if (wide) this.compactDiagnosticsOpen = this.diagnostics.open;
      setIfChanged(this.diagnostics.dataset, "layout", wide ? "wide" : "compact");
      setIfChanged(this.diagnostics, "open", wide || this.compactDiagnosticsOpen === true);
      const detailContainer = wide ? this.compressorReadout : this.diagnosticReadings;
      detailContainer.append(...this.compressorDetails);
    }

    getCardSize() {
      return 5;
    }

    getGridOptions() {
      return { columns: 12, rows: "auto" };
    }

    // HA can reuse the previous state objects when reconnecting or replacing
    // registry entries. New reports may legitimately have unchanged timestamps.
    currentReports(online, previous) {
      const reports = Object.create(null);
      if (!online) this.session++;
      const { connections, displayed, gatewayUnit, sources } = this.bindings;
      const lost = new Set();
      for (const [id, [device, key, entry, disabled]] of sources) {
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
        const unit = displayed.has(id) ? gatewayUnit : device;
        const diagnostic = key === "connection" || key === "last_update";
        const period = diagnostic ? 0 : this.measurementPeriods.get(unit) ?? 0;
        const origin = [this.session, device, entry, key, id, period, this.revocations.get(id)].join("/");
        if (!online || disabled) this.origins.set(obj, null);
        else if (!this.origins.has(obj)) this.origins.set(obj, origin);
        if (this.origins.get(obj) !== origin) continue;
        if (displayed.has(id)) reports[id] = obj;
        if (connections.has(id) && stateOf(obj) === "off") lost.add(connections.get(id));
      }
      // Retire the entire period, including measurements absent from this
      // snapshot. An off snapshot itself still belongs to the old period.
      for (const unit of lost) {
        this.measurementPeriods.set(unit, (this.measurementPeriods.get(unit) ?? 0) + 1);
      }
      return reports;
    }

    render(previous) {
      if (!this.config || !this.ha) return;
      const registry = this.ha.entities;
      const now = Date.now();
      if (!this.bindings || this.registry !== registry) {
        this.registry = registry;
        this.bindings = resolveBindings(registry, this.config);
        // A rename or an explicit selection of the same diagnostic does not
        // change the gateway. Keep a pending reconnect across editor previews.
        const { selected, detected } = this.bindings;
        const sources = ["connection", "last_update"].map(key =>
          this.config.overrides[key] === detected?.[key] ? undefined : this.config.overrides[key]);
        const source = [selected, ...sources].join("/");
        for (const [id, gateway] of this.gateways) {
          if (id !== source && !(gateway.lastSeen > now - PROXON_MAX_AGE_SECONDS * SECOND)) {
            this.gateways.delete(id);
          }
        }
        if (!this.gateways.has(source)) this.gateways.set(source, {});
        this.gateway = this.gateways.get(source);
      }
      // The companion app can retain the last HA snapshot while disconnected.
      const offline = this.ha.connected === false || this.ha.connection?.connected === false;
      this.reports = this.currentReports(!offline, previous);
      const receiver = offline ? { status: "HA getrennt" }
        : receiverState(this.reports, this.bindings, now, this.config, this.gateway);
      // HA can still supply connection and registry changes on a hidden tab.
      // Retain those boundaries, but only paint and schedule expiry when mounted.
      if (!this.isConnected) return;
      this.renderReadings(this.reports, this.bindings.entities, receiver, receiver.fresh === true);
      const noticeExpiry = this.renderPanel(receiver.fresh === true, now);
      const expires = Math.min(receiver.expires ?? Infinity, noticeExpiry ?? Infinity);
      clearTimeout(this.timer);
      this.timer = Number.isFinite(expires) ? setTimeout(() => this.render(), expires - now) : undefined;
    }

    // The edit dialog belongs to HA. Only an explicit "Read" tap may ask
    // the integration for a missing baseline. A read never opens an editor.
    async openControl(key) {
      const control = this.panelButtons.find(item => item.key === key);
      if (this.panel.hidden || control.button.hidden || control.button.disabled || !this.isConnected) return;
      if (!control.read) return this.openDetails(`control_${key}`);
      const { panelDevice } = this.bindings;
      const status = this.panel.querySelector('details [role="status"]');
      this.reading = key;
      status.textContent = "";
      this.render();
      try {
        await this.ha.callService(DOMAIN, control.read, { config_entry_id: control.entry });
      } catch (error) {
        if (this.bindings?.panelDevice === panelDevice) {
          status.textContent = error?.message || this.text("Wert konnte nicht gelesen werden.");
        }
      } finally {
        this.reading = null;
        this.render();
      }
    }

    renderPanel(fresh, now) {
      const { entities, panelDevice } = this.bindings;
      const command = this.reports[entities.command_status];
      const { busy = false, message, expires } = fresh ? panelFeedback(command, now) : {};
      const state = key => stateOf(this.reports[entities[key]]);
      const observed = state("operating_mode");
      const mode = Object.hasOwn(MODES, observed) ? observed : state("control_mode");
      const menu = Object.hasOwn(MENUS, mode) ? MENUS[mode] : null;
      const active = state("control_boost") === "on";
      const entries = this.ha.devices?.[panelDevice]?.config_entries;
      let visible = false, more = false;
      for (const control of this.panelButtons) {
        const { key, name, domain, button, value } = control;
        const id = entities[`control_${key}`];
        const source = this.reports[id];
        const raw = stateOf(source);
        const permission = key === "ptc" || key === "cooling";
        // A user may have hidden the optional mode sensor. A valid entity
        // still identifies an action allowed by the integration in this mode.
        const known = domain === "number" ? numericState(source) !== null
          : domain === "switch" ? ["on", "off"].includes(raw)
          : key === "mode" ? Object.hasOwn(MODES, raw) : ["1", "2", "3", "4"].includes(raw);
        const applicable = key === "mode" || (menu ? menu.includes(key) : known);
        setIfChanged(button, "hidden", !panelDevice || this.config.hideControls || !raw || !applicable);
        if (button.hidden) continue;
        visible = true;
        more ||= permission || key === "duration";
        control.entry = this.ha.entities[id].config_entry_id ?? (entries?.length === 1 ? entries[0] : null);
        const blocked = busy || source?.attributes?.write_blocked === true || (active && key !== "boost");
        const readable = fresh && known;
        const readOnly = readable && blocked;
        control.read = fresh && !blocked && !known && control.entry && typeof this.ha.callService === "function"
          ? BASELINES[key] : null;
        setIfChanged(button, "disabled", blocked || (!readable && !control.read) || !!this.reading);
        setIfChanged(button.querySelector(".read-only"), "hidden", !readOnly);
        setIfChanged(button, "title", readOnly ? this.text("Nur Anzeige") : "");
        let label;
        if (fresh && this.reading === key && !known) label = this.text("Wird gelesen …");
        else if (control.read) label = this.text("Auslesen");
        else if (!readable) label = this.text("Nicht verfügbar");
        else if (permission) label = this.text(raw === "on" ? "Freigegeben" : "Gesperrt");
        else if (key === "mode") label = this.text(MODES[raw]);
        else if (key === "boost") {
          label = this.text(active ? "Ein" : "Aus");
          const minutes = source.attributes?.remaining_minutes;
          if (active && Number.isInteger(minutes) && minutes > 0) label += ` · ≈ ${minutes} min`;
        } else if (key === "eco_level") label = raw;
        else label = this.ha.formatEntityState?.(source) ?? `${raw} ${source.attributes?.unit_of_measurement ?? ""}`;
        setIfChanged(value, "textContent", label);
        setAriaLabel(button, [this.text(name), label, button.title].filter(Boolean).join(", "));
      }
      setIfChanged(this.panel.querySelector("details"), "hidden", !more);
      setIfChanged(this.panel, "hidden", !visible);
      const notice = this.panel.querySelector(".command");
      const field = PANEL.find(([key]) => key === command?.attributes?.setting)?.[2];
      setIfChanged(notice.dataset, "busy", String(busy));
      setIfChanged(notice, "textContent", visible && message
        ? `${this.text(field ?? "BDE-Auftrag")} · ${this.text(message)}` : "");
      return visible ? expires : undefined;
    }

    renderSwitchStates(states, entities, fresh) {
      let visible = false;
      for (const { key, name, button, value } of this.switches) {
        setIfChanged(button, "hidden", !this.config.showSwitchStates || !entities[key]);
        if (button.hidden) continue;
        visible = true;
        const source = states[entities[key]];
        const state = fresh ? stateOf(source) : undefined;
        const known = state === "on" || state === "off";
        const inferred = known && key === "bde_green_led" && source.attributes?.state_basis === "inferred_continuity";
        const label = known ? this.text(state === "on" ? "Ein" : "Aus") : "–";
        setIfChanged(button, "disabled", !source);
        setIfChanged(button.dataset, "state", known ? state : "unknown");
        setIfChanged(value, "textContent", inferred ? `≈ ${label}` : label);
        setIfChanged(button, "title", inferred ? this.text("Abgeleitet") : "");
        setAriaLabel(button, [this.text(name), known ? label : this.text("Keine Daten"), button.title]
          .filter(Boolean).join(", "));
      }
      setIfChanged(this.switchRow, "hidden", !visible);
    }

    renderReadings(states, entities, receiver, fresh) {
      this.renderSwitchStates(states, entities, fresh);
      setIfChanged(this.receiver, "textContent", this.text(receiver.status));
      setIfChanged(this.receiver, "disabled", !states[entities.connection]);

      // PROXON marks each source unavailable when its own reading expires.
      // HA's last_updated can stay unchanged even as a stable value is received.
      setIfChanged(this.receiver.dataset, "state", fresh ? "fresh" : "unknown");
      setIfChanged(this.diagram.dataset, "receipt", fresh ? "fresh" : "unavailable");
      const stage = fresh ? measurement("controller_fan_level", states[entities.controller_fan_level]) : null;
      if (stage !== null) {
        setIfChanged(this.diagram.dataset, "fanStage", String(stage));
      } else if (this.diagram.dataset.fanStage !== undefined) {
        delete this.diagram.dataset.fanStage;
      }
      // The room's extract air is the shared reference for both outlets.
      const extract = fresh ? celsiusState(states[entities.extract_temperature]) : null;
      const outletTones = {
        supply_temperature: temperatureTone(celsiusState(states[entities.supply_temperature]), extract),
        exhaust_temperature: temperatureTone(celsiusState(states[entities.exhaust_temperature]), extract),
      };
      setIfChanged(this.diagram.dataset, "supplyTone", outletTones.supply_temperature);
      setIfChanged(this.diagram.dataset, "exhaustTone", outletTones.exhaust_temperature);
      const compressorRunning = fresh && measurement("compressor_rpm", states[entities.compressor_rpm]) > 0;
      const coilTones = {};
      for (const { key, position, inlet, fan } of COILS) {
        // Compare with the local inlet air. Mode selection and valve indications describe different signals.
        const tone = compressorRunning && measurement(fan, states[entities[fan]]) > 0
          ? temperatureTone(celsiusState(states[entities[key]]), celsiusState(states[entities[inlet]]))
          : "unknown";
        coilTones[key] = tone;
        setIfChanged(this.diagram.dataset, `${position}Tone`, tone);
      }
      const remainingDays = fresh ? measurement("filter_days", states[entities.filter_days]) : null;
      const filterDue = remainingDays === 0;
      setIfChanged(this.diagram.dataset, "filterState", filterDue ? "due" : "neutral");
      setIfChanged(this.filterNotice, "hidden", !filterDue);
      for (const [key, field] of this.fields) {
        const { button, value, status, optionalControl, name, rawKey, detailName } = field;
        const entityId = entities[key];
        const rawEntityId = entities[rawKey];
        const source = states[entityId];
        const isBypass = key === "bypass_status";
        const isPercent = key.endsWith("_percent");
        const isDrive = key.endsWith("_rpm");
        if (optionalControl) setIfChanged(optionalControl, "hidden", !entityId && !rawEntityId);
        const reading = fresh && !isBypass ? measurement(key, source) : null;
        const known = reading !== null;
        const rawReading = fresh && rawEntityId ? measurement(rawKey, states[rawEntityId]) : null;
        const rawKnown = rawReading !== null;
        const showRaw = rawEntityId && (!entityId || (!known && rawKnown));
        field.entityId = showRaw ? rawEntityId : entityId;
        if (rawKey) {
          setStyle(button.style, "--fan-control", known ? `${reading}%` : "");
        }
        if (detailName) setIfChanged(detailName, "textContent", this.text(showRaw ? "Stellwert (Rohwert)" : name));
        const bypassKnown = isBypass && fresh && ["on", "off"].includes(stateOf(source));
        const state = !(known || (showRaw && rawKnown)) ? "unknown" : isDrive && reading > 0 ? "running" : "stopped";
        setIfChanged(button, "disabled", !states[field.entityId]);
        setIfChanged(button.dataset, "state", bypassKnown ? source.state : state);
        const label = showRaw && rawKnown
          ? new Intl.NumberFormat(this.ha.language || "de", { maximumFractionDigits: 1 }).format(rawReading)
          : bypassKnown ? this.text(source.state === "on" ? "Ein" : "Aus")
          : known ? this.format(source, reading, isDrive, isPercent) : "–";
        setIfChanged(value, "textContent", label);
        if (status) {
          const description = isDrive ? (state === "running" ? "Läuft" : "Stillstand")
            : OUTLET_STATUS[outletTones[key]] ?? COIL_STATUS[coilTones[key]] ?? "";
          setIfChanged(status, "textContent", this.text(known || bypassKnown ? description : fresh ? "Keine Daten" : receiver.status));
          setIfChanged(status, "hidden", !status.textContent);
        }
        if (key === "compressor_rpm") setIfChanged(this.compressor.dataset, "state", state);
        if (isBypass) {
          setIfChanged(this.bypass.dataset, "state", !bypassKnown ? "unknown" : source.state === "on" ? "active" : "inactive");
        }
        for (const path of this.airPaths[key] ?? []) {
          setIfChanged(path.dataset, "state", state);
        }
        const motion = this.motionStyles[key];
        if (motion) {
          const periods = state === "running" ? fanMotion(reading) : null;
          setStyle(motion.duct, "--duct-period", periods?.ductPeriod);
          setStyle(motion.fan, "--fan-period", periods?.fanPeriod);
        }
      }
      setIfChanged(this.diagnostics, "hidden", this.diagnosticFields.every(({ optionalControl }) => optionalControl.hidden));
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
