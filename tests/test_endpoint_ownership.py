"""One configured gateway must not expose two independent P2 write paths."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock, patch

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import coordinator
from custom_components.proxon_hesp.const import (
    CONF_P2_BINDING,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.endpoint import owns_endpoint
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from custom_components.proxon_hesp.p2_binding import binding_for
from tests.test_bde_control_entities import DEFAULT, GRANTS, REF
from tests.test_bde_ha_boost_transitions import PRESET, READ
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_transaction import COMFORT, reply
from tests.test_clock_sync import OLD, runtime
from tests.test_config_flow import INPUT
from tests.test_t300_setup_flow import HESP_PROBE, T300_PROBE


def configure(hass, data, entry=None):
    context = {"source": config_entries.SOURCE_USER}
    if entry:
        context = {
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        }
    return hass.config_entries.flow.async_init(DOMAIN, context=context, data=data)


@pytest.mark.parametrize("second", ["repeat", PROFILE, PROFILE_T300])
async def test_parallel_forms_cannot_probe_or_claim_the_same_gateway(hass, second):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold(*args):
        entered.set()
        await release.wait()

    with (
        patch(HESP_PROBE, side_effect=hold) as probe,
        patch(T300_PROBE) as t300,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        async with asyncio.timeout(3):
            submit = hass.config_entries.flow.async_configure
            form = await configure(hass, None)
            first = asyncio.create_task(submit(form["flow_id"], INPUT))
            try:
                await entered.wait()
                if second == "repeat":
                    result = await submit(form["flow_id"], INPUT)
                    assert result["type"] == "form"
                else:
                    result = await configure(
                        hass, {**INPUT, "host": "GATEWAY.test.", "profile": second}
                    )
                    assert result["reason"] == "already_in_progress"
            finally:
                release.set()
                created = await first
        assert created["type"] == "create_entry"
        probe.assert_awaited_once()
        t300.assert_not_called()
        assert hass.config_entries.async_entries(DOMAIN) == [created["result"]]


@pytest.mark.parametrize("reconfigure", [False, True])
async def test_restored_binding_during_probe_cannot_be_overwritten(hass, reconfigure):
    other = MockConfigEntry(domain=DOMAIN, unique_id="restored", data=DEFAULT)
    original = {**DEFAULT, "port": 4296}
    grants = {REF: True, GRANTS["boost"]: True}
    entry = None
    if reconfigure:
        entry = MockConfigEntry(
            domain=DOMAIN, unique_id="original", data=original, options=grants
        )
        entry.add_to_hass(hass)

    with patch(HESP_PROBE, side_effect=lambda *_: other.add_to_hass(hass)):
        result = await configure(hass, INPUT, entry)
    assert result["reason"] == "already_configured"
    assert owns_endpoint(hass, other)
    if entry:
        assert entry.data == original and entry.options == grants
        assert owns_endpoint(hass, entry)


async def test_failed_probe_does_not_reserve_the_endpoint(hass):
    with (
        patch(HESP_PROBE, side_effect=[OSError(), None]),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        failed = await configure(hass, INPUT)
        assert failed["errors"] == {"base": "cannot_connect"}
        assert (await configure(hass, INPUT))["type"] == "create_entry"


@pytest.mark.parametrize("profile", [PROFILE, PROFILE_T300])
@pytest.mark.parametrize(
    "host",
    [
        "192.0.513",
        "192.513",
        "3221225985",
        " 0XC0000201. ",
        "0xc0.0.2.1",
        "0300.0.2.1",
        "192.0.2.001",
        "192\u30020.2.015",
        "192.0.2.256",
        "4294967296",
    ],
)
async def test_numeric_shortcuts_cannot_start_a_probe(hass, profile, host):
    with (
        patch(HESP_PROBE) as p2,
        patch(T300_PROBE) as tank,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await configure(hass, {**INPUT, "profile": profile, "host": host})
        assert result["errors"] == {"base": "invalid_input"}
        p2.assert_not_called()
        tank.assert_not_called()


@pytest.mark.parametrize(
    "host",
    [
        "192.0.2.1",
        "2001:db8::1",
        "gateway-1.test.",
        "0xc0.example",
        "123.test",
        "büro.test",
    ],
)
async def test_regular_addresses_still_reach_the_probe_unchanged(hass, host):
    with (
        patch(HESP_PROBE) as probe,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await configure(hass, {**INPUT, "host": host})
        assert result["type"] == "create_entry"
        assert result["data"]["host"] == host
        probe.assert_awaited_once()


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("192.0.2.15", {}),
        ("192.0.2.015", {"ambiguous_host": True}),
        ("0xc000020f", {"ambiguous_host": True}),
    ],
)
async def test_p2_diagnostics_distinguish_ambiguity_from_a_conflict(
    hass, host, expected
):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="panel", data={**DEFAULT, "host": host}
    )
    entry.add_to_hass(hass)
    entry.runtime_data = Mock()
    entry.runtime_data.diagnostics.return_value = {"connected": True}
    baseline = {"profile": PROFILE, "connected": True, **expected}
    assert await async_get_config_entry_diagnostics(hass, entry) == baseline
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="other",
        data={**DEFAULT, "host": "192.0.2.15"},
        disabled_by=config_entries.ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    assert await async_get_config_entry_diagnostics(hass, entry) == {
        **baseline,
        "endpoint_conflict": True,
    }


async def test_legacy_address_reserves_both_interpretations_on_its_port(hass):
    # 015 may mean 13 or 15, depending on the platform. Keep the saved spelling.
    data = {**DEFAULT, "host": "192.0.2.015"}
    grants = {REF: True, GRANTS["boost"]: True}
    old = MockConfigEntry(domain=DOMAIN, unique_id="old", data=data, options=grants)
    old.add_to_hass(hass)
    assert not owns_endpoint(hass, old)
    for host, port in (("192.0.2.14", 4196), ("192.0.2.13", 4197)):
        other = MockConfigEntry(
            domain=DOMAIN,
            unique_id=host,
            data={**DEFAULT, "host": host, "port": port},
        )
        other.add_to_hass(hass)
        assert owns_endpoint(hass, other)
    with (
        patch(HESP_PROBE) as p2,
        patch(T300_PROBE) as tank,
        patch.object(hass.config_entries, "async_setup", return_value=True),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        for host in ("192.0.2.13", "192.0.2.15", "::ffff:192.0.2.13"):
            result = await configure(
                hass, {**INPUT, "host": host, "profile": PROFILE_T300}
            )
            assert result["reason"] == "already_configured"
        assert old.data == data and old.options == grants
        result = await configure(hass, {**INPUT, "host": "192.0.2.15"}, old)
        assert result["reason"] == "reconfigure_successful"
        p2.assert_awaited_once()
        tank.assert_not_called()
    assert owns_endpoint(hass, old)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("gateway.test", "gateway.test"),
        ("gateway.test", " GATEWAY.Test. "),
        ("2001:db8::1", "2001:0db8:0:0:0:0:0:1"),
        ("192.0.2.1", "::ffff:192.0.2.1"),
        ("192.0.2.1", "192.0.513"),
        ("192.0.2.1", "192.513"),
        ("192.0.2.1", "3221225985"),
        ("192.0.2.1", "0xc0000201"),
        ("192.0.2.1", "0300.0.2.1"),
        ("192.0.2.1", "0xc0.0.2.1"),
        ("192.0.2.1", "192.0.2.001"),
        ("192.0.2.1", "19\uff12\u30020.2.1"),
        ("xn--bro-hoa.test", "büro.test"),
    ],
)
async def test_duplicate_entries_keep_telemetry_and_grants_but_cannot_send(
    hass, monkeypatch, tmp_path, left, right
):
    hass.config.config_dir = str(tmp_path)
    writers = []

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        writer = Mock()
        writer.is_closing.return_value = False
        writers.append(writer)
        writer_callback(writer)
        reader = ReceiptReader()
        reader.feed_data(b"".join(cycle(COMFORT)) + OLD)
        yield reader

    monkeypatch.setattr(coordinator, "open_receiver", receiver)
    registry = er.async_get(hass)
    grants = {REF: True, GRANTS["boost"]: True}
    entries = []
    for name, host in (("primary", left), ("second", right)):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=name,
            unique_id=name,
            data={**DEFAULT, "host": host},
            options=grants,
        )
        entry.add_to_hass(hass)
        registry.async_get_or_create(
            "button", DOMAIN, f"{name}_clock_sync", config_entry=entry, disabled_by=None
        )
        entries.append(entry)

    switches = []
    try:
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        for entry in entries:
            rt = entry.runtime_data
            assert rt.connected and rt.get("fan_level").value == 3
            assert rt.clock.latest is not None
            assert rt.bde_permissions == {"boost"}
            assert entry.options == {**grants, CONF_P2_BINDING: binding_for(entry)}
            diagnostic = await async_get_config_entry_diagnostics(hass, entry)
            assert diagnostic["endpoint_conflict"] is True
            for platform, key in (
                ("switch", GRANTS["boost"]),
                ("button", "clock_sync"),
            ):
                entity = registry.async_get_entity_id(
                    platform, DOMAIN, f"{entry.unique_id}_{key}"
                )
                assert hass.states.is_state(entity, "unavailable")
                if platform == "switch":
                    switches.append(entity)
            with pytest.raises(HomeAssistantError):
                await rt.async_bde_control("boost", True)
            with pytest.raises(HomeAssistantError, match="connection_changed"):
                await rt.sync_clock()
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switches}, blocking=True
        )
        for entry in entries:
            assert entry.runtime_data._bde_session.journal.record is None
            assert entry.runtime_data.clock.journal.record is None
        assert len(writers) == 2
        for writer in writers:
            writer.write.assert_not_called()
    finally:
        for entry in entries:
            await hass.config_entries.async_unload(entry.entry_id)


async def test_duplicate_after_boost_pre_reads_aborts_before_set(hass, change):
    await change.rotation(change.before, PRESET, reply(0x195, 30))
    await change.rotation(change.before, READ, reply(0x19A, change.before.boost))
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="other",
        data=DEFAULT,
        disabled_by=config_entries.ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    await change.rotation(change.before)
    await change.rejected()
    assert hass.states.is_state(change.entity, "unavailable")


async def test_clock_rechecks_endpoint_after_reservation(
    hass, freezer, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "custom_components.proxon_hesp.hesp.transport.select", lambda *_: ([], [], [])
    )
    hass.config.config_dir = str(tmp_path)
    freezer.move_to("2026-09-23T12:25:55+00:00")
    await hass.config.async_set_time_zone("Europe/Berlin")
    rt = await runtime(hass)
    reserve = rt.clock.journal.reserve

    async def claim(*args):
        await reserve(*args)
        MockConfigEntry(
            domain=DOMAIN, unique_id="other", data={**DEFAULT, "profile": PROFILE_T300}
        ).add_to_hass(hass)

    monkeypatch.setattr(rt.clock.journal, "reserve", claim)
    with pytest.raises(HomeAssistantError, match="state_changed"):
        await rt.sync_clock()
    assert rt.clock.journal.record.status == "aborted"
    rt.writer.write.assert_not_called()
