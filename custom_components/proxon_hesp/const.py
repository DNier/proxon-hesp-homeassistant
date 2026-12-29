"""Integration constants."""

DOMAIN = "proxon_hesp"
DEVICE_MODEL = "PROXON (HESP)"
P2_DEVICE_MODEL = "PROXON P2 (HESP)"
DEFAULT_PORT = 4196
PROFILE = "lt_zim_16_observed"
PROFILE_T300 = "t300_v38_modbus"
CONF_PROFILE = "profile"
CONF_UNIT_ID = "unit_id"
DEFAULT_T300_UNIT_ID = 20
CONF_T300_LEGIONELLA_CONTROL = "t300_legionella_control"
CONF_T300_CLOCK_MINUTE_QUALIFICATION = "t300_clock_minute_qualification"
CONF_T300_CONTROL_GUARD_CREATED = "t300_control_guard_created"
CONF_T300_CONTROL_SETTINGS = "t300_control_settings"
CONF_T300_READ_STRATEGY = "t300_read_strategy"
CONF_T300_REFERENCE_STOPPED = "t300_reference_stopped"
CONF_T300_REFERENCE_RECOVERY = "t300_reference_recovery"
CONF_T300_REFERENCE_RESET = "t300_reference_reset"
CONF_T300_CLOCK_AFTER_GAP = "t300_clock_after_gap"
CONF_T300_CLOCK_DST = "t300_clock_dst"
T300_CLOCK_CHECKS = (CONF_T300_CLOCK_AFTER_GAP, CONF_T300_CLOCK_DST)
T300_READ_STANDARD = "standard"
T300_READ_ESPHOME_REFERENCE = "esphome_reference_2026_5"
T300_READ_ESPHOME_D04 = "esphome_reference_d04"
T300_READ_ESPHOME_CLOCK = "esphome_reference_clock"
T300_READ_ESPHOME_TARGET = "esphome_reference_menu_b"
T300_READ_ESPHOME_COMBINED = "esphome_reference_combined"
T300_BLOCK_CONTROLS = {
    T300_READ_ESPHOME_COMBINED: "combined",
    T300_READ_ESPHOME_TARGET: "target_temperature",
    T300_READ_ESPHOME_D04: "legionella_config",
}
# Accept the legacy clock profile as a reader, never as a writer.
T300_BLOCK_STRATEGIES = (
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_CLOCK,
    *T300_BLOCK_CONTROLS,
)
PROBE_TIMEOUT = 20.0
STALE_SECONDS = 30.0
FAN_CURVE_TOLERANCE = 0.0001

CONF_CAPTURE_DURATION = "capture_duration"

CONF_EVENT_CAPTURE = "event_capture_enabled"
CONF_AUTO_CLOCK_SYNC = "auto_clock_sync"
CONF_RECONNECT_CLOCK_SYNC = "reconnect_clock_sync"
CONF_P2_REFERENCE_DISPLAY = "p2_reference_display"
CONF_P2_BINDING = "p2_reference_binding"

# Full payloads with independently observed MV-Abtau indications.
DEFROST_VALVE_BIT = 7
DEFROST_VALVE_WORDS = frozenset(
    {
        "25000000",
        "27000000",
        "a7000000",
        "25020000",
        "27020000",
        "a7020000",
        "e7000000",
        "c7000000",
    }
)
CONF_OUTDOOR_TEMPERATURE_SENSOR = "outdoor_temperature_sensor"

# These explicit grants are independent of passive BDE display decoding.
BDE_CONTROL_OPTIONS = {
    "mode": "bde_control_mode",
    "eco_level": "bde_control_eco_level",
    "target": "bde_control_target",
    "boost": "bde_control_boost",
    "ptc": "bde_control_ptc",
}
