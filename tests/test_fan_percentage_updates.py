"""Verify the fan percentage subscriptions against the in-memory HA receiver."""

import struct
from collections import Counter

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.proxon_hesp.const import DOMAIN, STALE_SECONDS
from custom_components.proxon_hesp.sensor import ProxonSensor
from tests.test_bde_ha_replay import replay
from tests.test_bde_transaction import COMFORT, frame
from tests.test_fan_diagnostics import CONTROL_KEYS, CURVES, PERCENT_KEYS, curve


@pytest.fixture
async def fans(hass, monkeypatch, tmp_path):
    hass.config.config_dir = str(tmp_path)
    registry = er.async_get(hass)
    ids = [
        registry.async_get_or_create(
            "sensor", DOMAIN, f"panel_{key}", disabled_by=None
        ).entity_id
        for key in PERCENT_KEYS
    ]
    reports = Counter()
    write = ProxonSensor.async_write_ha_state

    def counted(entity):
        if (key := entity.entity_description.key) in PERCENT_KEYS:
            reports[key] += 1
        write(entity)

    monkeypatch.setattr(ProxonSensor, "async_write_ha_state", counted)
    async with replay(hass, monkeypatch, COMFORT) as (session, writer, feed):
        runtime = session.runtime
        reports.clear()
        yield runtime, feed, reports, ids
        writer.write.assert_not_called()
        assert runtime.application_bytes_sent == 0
    assert not runtime.listeners


async def test_one_report_per_fan_and_relevant_receive(hass, fans):
    runtime, feed, reports, ids = fans
    runtime.capture.start()
    # Six unrelated measurements, both controls, and one curve per direction.
    blocks = [
        *(raw for _, raw in COMFORT.telemetry()),
        curve(0xD2, (25, 40, 52, 100)),
        curve(0xD3, (25, 52, 70, 100)),
    ] * 5
    for i, block in enumerate(blocks):
        await feed(101 + i / 10, block)
    assert all(hass.states.is_state(entity_id, "52.0") for entity_id in ids)
    assert [part["hex"] for part in runtime.capture.chunks] == [b.hex() for b in blocks]
    assert reports == dict.fromkeys(PERCENT_KEYS, 10)

    reports.clear()
    # The last control in the same receive wins, with a single HA update.
    first = frame("224000", 0xD7, struct.pack("<ff", 5200, 5200))
    last = frame("224000", 0xD7, struct.pack("<ff", 4000, 7000))
    await feed(106, CURVES + first + last)
    assert reports == dict.fromkeys(PERCENT_KEYS, 1)
    assert [hass.states.get(entity_id).state for entity_id in ids] == ["40.0", "70.0"]
    await feed(107, None)
    assert all(hass.states.is_state(entity_id, "unavailable") for entity_id in ids)


@pytest.mark.parametrize("direction", [0, 1], ids=["supply", "extract"])
@pytest.mark.parametrize("stage", range(4))
async def test_each_stage_and_control_affects_only_its_channel(
    hass, fans, direction, stage
):
    runtime, feed, reports, ids = fans
    key, entity_id = PERCENT_KEYS[direction], ids[direction]
    # No other stage is valid. The selected one alone must publish the result.
    stages = [float("nan")] * 4
    stages[stage] = 52
    change = curve(0xD2 + direction, stages)
    await feed(101, change)
    assert reports == {key: 1}
    assert hass.states.is_state(entity_id, "52.0")
    controls = [float("nan")] * 2
    controls[direction] = 4000
    control = frame("224000", 0xD7, struct.pack("<ff", *controls))
    await feed(102, control)
    assert reports == {key: 2}
    assert hass.states.is_state(entity_id, "unavailable")

    stages[stage] = 40
    match = curve(0xD2 + direction, stages)
    await feed(103, match)
    assert hass.states.is_state(entity_id, "40.0")
    # Even an unrelated block must withdraw a match expiring before the sweep.
    source = f"fan_{('supply', 'extract')[direction]}_stage_{stage + 1}"
    reading, stamp = runtime.values[source]
    runtime.values[source] = reading, stamp - STALE_SECONDS
    await feed(103.1, COMFORT.telemetry()[1][1])
    assert hass.states.is_state(entity_id, "unavailable")
    assert reports == {key: 4}
    await feed(104, match)
    assert hass.states.is_state(entity_id, "40.0")
    source = CONTROL_KEYS[direction]
    reading, stamp = runtime.values[source]
    runtime.values[source] = reading, stamp - STALE_SECONDS
    await feed(104.1, COMFORT.telemetry()[1][1])
    assert hass.states.is_state(entity_id, "unavailable")
    await feed(105, control)
    assert hass.states.is_state(entity_id, "40.0")
    assert reports == {key: 7}
