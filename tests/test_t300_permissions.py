"""Exercise grant selection through setup, stopping before storage or I/O."""

from itertools import combinations, product
from types import MappingProxyType, SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300_connection, t300_control_setup
from custom_components.proxon_hesp.t300_commands import CLOCK_MINUTE, WritePolicy
from custom_components.proxon_hesp.t300_permissions import (
    SETTING_KEYS,
    T300Permissions,
    configured_permissions,
    legacy_permissions,
    reference_recovery_enabled,
    runtime_strategy,
)
from custom_components.proxon_hesp.t300_settings import SETTINGS
from custom_components.proxon_hesp.t300_strict_port import StrictPortConfig

STRATEGY = c.CONF_T300_READ_STRATEGY
D04 = c.CONF_T300_LEGIONELLA_CONTROL
D06 = c.CONF_T300_CLOCK_MINUTE_QUALIFICATION
CHOICE = c.CONF_T300_CONTROL_SETTINGS


@pytest.fixture
def setup_policy(monkeypatch):
    """Run the actual entry decisions without a gateway address or a guard."""
    observed = []

    async def stop_before_io(hass, entry, policy=None):
        if policy is None:  # The read-only block path loads only the old guard.
            policy = WritePolicy()
        checked = t300_control_setup._checked_policy(policy)
        if checked is not None:
            t300_control_setup._opted_in(entry, checked)
        observed.append(policy)
        raise t300_connection._SetupStopping("Captured policy")

    monkeypatch.setattr(
        t300_control_setup, "async_prepare_control_owner", stop_before_io
    )
    monkeypatch.setattr(t300_control_setup, "async_load_control_guard", stop_before_io)

    async def capture(options):
        entry = SimpleNamespace(
            title="T300",
            unique_id="synthetic-t300",
            entry_id="test",
            state=ConfigEntryState.SETUP_IN_PROGRESS,
            disabled_by=None,
            data={c.CONF_PROFILE: c.PROFILE_T300},
            options=options,
        )
        hass = SimpleNamespace(
            is_stopping=False,
            config_entries=SimpleNamespace(async_get_entry=lambda _: entry),
        )
        try:
            await t300_connection.async_setup_t300_entry(hass, entry)
        except t300_connection._SetupStopping:
            return observed.pop()
        pytest.fail("Unexpected setup beyond policy selection")

    return capture


@pytest.mark.parametrize(
    "strategy", [None, c.T300_READ_STANDARD, *c.T300_BLOCK_STRATEGIES]
)
async def test_profile_grants_match_setup_including_dormant_flags(
    setup_policy, strategy
):
    for d04, d06 in product((None, False, True), repeat=2):
        # None here represents an absent key. Explicit nulls are tested separately.
        original = {STRATEGY: strategy, D04: d04, D06: d06}
        options = MappingProxyType({k: v for k, v in original.items() if v is not None})
        if (strategy == c.T300_READ_ESPHOME_D04 and not d04) or (
            strategy == c.T300_READ_ESPHOME_CLOCK and not d06
        ):
            with pytest.raises(
                ConfigEntryError,
                match=(
                    "requires explicit permission"
                    if strategy == c.T300_READ_ESPHOME_D04
                    else "Invalid T300 read strategy or permissions"
                ),
            ):
                await setup_policy(options)
            with pytest.raises(ValueError, match="invalid_t300_profile_permissions"):
                legacy_permissions(c.PROFILE_T300, options)
            continue
        policy = await setup_policy(options)
        grants = legacy_permissions(c.PROFILE_T300, options)
        assert grants.legacy_clock_minute is bool(
            d06 and strategy in (None, c.T300_READ_STANDARD, c.T300_READ_ESPHOME_CLOCK)
        )
        assert configured_permissions(options) == T300Permissions(
            settings=grants.settings
        )
        assert grants.settings == policy.allowed_capabilities
        assert CLOCK_MINUTE not in policy.allowed_capabilities
        assert not grants.clock_sync
        assert policy.enabled is bool(grants.settings)


@pytest.mark.parametrize(
    "changes",
    [
        {STRATEGY: "individual"},
        {STRATEGY: "unknown"},
        {STRATEGY: None},
        {STRATEGY: []},
        {D04: 1},
        {D06: "true"},
        {D04: None},
        {c.CONF_T300_REFERENCE_STOPPED: 0},
        {c.CONF_T300_REFERENCE_STOPPED: True},
    ],
)
async def test_legacy_setup_refusal_cannot_become_a_grant(setup_policy, changes):
    options = {D04: True, D06: True, **changes}
    original = options.copy()
    with pytest.raises((ConfigEntryError, UpdateFailed)):
        await setup_policy(options)
    with pytest.raises(ValueError):
        legacy_permissions(c.PROFILE_T300, options)
    assert options == original


@pytest.mark.parametrize(
    "key",
    [D04, D06, c.CONF_T300_REFERENCE_RECOVERY, c.CONF_T300_CONTROL_GUARD_CREATED],
)
def test_invalid_stored_option_blocks_conversion_without_repair(key):
    # Even when a block strategy ignores a stale flag, do not coerce it on upgrade.
    options = {STRATEGY: c.T300_READ_ESPHOME_COMBINED, key: 1}
    with pytest.raises(ValueError, match="invalid_t300_option"):
        legacy_permissions(c.PROFILE_T300, options)


@pytest.mark.parametrize(
    "strategy,invalid",
    [
        (c.T300_READ_STANDARD, c.CONF_T300_REFERENCE_RECOVERY),
        (c.T300_READ_ESPHOME_TARGET, D04),
        (c.T300_READ_ESPHOME_D04, D06),
        (c.T300_READ_ESPHOME_COMBINED, c.CONF_T300_REFERENCE_RECOVERY),
    ],
)
async def test_invalid_legacy_flags_block_setup_before_owner_preparation(
    setup_policy, strategy, invalid
):
    """Review and setup must reject the same ambiguous stored options."""
    options = MappingProxyType({STRATEGY: strategy, D04: True, D06: True, invalid: 1})
    with pytest.raises(ValueError, match="invalid_t300_option"):
        configured_permissions(options)
    with pytest.raises(ConfigEntryError, match="Invalid T300 read strategy"):
        await setup_policy(options)


def test_wrong_profile_and_non_mapping_options_never_grant_controls():
    options = {STRATEGY: c.T300_READ_ESPHOME_COMBINED}
    for profile in (c.PROFILE, None, "unknown"):
        with pytest.raises(ValueError, match="invalid_t300_profile"):
            legacy_permissions(profile, options)
    with pytest.raises(ValueError, match="invalid_t300_options"):
        legacy_permissions(c.PROFILE_T300, [])


def test_no_implicit_clock_sync_and_no_dormant_rights_on_read_only():
    options = {
        STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
        D04: True,
        D06: True,
        c.CONF_AUTO_CLOCK_SYNC: True,
        c.CONF_T300_REFERENCE_RECOVERY: True,
        c.CONF_T300_CONTROL_GUARD_CREATED: True,
    }
    assert legacy_permissions(c.PROFILE_T300, options) == T300Permissions()
    assert legacy_permissions(c.PROFILE_T300, {}) == T300Permissions()


def test_all_128_subsets_grant_and_revoke_only_the_selected_setting():
    assert SETTING_KEYS == SETTINGS.keys()
    assert len(SETTING_KEYS) == 7
    for size in range(8):
        for selected in combinations(sorted(SETTING_KEYS), size):
            grants = T300Permissions(settings=frozenset(selected))
            for key in SETTING_KEYS:
                for enabled in (False, True):
                    changed = grants.with_setting(key, enabled=enabled)
                    assert (key in changed.settings) is enabled
                    assert changed.settings - {key} == grants.settings - {key}
                    assert not changed.legacy_clock_minute and not changed.clock_sync
                    assert grants.settings == frozenset(selected)


async def test_every_saved_subset_produces_the_exact_policy(setup_policy):
    for size in range(8):
        for selected in combinations(sorted(SETTING_KEYS), size):
            options = {
                STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
                CHOICE: list(selected),
                D04: False,
                D06: False,
            }
            policy = await setup_policy(options)
            assert policy.enabled is bool(selected)
            assert policy.allowed_capabilities == frozenset(selected)
            assert policy.temperature_range == (
                t300_connection.MENU_B_0038
                if "target_temperature" in selected
                else None
            )
            # The stored strategy must be a reader on pre-selection versions.
            assert options[STRATEGY] == c.T300_READ_ESPHOME_REFERENCE
            assert runtime_strategy(options) == (
                c.T300_READ_ESPHOME_COMBINED if selected else options[STRATEGY]
            )
            assert options[CHOICE] == list(selected)
            with pytest.raises(ValueError):
                legacy_permissions(c.PROFILE_T300, options)


@pytest.mark.parametrize(
    "changes",
    [
        {STRATEGY: strategy}
        for strategy in (c.T300_READ_STANDARD, *c.T300_BLOCK_CONTROLS)
    ]
    + [
        {CHOICE: value}
        for value in (
            None,
            False,
            "boost_configured",
            ("boost_configured",),
            {"boost_configured": True},
            ["all"],
            [CLOCK_MINUTE],
            ["clock_sync"],
            ["boost_configured", "boost_configured"],
            ["boost_configured", []],
        )
    ]
    + [{D04: True}, {D06: True}, {c.CONF_T300_REFERENCE_RECOVERY: 1}],
)
async def test_mixed_or_invalid_options_never_prepare_an_owner(setup_policy, changes):
    options = {
        STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
        CHOICE: ["boost_configured"],
        **changes,
    }
    with pytest.raises(ValueError):
        configured_permissions(options)
    with pytest.raises(ConfigEntryError):
        await setup_policy(options)


@pytest.mark.parametrize("enabled", [False, True])
def test_legacy_and_new_retry_settings_remain_independent_of_grants(enabled):
    retry = c.CONF_T300_REFERENCE_RECOVERY
    for strategy in c.T300_BLOCK_CONTROLS:
        assert reference_recovery_enabled({STRATEGY: strategy, retry: enabled}) is (
            strategy == c.T300_READ_ESPHOME_COMBINED
        )
    for selected in ([], ["display_standby"], sorted(SETTING_KEYS)):
        assert (
            reference_recovery_enabled(
                {
                    STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
                    CHOICE: selected,
                    retry: enabled,
                }
            )
            is enabled
        )


@pytest.mark.parametrize(
    ("mode", "keys"),
    [
        ("combined", None),
        ("combined", frozenset()),
        ("combined", frozenset({CLOCK_MINUTE})),
        ("combined", {"display_standby"}),
        ("legionella_config", SETTING_KEYS),
        (None, SETTING_KEYS),
    ],
)
def test_transport_rejects_unspecified_and_cross_profile_grants(mode, keys):
    with pytest.raises(ValueError, match="invalid_reference_permissions"):
        StrictPortConfig(
            "synthetic.invalid", 4196, 20, reference_control=mode, allowed_settings=keys
        )


@pytest.mark.parametrize("legacy,sync", product((False, True), repeat=2))
def test_select_all_then_revoke_one_preserves_independent_clock_choices(legacy, sync):
    empty = T300Permissions(legacy_clock_minute=legacy, clock_sync=sync)
    full = empty.with_all_settings(enabled=True)
    assert full.settings == SETTING_KEYS
    assert (full.legacy_clock_minute, full.clock_sync) == (legacy, sync)
    reduced = full.with_setting("legionella_config", enabled=False)
    assert reduced.settings == SETTING_KEYS - {"legionella_config"}
    assert (reduced.legacy_clock_minute, reduced.clock_sync) == (legacy, sync)
    assert reduced.with_all_settings(enabled=False) == empty


@pytest.mark.parametrize("key", [CLOCK_MINUTE, "clock_sync", "all", "D04", None, 1])
def test_unknown_and_clock_keys_cannot_be_selected_as_settings(key):
    with pytest.raises(ValueError):
        T300Permissions(settings=frozenset({key}))
    for enabled in (True, False):
        with pytest.raises(ValueError):
            T300Permissions().with_setting(key, enabled=enabled)


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {"display_standby"}])
def test_reject_mutable_settings_and_non_boolean_grants(value):
    with pytest.raises(ValueError):
        T300Permissions(settings=value)
    with pytest.raises(ValueError):
        T300Permissions(legacy_clock_minute=value)
    with pytest.raises(ValueError):
        T300Permissions(clock_sync=value)
    with pytest.raises(ValueError):
        T300Permissions().with_setting("display_standby", enabled=value)
    with pytest.raises(ValueError):
        T300Permissions().with_all_settings(enabled=value)
