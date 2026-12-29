"""Manual clock and counter snapshots on a simulated T300. No live hardware."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceNotFound,
    ServiceValidationError,
    Unauthorized,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300, t300_commands
from custom_components.proxon_hesp import t300_strict_port as strict
from custom_components.proxon_hesp.t300_control_setup import async_prepare_control_owner
from custom_components.proxon_hesp.t300_reference import REFERENCE_RANGES
from tests.test_t300 import WORDS
from tests.test_t300_clock_qualification import seed_clock


@pytest.fixture
async def calendar_entry(hass, monkeypatch, tmp_path, strategy, request):
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone("Europe/Berlin")
    monkeypatch.setattr(t300, "INTER_READ_DELAY", 0)
    monkeypatch.setattr(
        t300, "_utcnow", lambda: datetime(2026, 1, 2, 15, 13, 30, tzinfo=UTC)
    )
    words = {
        **WORDS,
        (3, 3): 420,
        (3, 9): 3,
        (3, 10): 0,
        (3, 25): 0,
        (3, 39): 1,
        (4, 23): 2,
        (4, 59): 10,
        (4, 60): 1,
    }
    clock = [16, 13, 5, 2, 1, 26, 1]
    opened, calls = [], []

    async def connect(client):
        assert not opened
        opened.append(client)

    async def disconnect(client):
        opened.remove(client)

    def reader(fn):
        async def read(client, addr, count):
            assert opened == [client]
            calls.append((fn, addr, count))
            if (fn, addr, count) == REFERENCE_RANGES[-1] and mode[0] == "partial":
                raise TimeoutError
            if (fn, addr, count) == (4, 47, 10):
                if mode[0] == "counter_timeout":
                    raise TimeoutError
                return list(range(47, 56 if mode[0] == "short_counter" else 57))
            if (fn, addr, count) == (3, 200, 7):
                if mode[0] == "clock_timeout":
                    raise TimeoutError
                if calls.count((3, 200, 7)) == 2 and mode[0] == "rollover":
                    clock[1] += 1
                return list(clock)
            return [words[fn, i] for i in range(addr, addr + count)]

        return read

    mode = [None]

    async def write(client, address, value):
        assert opened == [client] and mode[0] in (
            "ok",
            "lost",
            "sync",
            "ignored_sync",
            "hour",
            "lost_sync",
        )
        calls.append((6, address, value))
        if address == 200 and mode[0] == "hour":
            clock[0] = value
            return value
        if address == 201 and mode[0] in ("sync", "lost_sync", "ignored_sync"):
            if mode[0] != "ignored_sync":
                clock[1] = value
            if mode[0] == "lost_sync":
                raise TimeoutError
            return value
        assert address in (0, 1, 2, 3, 9, 10, 25)
        words[3, address] = value
        if mode[0] == "lost":
            raise TimeoutError
        return value

    async def write_pair(client, address, values):
        assert opened == [client] and mode[0] in ("pair", "short_ack")
        calls.append((16, address, values))
        if mode[0] == "short_ack":
            return 1
        clock[:2] = values
        return 2

    for name, value in {
        "connect": connect,
        "disconnect": disconnect,
        "connected": property(lambda client: client in opened),
        "read_input_registers": reader(4),
        "read_holding_registers": reader(3),
        "write_single_register": write,
        "write_multiple_registers": write_pair,
    }.items():
        monkeypatch.setattr(strict.AsyncModbusClient, name, value)

    entry = MockConfigEntry(
        domain=c.DOMAIN,
        title="Synthetic T300",
        unique_id="synthetic-calendar",
        data={
            c.CONF_PROFILE: c.PROFILE_T300,
            "host": "synthetic-tank.invalid",
            "port": 4196,
            "unit_id": 20,
        },
        options={
            c.CONF_T300_READ_STRATEGY: strategy,
            **getattr(request, "param", {}),
            c.CONF_T300_LEGIONELLA_CONTROL: True,
            c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        yield entry, calls, words, clock, mode
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
    assert not opened


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize(
    ("key", "addr", "desired", "raw", "wrong_field", "menu", "unit", "observed"),
    [
        (
            "boost_configured",
            1,
            True,
            1,
            {"expected_legionella": "on"},
            "C",
            None,
            "on",
        ),
        (
            "operation_enabled",
            2,
            False,
            0,
            {"expected_legionella": "off"},
            "A",
            None,
            "off",
        ),
        (
            "heat_rod_target",
            3,
            44,
            435,
            {"expected_temperature": 43.5},
            "D01",
            "°C",
            43.5,
        ),
        (
            "display_standby",
            9,
            100,
            100,
            {"expected_temperature": 10},
            "D03",
            "min",
            100,
        ),
        (
            "pv_priority_configured",
            10,
            True,
            1,
            {"expected_legionella": "on"},
            "D05",
            None,
            "on",
        ),
    ],
)
async def test_combined_reconciliation_uses_the_pending_menu_only(
    hass, calendar_entry, key, addr, desired, raw, wrong_field, menu, unit, observed
):
    """An identical word in the D04 or B input cannot clear another setting."""
    entry, calls, words, _, mode = calendar_entry
    runtime = entry.runtime_data
    mode[0] = "lost"
    with pytest.raises(t300_commands.CommandUnconfirmed):
        await runtime.async_set_setting(key, desired)
    guard = runtime.reference_guard
    token = guard.pending["operation_id"]
    assert runtime.reported_values[key] is None
    mode[0] = "ok"
    await runtime.async_refresh()
    assert runtime.last_update_success and guard.pending
    assert len([item for item in calls if item[0] == 6]) == 1
    calls.clear()
    # Readback can differ from both the request and previous panel setting.
    words[3, addr] = raw

    async def reconcile(fields):
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_command",
            {"config_entry_id": entry.entry_id, "operation_id": token, **fields},
            blocking=True,
            return_response=True,
        )

    with pytest.raises(ServiceValidationError):
        await reconcile(wrong_field)
    assert not calls and guard.pending
    result = await reconcile({"expected_raw": raw})
    assert calls == [(4, 81, 1), (3, 0, 4) if addr < 4 else (3, 9, 2)]
    assert result["address"] == addr and not result["write_attempted"]
    assert result["display"]["menu"] == menu
    assert result["display"]["unit"] == unit
    assert result["display"]["observed"] == observed
    assert guard.pending is None
    assert runtime.reported_values[key] == (bool(raw) if unit is None else observed)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_TARGET])
async def test_pending_menu_b_uses_permitted_block_after_profile_change(
    hass, calendar_entry
):
    """The D04 profile can read H0 only in the H0–H3 block."""
    entry, calls, words, _, mode = calendar_entry
    mode[0] = "lost"
    with pytest.raises(t300_commands.CommandUnconfirmed):
        await entry.runtime_data.async_set_target_temperature(50.1)
    token = entry.runtime_data.reference_guard.pending["operation_id"]
    assert words[3, 0] == 501
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_D04},
    )
    mode[0] = None
    words[3, 39] = 0
    assert await hass.config_entries.async_setup(entry.entry_id)
    calls.clear()
    result = await hass.services.async_call(
        c.DOMAIN,
        "reconcile_t300_command",
        {
            "config_entry_id": entry.entry_id,
            "operation_id": token,
            "expected_temperature": 50.1,
        },
        blocking=True,
        return_response=True,
    )
    assert calls == [(4, 81, 1), (3, 0, 4)]
    assert result["display"]["observed"] == 50.1
    assert not result["acknowledged"] and not result["write_attempted"]
    assert entry.runtime_data.reference_guard.pending is None


@pytest.mark.parametrize(
    ("strategy", "address", "target"),
    [(c.T300_READ_ESPHOME_D04, 25, 1), (c.T300_READ_ESPHOME_TARGET, 0, 501)],
)
@pytest.mark.parametrize(
    "reader_profile", [c.T300_READ_ESPHOME_REFERENCE, c.T300_READ_ESPHOME_CLOCK]
)
async def test_reader_reconciles_on_next_regular_poll(
    hass, calendar_entry, monkeypatch, address, target, reader_profile
):
    """Lose one ACK, reload without controls and use only normal reference reads."""
    from custom_components.proxon_hesp.t300_commands import CommandUnconfirmed

    entry, calls, words, _, mode = calendar_entry
    owner = entry.runtime_data
    mode[0] = "lost"
    before = words[3, address]
    with pytest.raises(CommandUnconfirmed):
        if address == 25:
            await owner.async_set_legionella(True)
        else:
            await owner.async_set_target_temperature(target / 10)
    pending = owner.reference_guard.pending
    assert pending and words[3, address] == target
    assert [call for call in calls if call[0] == 6] == [(6, address, target)]
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry,
        options={
            c.CONF_T300_READ_STRATEGY: reader_profile,
            c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: True,
        },
    )
    words[3, 39] = 0
    calls.clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    reader = entry.runtime_data
    assert reader.commands is None and reader.control_owner is None
    assert reader.unit.reference_read_only
    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    guard = reader.reference_guard
    assert guard.pending == pending
    token = pending["operation_id"]
    calls.clear()

    async def reconcile(raw=target, operation_id=token, **display):
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_command",
            {
                "config_entry_id": entry.entry_id,
                **(display or {"expected_raw": raw}),
                "operation_id": operation_id,
            },
            blocking=True,
            return_response=True,
        )

    with pytest.raises(ServiceValidationError) as err:
        await reconcile(operation_id=("0" if token[0] != "0" else "1") + token[1:])
    assert err.value.translation_key == "t300_reconciliation_failed"
    with pytest.raises(ServiceValidationError):
        await reconcile(raw=2 if address == 25 else 801)
    with pytest.raises(ServiceValidationError):
        if address == 25:
            await reconcile(expected_temperature=50.1)
        else:
            await reconcile(expected_legionella="off")
    await reader.acquisition.start(3600, [])
    with pytest.raises(ServiceValidationError):
        await reconcile()
    await reader.acquisition.stop()
    assert not calls and guard.pending == pending

    started = asyncio.Event()
    original_wait = reader._poll_finished.wait

    async def waiting():
        started.set()
        return await original_wait()

    monkeypatch.setattr(reader._poll_finished, "wait", waiting)

    async def request(**display):
        started.clear()
        task = asyncio.create_task(reconcile(**display))
        await asyncio.wait_for(started.wait(), 2)
        assert not calls and not task.done()
        return task

    # Even though the setup poll already matched, a fresh mismatch must fail.
    task = await request()
    words[3, address] = before
    await reader.async_refresh()
    with pytest.raises(ServiceValidationError):
        await task
    assert calls == list(REFERENCE_RANGES) and guard.pending == pending
    calls.clear()
    task = await request()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not calls and guard.pending == pending

    words[3, address] = target
    # A communication failure after H0 and H25 invalidates the entire sample.
    mode[0] = "partial"
    task = await request()
    await reader.async_refresh()
    with pytest.raises(ServiceValidationError):
        await task
    assert not reader.last_update_success and guard.pending == pending
    assert calls == list(REFERENCE_RANGES)
    calls.clear()
    mode[0] = "ok"
    await reader.async_refresh()
    assert calls == list(REFERENCE_RANGES)
    assert reader.last_update_success and guard.pending == pending
    calls.clear()
    display = (
        {"expected_legionella": "on"}
        if address == 25
        else {"expected_temperature": 50.1}
    )
    task = await request(**display)
    await reader.async_refresh()
    result = await task
    assert result["status"] == "explicitly_reconciled"
    assert result["operation_id"] == token
    assert result["address"] == address and result["after_raw"] == target
    assert result["display"] == {
        "menu": "D04" if address == 25 else "B",
        "unit": None if address == 25 else "°C",
        "before": "off" if address == 25 else before / 10,
        "requested": "on" if address == 25 else 50.1,
        "observed": "on" if address == 25 else 50.1,
    }
    assert result["acknowledged"] is False and result["write_attempted"] is False
    assert calls == list(REFERENCE_RANGES)
    assert reader.read_diagnostics["reference"]["pending"] is None
    await guard.reload()
    assert guard.pending is None
    calls.clear()
    with pytest.raises(ServiceValidationError):
        await reconcile()
    assert not calls
    await reader.async_refresh()
    assert calls == list(REFERENCE_RANGES)


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
async def test_fixed_counter_block_only_in_pure_reader(hass, calendar_entry, strategy):
    entry, calls, _, _, _ = calendar_entry
    owner = entry.runtime_data
    calls.clear()
    before = dict(owner.last_poll)
    original = dict(owner.data)

    async def request(**extra):
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_counter_words",
            {"config_entry_id": entry.entry_id, **extra},
            blocking=True,
            return_response=True,
        )

    with pytest.raises(vol.Invalid):
        await request(address=47)
    with pytest.raises(ValueError):
        await owner.unit.read_input_registers(47, 10)
    if strategy != c.T300_READ_ESPHOME_REFERENCE:
        with pytest.raises(ServiceValidationError):
            await request()
        with pytest.raises(strict.StrictPortError):
            await owner.unit.read_counter_words(lambda: None)
        assert not calls
        return
    await owner.acquisition.start(3600, [])
    with pytest.raises(ServiceValidationError):
        await request()
    await owner.acquisition.stop()
    assert not calls

    assert owner.read_diagnostics["reference"]["last_manual_counter_reply"] is None
    reply = await request()
    assert reply == {
        "function": 4,
        "address": 47,
        "count": 10,
        "software": "0038",
        "observed_from_utc": "2026-01-02T15:13:30+00:00",
        "observed_until_utc": "2026-01-02T15:13:30+00:00",
        "words": list(range(47, 57)),
    }
    assert calls == [(4, 47, 10)]
    assert owner.last_poll == before and owner.data == original
    saved = owner.read_diagnostics["reference"]["last_manual_counter_reply"]
    assert saved == reply
    reply["words"][0] = 0
    saved["words"][1] = 0
    await owner.async_refresh()
    retained = owner.read_diagnostics["reference"]["last_manual_counter_reply"]
    assert retained["words"] == list(range(47, 57))
    assert calls == [(4, 47, 10), *REFERENCE_RANGES]


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_counter_snapshot_link_loss_retains_history_only(calendar_entry):
    entry, calls, words, _, mode = calendar_entry
    owner = entry.runtime_data
    key = "counter_59_60_seconds"
    calls.clear()
    previous = await owner.async_read_counter_words()
    initial = owner.read_diagnostics["reference"]
    assert initial[key] == 7210
    mode[0] = "counter_timeout"
    with pytest.raises(strict.StrictPortTimeoutError):
        await owner.async_read_counter_words()
    assert not owner.unit.connected and owner.last_update_success
    failed = owner.read_diagnostics["reference"]
    assert failed[key] is None
    assert failed["last_manual_counter_reply"] == previous
    assert failed["last_complete_raw_words"] == initial["last_complete_raw_words"]
    assert calls == [(4, 47, 10)] * 2

    mode[0] = None
    words[4, 59] = 40
    await owner.async_refresh()
    recovered = owner.read_diagnostics["reference"]
    assert recovered[key] == 7240
    assert recovered["last_manual_counter_reply"] == previous
    assert calls == [(4, 47, 10)] * 2 + list(REFERENCE_RANGES)


async def _expect_counter_unavailable(hass, entry):
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            c.DOMAIN,
            "read_t300_counter_words",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    assert error.value.translation_key == "t300_counter_read_unavailable"


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_counter_refuses_contradicted_firmware_after_reopen(hass, calendar_entry):
    entry, calls, words, clock, mode = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    owner = entry.runtime_data
    guard = owner.reference_guard
    journal = guard._path.read_bytes()
    previous = await owner.async_read_counter_words()
    mode[0] = "counter_timeout"
    with pytest.raises(strict.StrictPortTimeoutError):
        await owner.async_read_counter_words()
    mode[0] = None
    await owner.async_refresh()
    assert calls == [(4, 47, 10)] * 2 + list(REFERENCE_RANGES)
    assert not owner.unit.reference_firmware_verified
    calls.clear()

    # A pending D06 reconciliation rechecks I81 on the reopened reader.
    words[4, 81] = 37
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_clock_minute",
            {
                "config_entry_id": entry.entry_id,
                "expected_words": list(clock),
                "operation_id": pending["operation_id"],
            },
            blocking=True,
            return_response=True,
        )
    assert calls == [(4, 81, 1)]
    assert owner.unit.clock_firmware_epoch is None
    calls.clear()
    await _expect_counter_unavailable(hass, entry)
    assert not calls
    assert owner.read_diagnostics["reference"]["last_manual_counter_reply"] == previous
    assert guard.pending == pending and guard._path.read_bytes() == journal


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize("phase", ["dispatch", "reply"])
@pytest.mark.parametrize("change", ["lost", "replaced"])
async def test_counter_requires_continuous_firmware(
    hass, calendar_entry, monkeypatch, phase, change
):
    entry, calls, _, _, _ = calendar_entry
    owner = entry.runtime_data
    unit = owner.unit
    previous = await owner.async_read_counter_words()
    calls.clear()
    read = unit.read_counter_words
    replacement = None if change == "lost" else object()

    async def interrupted(check_current):
        if phase == "dispatch":
            unit._clock_firmware_epoch = replacement
        reply = await read(check_current)
        if phase == "reply":
            unit._clock_firmware_epoch = replacement
            reply[0] += 1
        return reply

    monkeypatch.setattr(unit, "read_counter_words", interrupted)
    await _expect_counter_unavailable(hass, entry)
    assert calls == ([(4, 47, 10)] if phase == "reply" else [])
    assert owner.read_diagnostics["reference"]["last_manual_counter_reply"] == previous


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize("fault", ["short_counter", "counter_timeout"])
async def test_counter_failure_no_fallback(hass, calendar_entry, fault):
    entry, calls, _, _, mode = calendar_entry
    calls.clear()
    mode[0] = fault
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            c.DOMAIN,
            "read_t300_counter_words",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    assert error.value.translation_key == "t300_counter_read_failed"
    assert calls == [(4, 47, 10)]
    owner = entry.runtime_data
    assert owner.read_diagnostics["reference"]["last_manual_counter_reply"] is None
    mode[0] = None
    calls.clear()
    await owner.async_refresh()
    if fault == "short_counter":
        assert owner.reference_stopped
        assert calls == []
    else:
        assert owner.last_update_success and not owner.reference_stopped
        assert calls == list(REFERENCE_RANGES)


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
async def test_manual_snapshot_never_enters_a_poll(hass, monkeypatch, calendar_entry):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data

    async def snapshot():
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )

    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    calls.clear()
    before = runtime.read_diagnostics["reference"]["last_complete_poll_reads"]
    old_poll = dict(runtime.last_poll)
    with pytest.raises(ValueError):
        await runtime.unit.read_holding_registers(200, 7)
    with monkeypatch.context() as m:
        m.setattr(type(runtime.acquisition), "recording", property(lambda _: True))
        with pytest.raises(ServiceValidationError):
            await snapshot()
    assert calls == []
    assert runtime.read_diagnostics["reference"]["last_manual_clock_reply"] is None
    result = await snapshot()
    assert calls == [(3, 200, 7)]
    assert result["words"] == clock
    assert (result["function"], result["address"], result["count"]) == (3, 200, 7)
    assert result["software"] == "0038"
    reply = runtime.read_diagnostics["reference"]["last_manual_clock_reply"]
    assert reply["decode_error"] is None
    for key in reply.keys() - {"decode_error"}:
        assert reply[key] == result[key]
    result["words"].clear()
    reply["words"].clear()
    assert (
        runtime.read_diagnostics["reference"]["last_manual_clock_reply"]["words"]
        == clock
    )
    assert (
        result["device_date"],
        result["device_time"],
        result["iso_weekday"],
    ) == ("2026-01-02", "16:13", 5)
    assert result["device_minus_ha_seconds_min"] == -30
    assert result["device_minus_ha_seconds_max_exclusive"] == 30
    assert result["display_comparison"] == {"status": "same_minute", "differences": {}}
    assert runtime.last_poll == old_poll
    assert runtime.read_diagnostics["reference"]["last_complete_poll_reads"] == before
    assert runtime.control_state["clock_words"] is None
    clock[2] = 4
    with pytest.raises(HomeAssistantError) as error:
        await snapshot()
    assert error.value.translation_key == "t300_invalid_clock_weekday"
    assert error.value.translation_placeholders == {
        "date": "2026-01-02",
        "reported": "4",
        "expected": "5",
    }
    assert calls == [(3, 200, 7)] * 2
    assert runtime.control_state["clock_words"] is None
    calls.clear()
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
@pytest.mark.parametrize(
    ("words", "reason", "fields"),
    [
        (
            [2, 30, 7, 29, 3, 26, 1],
            "nonexistent_local_minute",
            {"local": "2026-03-29 02:30", "zone": "Europe/Berlin"},
        ),
        (
            [2, 30, 7, 25, 10, 26, 1],
            "ambiguous_local_minute",
            {"local": "2026-10-25 02:30", "zone": "Europe/Berlin"},
        ),
        (
            [11, 0, 7, 31, 2, 26, 1],
            "invalid_clock_calendar",
            {"date": "2026-02-31", "time": "11:00"},
        ),
        ([11, 0, 7, 25, 10, 26, 0], "ambiguous_12h_clock", {}),
        ([11, 0, 7, 25, 10, 26, 2], "invalid_clock_format", {"value": "2"}),
        (None, "clock_read_failed", {}),
    ],
)
async def test_manual_clock_explains_unusable_reply_without_retry(
    hass, calendar_entry, words, reason, fields
):
    entry, calls, _, clock, mode = calendar_entry
    calls.clear()
    if words is None:
        mode[0] = "clock_timeout"
    else:
        clock[:] = words
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    assert error.value.translation_key == "t300_" + reason
    assert (error.value.translation_placeholders or {}) == fields
    assert calls == [(3, 200, 7)]
    assert entry.runtime_data.control_state["clock_words"] is None
    reply = entry.runtime_data.read_diagnostics["reference"]["last_manual_clock_reply"]
    if words is None:
        assert reply is None
    else:
        assert reply["words"] == words
        assert reply["decode_error"] == reason
        assert reply["assumed_timezone"] == "Europe/Berlin"


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_manual_clock_uses_current_ha_timezone_without_reload(
    hass, calendar_entry
):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()
    await hass.config.async_set_time_zone("Europe/London")
    response = await hass.services.async_call(
        c.DOMAIN,
        "read_t300_clock",
        {"config_entry_id": entry.entry_id},
        blocking=True,
        return_response=True,
    )
    assert response["assumed_timezone"] == "Europe/London"
    assert response["ha_local"] == "2026-01-02T15:13:30+00:00"
    assert response["words"] == clock
    assert response["display_comparison"] == {
        "status": "device_ahead",
        "differences": {"hour": {"device": 16, "ha": 15}},
    }
    assert calls == [(3, 200, 7)]


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
async def test_manual_sync_requires_admin_and_explicit_confirmation(
    hass, calendar_entry, hass_admin_user, hass_read_only_user, monkeypatch
):
    """Even a stored D06 permission cannot authorize a call or supply its time."""
    entry, calls, *_ = calendar_entry
    calls.clear()
    sync = AsyncMock(return_value={"status": "confirmed"})
    monkeypatch.setattr(entry.runtime_data, "async_sync_clock", sync, raising=False)

    async def call(user=hass_admin_user, **data):
        return await hass.services.async_call(
            c.DOMAIN,
            "sync_t300_clock",
            {"config_entry_id": entry.entry_id, **data},
            blocking=True,
            return_response=True,
            context=Context(user_id=user.id if user else None),
        )

    for user in (None, hass_read_only_user):
        with pytest.raises(Unauthorized):
            await call(user, confirm=True)
    for data in (
        {},
        {"confirm": False},
        {"confirm": 1},
        {"confirm": "true"},
        {"confirm": True, "target_minute": 15},
        {"confirm": True, "preview_datetime": "2026-01-02 16:15"},
    ):
        with pytest.raises(vol.Invalid):
            await call(**data)
    sync.assert_not_awaited()
    assert await call(confirm=True) == sync.return_value
    sync.assert_awaited_once_with()
    sync.side_effect = t300_commands.CommandRejected("clock_minute_boundary")
    with pytest.raises(ServiceValidationError) as error:
        await call(confirm=True)
    assert error.value.translation_key == "t300_clock_minute_boundary"
    assert not calls


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
@pytest.mark.parametrize("use_display", [True, False])
async def test_no_block_profile_can_run_retired_action(
    hass, calendar_entry, strategy, use_display
):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data
    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    assert not hass.services.has_service(c.DOMAIN, "qualify_t300_clock_minute")
    assert not hasattr(runtime, "async_qualify_clock_minute")
    assert not hasattr(runtime.commands, "qualify_clock_minute")
    if strategy == c.T300_READ_ESPHOME_CLOCK:
        assert runtime.commands is None and runtime.control_owner is None
        assert runtime.unit.reference_read_only
        assert (
            not runtime.reference_recovery_enabled and not runtime.control_capabilities
        )
        assert not runtime.reference_guard
        assert c.CONF_T300_CONTROL_GUARD_CREATED not in entry.options
    calls.clear()
    display = (
        {"expected_datetime": "2026-01-02 16:13"}
        if use_display
        else {"expected_words": list(clock)}
    )
    with pytest.raises(ServiceNotFound):
        await hass.services.async_call(
            c.DOMAIN,
            "qualify_t300_clock_minute",
            {"config_entry_id": entry.entry_id, "target_minute": 15, **display},
            blocking=True,
            return_response=True,
        )
    assert not calls and runtime.read_diagnostics["last_clock_check"] is None
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)


async def restore_pending_clock(hass, calendar_entry):
    """Simulate an upgrade with a matching marker and a v2 H201 journal."""
    entry, calls, _, clock, _ = calendar_entry
    old_options = dict(entry.options)
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Prepare the existing file format without opening any port. No clock
    # write policy exists, so seed the old operation in the ledger directly.
    hass.config_entries.async_update_entry(
        entry, options={c.CONF_T300_LEGIONELLA_CONTROL: True}
    )
    owner = await async_prepare_control_owner(
        hass, entry, t300_commands.WritePolicy(True, frozenset({"legionella_config"}))
    )
    await seed_clock(owner.guard, clock)
    pending = owner.guard.pending
    assert pending["intent"]["expected_words"] == clock
    await owner.async_close()
    hass.config_entries.async_update_entry(
        entry, options={**old_options, c.CONF_T300_CONTROL_GUARD_CREATED: True}
    )
    clock[1] = 15
    calls.clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    assert entry.runtime_data.reference_guard.pending == pending
    calls.clear()
    return pending


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
async def test_removing_retired_clock_flag_keeps_counter_block_and_pending(
    hass, calendar_entry
):
    entry, calls, _, _, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    result = await flow.async_configure(fid, {"remove_clock_minute": True})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options[c.CONF_T300_CLOCK_MINUTE_QUALIFICATION] is False
    assert entry.options[c.CONF_T300_LEGIONELLA_CONTROL] is True
    owner = entry.runtime_data
    assert owner.reference_guard.pending == pending
    assert owner.commands is None and not owner.control_capabilities
    assert owner.reference_read_only and not owner.reference_recovery_enabled
    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    calls.clear()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN,
            "read_t300_counter_words",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    with pytest.raises(strict.StrictPortError):
        await owner.unit.read_counter_words(lambda: None)
    assert not calls


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
@pytest.mark.parametrize("change", ["retry", "grant_then_revoke", "repair"])
async def test_retired_clock_reader_cannot_gain_counter_reads(
    hass, calendar_entry, change
):
    """Keep the seven blocks across an options reload and an old D06 journal."""
    entry, calls, _, _, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    entries = hass.config_entries
    flow = entries.options
    choice = c.CONF_T300_CONTROL_SETTINGS
    startup = [(4, 81, 1), *REFERENCE_RANGES]
    if change == "repair":
        assert await entries.async_unload(entry.entry_id)
        entries.async_update_entry(
            entry, options={**entry.options, choice: ["display_standby"]}
        )
        assert not await entries.async_setup(entry.entry_id)
        repair = await flow.async_init(entry.entry_id)
        assert repair["step_id"] == "t300_restore_readonly"
        await flow.async_configure(repair["flow_id"], {"confirm": True})
    else:
        fid = (await flow.async_init(entry.entry_id))["flow_id"]
        if change == "retry":
            await flow.async_configure(fid, {c.CONF_T300_REFERENCE_RECOVERY: True})
        else:
            await flow.async_configure(fid, {choice: ["boost_configured"]})
            await flow.async_configure(fid, {"confirm": True})
            await hass.async_block_till_done()
            assert calls == startup
            assert entry.runtime_data.control_capabilities == {"boost_configured"}
            assert entry.runtime_data.commands.inhibited
            calls.clear()
            fid = (await flow.async_init(entry.entry_id))["flow_id"]
            await flow.async_configure(fid, {choice: []})
            await flow.async_configure(fid, {"confirm": True})
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert calls == startup
    assert runtime.reference_guard.pending == pending
    assert runtime.reference_read_only and not runtime.control_capabilities
    assert runtime.reference_recovery_enabled is (change == "retry")
    calls.clear()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN,
            "read_t300_counter_words",
            {"config_entry_id": entry.entry_id},
            blocking=True,
            return_response=True,
        )
    with pytest.raises(strict.StrictPortError):
        await runtime.unit.read_counter_words(lambda: None)
    assert not calls


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
async def test_old_clock_pending_inhibits_new_grant_until_read_only_check(
    hass, calendar_entry
):
    """No clock write, automatic resolution or rights beyond the selected setting."""
    entry, calls, words, clock, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry,
        options={
            c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
            c.CONF_T300_CONTROL_SETTINGS: ["boost_configured"],
            c.CONF_T300_CONTROL_GUARD_CREATED: True,
        },
    )
    words[3, 39] = 0
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert calls == [(4, 81, 1), *REFERENCE_RANGES]
    runtime = entry.runtime_data
    guard = runtime.reference_guard
    assert runtime.control_capabilities == {"boost_configured"}
    assert guard.pending == pending and runtime.commands.inhibited
    calls.clear()
    with pytest.raises(t300_commands.CommandRejected):
        await runtime.async_set_setting("boost_configured", True)
    assert calls == []
    reply = await hass.services.async_call(
        c.DOMAIN,
        "read_t300_clock",
        {"config_entry_id": entry.entry_id},
        blocking=True,
        return_response=True,
    )
    assert reply["words"] == clock and calls == [(3, 200, 7)]
    assert guard.pending == pending and runtime.commands.inhibited
    calls.clear()
    reply = await hass.services.async_call(
        c.DOMAIN,
        "reconcile_t300_clock_minute",
        {
            "config_entry_id": entry.entry_id,
            "operation_id": pending["operation_id"],
            "expected_words": clock,
        },
        blocking=True,
        return_response=True,
    )
    assert calls == [(4, 81, 1), (3, 200, 7), (3, 200, 7)]
    assert reply["status"] == "explicitly_reconciled"
    assert not reply["acknowledged"] and not reply["write_attempted"]
    assert guard.pending is None and not runtime.commands.inhibited
    assert runtime.control_capabilities == {"boost_configured"}
    assert not hasattr(runtime.commands, "qualify_clock_minute")


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
@pytest.mark.parametrize("change", ["connection", "firmware", "lost_firmware"])
@pytest.mark.parametrize("at_copy", [1, 2])
async def test_reconciliation_requires_one_continuous_source(
    hass, calendar_entry, monkeypatch, change, at_copy
):
    """Even matching D06 words from a different source cannot clear the ledger."""
    entry, calls, _, clock, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    runtime = entry.runtime_data
    unit = runtime.unit
    read = unit.read_clock_words
    original = runtime.reference_guard._path.read_bytes()

    async def replaced_source(check_current):
        response = await read(check_current)
        if len(calls) == at_copy:
            if change == "connection":
                unit.generation += 1
            else:
                unit._clock_firmware_epoch = (
                    None if change == "lost_firmware" else object()
                )
        return response

    monkeypatch.setattr(unit, "read_clock_words", replaced_source)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_clock_minute",
            {
                "config_entry_id": entry.entry_id,
                "expected_words": list(clock),
                "operation_id": pending["operation_id"],
            },
            blocking=True,
            return_response=True,
        )
    assert err.value.translation_key == "t300_reconciliation_failed"
    assert calls == [(3, 200, 7)] * at_copy
    assert runtime.reference_guard.pending == pending
    assert runtime.reference_guard._path.read_bytes() == original
    assert runtime.control_state["clock_words"] is None


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
async def test_bad_weekday_in_legacy_reconciliation_preserves_failed_reply(
    hass, calendar_entry
):
    entry, calls, _, clock, _ = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    unit = entry.runtime_data
    assert unit.read_diagnostics["last_clock_check"] is None
    expected = list(clock)
    clock[2] = 6
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_clock_minute",
            {
                "config_entry_id": entry.entry_id,
                "expected_words": expected,
                "operation_id": pending["operation_id"],
            },
            blocking=True,
            return_response=True,
        )
    assert err.value.translation_key == "t300_reconciliation_failed"
    assert calls == [(3, 200, 7)]
    check = unit.read_diagnostics["last_clock_check"]
    assert check["operation_id"] == pending["operation_id"]
    assert check["phase"] == "reconciliation" and check["copies_equal"] is None
    (reply,) = check["replies"]
    assert reply["words"] == [16, 15, 6, 2, 1, 26, 1]
    assert reply["decode_error"] == "invalid_clock_weekday"
    assert reply["differences"] == {"H202": {"expected": 5, "observed": 6}}
    assert reply["observed_from_utc"] <= reply["observed_until_utc"]
    assert unit.control_state["clock_words"] is None
    assert unit.read_diagnostics["reference"]["last_manual_clock_reply"] is None
    reply["words"][2] = 5
    calls.clear()
    await unit.async_refresh()
    assert calls == list(REFERENCE_RANGES)
    assert unit.read_diagnostics["last_clock_check"]["replies"][0]["words"][2] == 6
    assert unit.reference_guard.pending == pending


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
@pytest.mark.parametrize("return_to_reader", [False, True])
async def test_clock_link_loss_is_reconciled_without_second_write(
    hass, calendar_entry, monkeypatch, return_to_reader
):
    entry, calls, words, clock, mode = calendar_entry
    pending = await restore_pending_clock(hass, calendar_entry)
    runtime = entry.runtime_data
    assert runtime.commands is None and runtime.unit.reference_read_only
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)
    assert runtime.reference_guard.pending == pending
    calls.clear()
    words[3, 39] = 0
    if return_to_reader:
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                c.CONF_T300_READ_STRATEGY: c.T300_READ_ESPHOME_REFERENCE,
                c.CONF_T300_CLOCK_MINUTE_QUALIFICATION: False,
                c.CONF_T300_LEGIONELLA_CONTROL: False,
            },
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        runtime = entry.runtime_data
        assert runtime.commands is None and runtime.control_owner is None
        assert runtime.unit.reference_read_only
        assert not runtime.control_capabilities
        assert calls == [(4, 81, 1), *REFERENCE_RANGES]
        assert runtime.unit.reference_firmware_verified
        calls.clear()
        # The previous firmware observation must not qualify a new connection.
        mode[0] = "counter_timeout"
        with pytest.raises(TimeoutError):
            await runtime.async_read_counter_words()
        mode[0] = None
        await runtime.async_refresh()
        assert calls == [(4, 47, 10), *REFERENCE_RANGES]
        assert not runtime.unit.reference_firmware_verified
        calls.clear()
    guard = runtime.reference_guard
    assert guard.pending == pending
    last_poll = runtime.last_poll.copy()
    token = pending["operation_id"]

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_command",
            {
                "config_entry_id": entry.entry_id,
                "operation_id": token,
                "expected_raw": 1,
            },
            blocking=True,
            return_response=True,
        )
    assert not calls and guard.pending == pending

    async def reconcile(operation_id=token):
        display = (
            {"expected_datetime": f"2026-01-02 16:{clock[1]:02d}"}
            if return_to_reader
            else {"expected_words": list(clock)}
        )
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_clock_minute",
            {
                "config_entry_id": entry.entry_id,
                **display,
                "operation_id": operation_id,
            },
            blocking=True,
            return_response=True,
        )

    with pytest.raises(ServiceValidationError):
        await reconcile(("1" if token[0] == "0" else "0") + token[1:])
    with monkeypatch.context() as m:
        m.setattr(type(runtime.acquisition), "recording", property(lambda _: True))
        with pytest.raises(ServiceValidationError):
            await reconcile()
    with monkeypatch.context() as m:
        m.setattr(t300, "_utcnow", lambda: datetime(2026, 1, 2, 15, 15, 58, tzinfo=UTC))
        with pytest.raises(ServiceValidationError):
            await reconcile()
    assert not calls and guard.pending == pending
    with monkeypatch.context() as m:
        m.setattr(
            t300,
            "_utcnow",
            lambda: datetime(
                2026, 1, 2, 15, 15, 58 if (3, 200, 7) in calls else 30, tzinfo=UTC
            ),
        )
        with pytest.raises(ServiceValidationError):
            await reconcile()
    expected_firmware = [(4, 81, 1)] if return_to_reader else []
    assert calls == [*expected_firmware, (3, 200, 7)] and guard.pending == pending
    calls.clear()
    mode[0] = "rollover"
    with pytest.raises(ServiceValidationError):
        await reconcile()
    requests = [(3, 200, 7)] * 2
    assert calls == requests and guard.pending == pending
    check = runtime.read_diagnostics["last_clock_check"]
    assert check["phase"] == "reconciliation" and check["copies_equal"] is False
    assert check["operation_id"] == token
    assert [r["words"][1] for r in check["replies"]] == [15, 16]
    mode[0] = None
    calls.clear()
    # The display may have advanced since the unacknowledged request.
    clock[1] = 17
    response = await reconcile()
    assert calls == requests
    assert (
        response["status"] == "explicitly_reconciled" and not response["acknowledged"]
    )
    assert not response["write_attempted"]
    assert response["expected_before"] == "2026-01-02 16:13"
    assert response["requested_raw"] == 15
    assert response["observed_after"] == "2026-01-02 16:17"
    assert guard.pending is None and runtime.last_poll == last_poll
    assert runtime.control_state["clock_words"] == clock
    calls.clear()
    with pytest.raises(ServiceValidationError):
        await reconcile()
    assert calls == []
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)


@pytest.mark.parametrize("strategy", c.T300_BLOCK_STRATEGIES)
async def test_clock_preview_is_a_single_read_only_comparison(hass, calendar_entry):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data
    before = clock.copy()
    calls.clear()

    async def read(**fields):
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id, **fields},
            blocking=True,
            return_response=True,
        )

    result = await read(preview_datetime="2028-02-29 16:15:59")
    assert result["assumed_timezone"] == "Europe/Berlin"
    assert result["display_comparison"] == {"status": "same_minute", "differences": {}}
    assert result["target_preview"] == {
        "local": "2028-02-29T16:15+01:00",
        "iso_weekday": 2,
        "differences": {
            "minute": {"device": 13, "target": 15},
            "iso_weekday": {"device": 5, "target": 2},
            "day": {"device": 2, "target": 29},
            "month": {"device": 1, "target": 2},
            "year": {"device": 2026, "target": 2028},
        },
    }
    assert calls == [(3, 200, 7)]
    assert result["words"] == clock == before
    reply = runtime.read_diagnostics["reference"]["last_manual_clock_reply"]
    assert reply["words"] == before and "target_preview" not in reply
    assert runtime.control_state["clock_words"] is None
    assert "target_preview" not in await read()
    await hass.config.async_set_time_zone("America/New_York")
    result = await read(preview_datetime="2026-01-02T21:13:59Z")
    assert result["target_preview"] == {
        "local": "2026-01-02T16:13-05:00",
        "iso_weekday": 5,
        "differences": {},
    }
    assert result["assumed_timezone"] == "America/New_York"
    assert calls == [(3, 200, 7)] * 3
    calls.clear()
    await runtime.async_refresh()
    assert calls == list(REFERENCE_RANGES)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_invalid_preview_does_not_read_or_mask_a_bad_reply(hass, calendar_entry):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()

    async def preview(target):
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {"config_entry_id": entry.entry_id, "preview_datetime": target},
            blocking=True,
            return_response=True,
        )

    for target in ("2026-03-29 02:30", "2026-10-25 02:30", "1999-12-31 23:59"):
        with pytest.raises(ServiceValidationError) as err:
            await preview(target)
        assert err.value.translation_key == "t300_invalid_clock_preview"
        assert err.value.translation_placeholders == {"zone": "Europe/Berlin"}
    for target in ("2026-01-01", "2026-02-29 12:00", "2026-01-02 24:00", False):
        with pytest.raises(vol.Invalid):
            await preview(target)
    assert calls == []
    clock[-1] = 0
    with pytest.raises(HomeAssistantError) as err:
        await preview("2026-01-01 15:14")
    assert err.value.translation_key == "t300_ambiguous_12h_clock"
    assert calls == [(3, 200, 7)]


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_CLOCK])
async def test_d06_requires_one_unambiguous_display_before_io(hass, calendar_entry):
    entry, calls, _, clock, _ = calendar_entry
    calls.clear()
    await hass.config.async_set_time_zone("Europe/London")

    async def submit(**fields):
        return await hass.services.async_call(
            c.DOMAIN,
            "reconcile_t300_clock_minute",
            {"config_entry_id": entry.entry_id, "operation_id": "a" * 32, **fields},
            blocking=True,
            return_response=True,
        )

    for invalid in (
        {},
        {"expected_datetime": "2026-01-02 16:13", "expected_words": list(clock)},
        {"expected_datetime": "2026-01-02"},
        {"expected_datetime": "2026-01-02 24:00"},
        {"expected_datetime": "2026-02-29 16:13"},
        {"expected_datetime": "2026-01-02 16:13+01:00"},
    ):
        with pytest.raises(vol.Invalid):
            await submit(**invalid)
    # 01:13 exists in Berlin on these dates, but not uniquely in London.
    for date, month, day in (("2026-03-29", 3, 29), ("2026-10-25", 10, 25)):
        for display in (
            {"expected_datetime": f"{date} 01:13"},
            {"expected_words": [1, 13, 7, day, month, 26, 1]},
        ):
            with pytest.raises(ServiceValidationError) as err:
                await submit(**display)
            assert err.value.translation_key == "t300_invalid_clock_display"
            assert err.value.translation_placeholders == {"zone": "Europe/London"}
        for display in (
            {"expected_datetime": f"{date} 02:13"},
            {"expected_words": [2, 13, 7, day, month, 26, 1]},
        ):
            with pytest.raises(ServiceValidationError) as err:
                await submit(**display)
            assert err.value.translation_key == "t300_invalid_clock_display"
            assert err.value.translation_placeholders == {"zone": "Europe/Berlin"}
    assert calls == []
    assert entry.runtime_data.reference_guard is None


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_COMBINED])
@pytest.mark.parametrize(
    ("case", "writes"),
    [
        ("sync", [(6, 201, 13)]),
        ("same", []),
        ("hour", [(6, 200, 16)]),
        ("pair", [(16, 200, [16, 13])]),
        ("different_date", []),
        ("lost_sync", [(6, 201, 13)]),
        ("ignored_sync", [(6, 201, 13)]),
        ("short_ack", [(16, 200, [16, 13])]),
    ],
)
async def test_manual_ha_clock_on_shared_port(
    hass, calendar_entry, hass_admin_user, case, writes
):
    entry, calls, _, clock, mode = calendar_entry
    mode[0] = case
    if case not in ("same", "hour"):
        clock[1] = 11
    if case in ("hour", "pair", "short_ack"):
        clock[0] = 15
    if case == "different_date":
        clock[2:4] = [4, 1]
    before = clock.copy()
    calls.clear()
    result = hass.services.async_call(
        c.DOMAIN,
        "sync_t300_clock",
        {"config_entry_id": entry.entry_id, "confirm": True},
        context=Context(user_id=hass_admin_user.id),
        blocking=True,
        return_response=True,
    )
    if case in ("sync", "same", "hour", "pair"):
        response = await result
        assert response["status"] == ("verified" if writes else "unchanged")
        assert response["after"] == "16:13"
        assert response["acknowledged"] == bool(writes)
    else:
        with pytest.raises(HomeAssistantError):
            await result
    assert [op for op in calls if op[0] in (6, 16)] == writes
    assert clock[2:] == before[2:]
    assert (entry.runtime_data.commands.write_guard.pending is not None) == (
        case in ("lost_sync", "ignored_sync", "short_ack")
    )
