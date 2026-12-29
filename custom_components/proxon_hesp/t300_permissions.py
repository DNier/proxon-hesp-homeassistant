"""T300 permission choices and translation of 0.18.1 profile grants.

These are configured rights only. They neither select a read strategy nor
authorize dispatch, clear a stop marker or resolve a pending command.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from .const import (
    CONF_T300_CLOCK_AUTO_SYNC,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_CONTROL_SETTINGS,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_T300_REFERENCE_RECOVERY,
    CONF_T300_REFERENCE_STOPPED,
    PROFILE_T300,
    T300_CLOCK_CHECKS,
    T300_READ_ESPHOME_CLOCK,
    T300_READ_ESPHOME_COMBINED,
    T300_READ_ESPHOME_D04,
    T300_READ_ESPHOME_REFERENCE,
    T300_READ_ESPHOME_TARGET,
    T300_READ_STANDARD,
)
from .t300_reference import read_strategy

# The retired D06 reader never offered manual counter snapshots.
COUNTERS_DISABLED = "t300_counter_snapshot_disabled"

# Freeze the scope of "all seven". Extending the register inventory must never
# implicitly expand an existing consent or a migrated combined profile.
SETTING_KEYS = frozenset(
    {
        "operation_enabled",
        "target_temperature",
        "boost_configured",
        "heat_rod_target",
        "display_standby",
        "legionella_config",
        "pv_priority_configured",
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class T300Permissions:
    """Keep legacy H201 qualification and clock sync out of menu grants."""

    settings: frozenset[str] = frozenset()
    legacy_clock_minute: bool = False
    clock_sync: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.settings) is not frozenset
            or any(type(key) is not str for key in self.settings)
            or not self.settings <= SETTING_KEYS
            or type(self.legacy_clock_minute) is not bool
            or type(self.clock_sync) is not bool
        ):
            raise ValueError("invalid_t300_permissions")

    def with_setting(self, key: str, *, enabled: bool) -> T300Permissions:
        """Grant or revoke exactly one known setting, including after select-all."""
        if type(key) is not str or key not in SETTING_KEYS or type(enabled) is not bool:
            raise ValueError("invalid_t300_setting_permission")
        settings = self.settings | {key} if enabled else self.settings - {key}
        return replace(self, settings=settings)

    def with_all_settings(self, *, enabled: bool) -> T300Permissions:
        """Select or clear the seven settings without changing either clock right."""
        if type(enabled) is not bool:
            raise ValueError("invalid_t300_setting_permission")
        return replace(self, settings=SETTING_KEYS if enabled else frozenset())


def _validate_options(options: Mapping[str, object]) -> None:
    if not isinstance(options, Mapping):
        raise ValueError("invalid_t300_options")
    for key in (
        CONF_T300_LEGIONELLA_CONTROL,
        CONF_T300_CLOCK_MINUTE_QUALIFICATION,
        CONF_T300_REFERENCE_STOPPED,
        CONF_T300_CONTROL_GUARD_CREATED,
        CONF_T300_REFERENCE_RECOVERY,
        COUNTERS_DISABLED,
    ):
        if type(options.get(key, False)) is not bool:
            raise ValueError("invalid_t300_option")
    if options.get(CONF_T300_REFERENCE_STOPPED) is True:
        raise ValueError("t300_reference_stopped")


def legacy_permissions(profile: str, options: Mapping[str, object]) -> T300Permissions:
    """Translate only effective opt-ins, leaving the source options untouched.

    Refuse ambiguous configurations. A caller must leave a blocked entry and
    its options intact rather than falling back to another profile.
    """
    if type(profile) is not str or profile != PROFILE_T300:
        raise ValueError("invalid_t300_profile")
    _validate_options(options)
    if CONF_T300_CONTROL_SETTINGS in options:
        raise ValueError("invalid_t300_legacy_options")
    strategy = read_strategy(options)

    d04 = options.get(CONF_T300_LEGIONELLA_CONTROL) is True
    d06 = options.get(CONF_T300_CLOCK_MINUTE_QUALIFICATION) is True
    if strategy == T300_READ_STANDARD:
        return T300Permissions(legacy_clock_minute=d06).with_setting(
            "legionella_config", enabled=d04
        )
    if strategy == T300_READ_ESPHOME_REFERENCE:
        return T300Permissions()
    if strategy == T300_READ_ESPHOME_TARGET:
        return T300Permissions(settings=frozenset({"target_temperature"}))
    if strategy == T300_READ_ESPHOME_D04 and d04:
        return T300Permissions(settings=frozenset({"legionella_config"}))
    if strategy == T300_READ_ESPHOME_CLOCK and d06:
        return T300Permissions(legacy_clock_minute=True)
    if strategy == T300_READ_ESPHOME_COMBINED:
        return T300Permissions(settings=SETTING_KEYS)
    raise ValueError("invalid_t300_profile_permissions")


def configured_permissions(options: Mapping[str, object]) -> T300Permissions:
    """Freeze the saved selection. Older releases see only the block reader.

    Never combine the new selection with a legacy opt-in. In particular,
    storing the old combined profile would give a downgrade all seven rights.
    """
    if not isinstance(options, Mapping) or CONF_T300_CONTROL_SETTINGS not in options:
        # D06 flags are historical metadata, never a current permission.
        legacy = legacy_permissions(PROFILE_T300, options)
        return replace(
            legacy,
            legacy_clock_minute=False,
            clock_sync=(
                read_strategy(options) == T300_READ_ESPHOME_COMBINED
                and _automatic_sync_selected(options)
            ),
        )
    _validate_options(options)
    selected = options[CONF_T300_CONTROL_SETTINGS]
    if (
        read_strategy(options) != T300_READ_ESPHOME_REFERENCE
        or options.get(CONF_T300_LEGIONELLA_CONTROL)
        or options.get(CONF_T300_CLOCK_MINUTE_QUALIFICATION)
        or type(selected) is not list
        or any(type(key) is not str for key in selected)
        or len(selected) != len(set(selected))
    ):
        raise ValueError("invalid_t300_control_settings")
    return T300Permissions(
        settings=frozenset(selected),
        clock_sync=bool(selected) and _automatic_sync_selected(options),
    )


def _automatic_sync_selected(options: Mapping[str, object]) -> bool:
    return options.get(CONF_T300_CLOCK_AUTO_SYNC) is True and any(
        options.get(key) is True for key in T300_CLOCK_CHECKS
    )


def runtime_strategy(options: Mapping[str, object]) -> str:
    """Reuse the qualified block transactions only for an explicit selection."""
    if not isinstance(options, Mapping) or CONF_T300_CONTROL_SETTINGS not in options:
        # Legacy owners also consult this path before opening or reconnecting.
        # Reject a newly latched stop and malformed flags before any transport.
        _validate_options(options)
    elif configured_permissions(options).settings:
        return T300_READ_ESPHOME_COMBINED
    strategy = read_strategy(options)
    if strategy == T300_READ_ESPHOME_CLOCK:
        # Keep the original read cadence and recovery policy. Check the old
        # opt-in for validity without activating dormant D04 or D06 flags.
        configured_permissions(options)
        return T300_READ_ESPHOME_REFERENCE
    return strategy


def reference_recovery_enabled(options: Mapping[str, object]) -> bool:
    """Keep the original reader's retry policy independent of menu access."""
    strategy = read_strategy(options)
    return strategy == T300_READ_ESPHOME_COMBINED or (
        strategy == T300_READ_ESPHOME_REFERENCE
        and options.get(CONF_T300_REFERENCE_RECOVERY) is True
    )


def counter_snapshot_allowed(options: Mapping[str, object]) -> bool:
    """Keep the former clock reader's narrower scope after revoking D06."""
    return (
        read_strategy(options) == T300_READ_ESPHOME_REFERENCE
        and options.get(COUNTERS_DISABLED, False) is False
    )


def with_reader_profile(
    options: Mapping[str, object], *, basic: bool = False
) -> dict[str, object]:
    """Keep the former D06 reader's scope through every profile conversion."""
    updated = dict(options)
    if read_strategy(options) == T300_READ_ESPHOME_CLOCK:
        # A retry preference, a grant later revoked or a rollback repair
        # must not silently enable I47–I56. Keep the marker in Basic too.
        updated[COUNTERS_DISABLED] = True
    updated[CONF_T300_READ_STRATEGY] = (
        T300_READ_STANDARD if basic else T300_READ_ESPHOME_REFERENCE
    )
    return updated


def inactive_flags(options: Mapping[str, object]) -> set[str]:
    """Offer only saved flags that do not grant any current control."""
    flags = set()
    if options.get(CONF_T300_CLOCK_MINUTE_QUALIFICATION) is True:
        flags.add(CONF_T300_CLOCK_MINUTE_QUALIFICATION)
    if (
        options.get(CONF_T300_LEGIONELLA_CONTROL) is True
        and "legionella_config" not in configured_permissions(options).settings
    ):
        flags.add(CONF_T300_LEGIONELLA_CONTROL)
    return flags


def remove_inactive_flags(options: Mapping[str, object], removed: set[str]) -> dict:
    """Preserve grants, effective recovery and the read-only rollback path."""
    if not removed <= inactive_flags(options):
        raise ValueError("invalid_t300_options")
    updated = {**options, **dict.fromkeys(removed, False)}
    if (
        CONF_T300_CLOCK_MINUTE_QUALIFICATION in removed
        and read_strategy(options) == T300_READ_ESPHOME_CLOCK
    ):
        # The old clock profile requires a true flag. Store the ordinary
        # block reader instead, without activating dormant retry or counters.
        updated = with_reader_profile(updated)
        if CONF_T300_REFERENCE_RECOVERY in updated:
            updated[CONF_T300_REFERENCE_RECOVERY] = False
    return updated


def rollback_reader(options: Mapping[str, object]) -> dict[str, object]:
    """Propose an explicit read-only repair after a 0.18.1 profile change.

    The old editor retained the unknown selection when saving another
    profile. Both parts must be valid in isolation. Never use this proposal
    during setup or infer which set of permissions the user intended.
    """
    if (
        CONF_T300_CONTROL_SETTINGS not in options
        or CONF_T300_READ_STRATEGY not in options
        or read_strategy(options) == T300_READ_ESPHOME_REFERENCE
    ):
        raise ValueError("invalid_t300_rollback_options")
    reader = dict(options)
    selected = reader.pop(CONF_T300_CONTROL_SETTINGS)
    legacy_permissions(PROFILE_T300, reader)
    configured_permissions(
        {
            CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            CONF_T300_CONTROL_SETTINGS: selected,
        }
    )
    reader.pop(CONF_T300_LEGIONELLA_CONTROL, None)
    reader.pop(CONF_T300_CLOCK_MINUTE_QUALIFICATION, None)
    reader.pop(CONF_T300_CLOCK_AUTO_SYNC, None)
    if read_strategy(options) != T300_READ_STANDARD:
        reader = with_reader_profile(reader)
        # Preserve the effective retry policy, never a dormant option.
        retry = reference_recovery_enabled(options)
        if retry or CONF_T300_REFERENCE_RECOVERY in reader:
            reader[CONF_T300_REFERENCE_RECOVERY] = retry
    return reader
