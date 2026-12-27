"""T300 setup stays separate from existing HESP entries and their services."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxon_hesp.config_flow import ProxonConfigFlow
from custom_components.proxon_hesp.const import (
    CONF_PROFILE,
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_CONTROL_SETTINGS,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_READ_STRATEGY,
    CONF_UNIT_ID,
    DOMAIN,
    PROFILE,
    PROFILE_T300,
    T300_READ_ESPHOME_REFERENCE,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.transport import NoSupportedData
from custom_components.proxon_hesp.t300_acquisition import T300Acquisition
from tests.test_t300_entities import SAMPLE

INPUT = {
    "host": "t300.test",
    "port": 4196,
    "name": "T300",
    CONF_PROFILE: PROFILE_T300,
}
T300_PROBE = "custom_components.proxon_hesp.t300_connection.async_probe_t300"
HESP_PROBE = "custom_components.proxon_hesp.config_flow.probe"


@pytest.mark.parametrize("unit_id", [None, 21])
async def test_t300_create_validates_selected_endpoint_and_preserves_local_id(
    hass, unit_id
):
    data = {**INPUT, "host": " T300.TEST ", "name": " Warmwasser "}
    if unit_id is not None:
        data[CONF_UNIT_ID] = unit_id
    with (
        patch(T300_PROBE) as t300_probe,
        patch(HESP_PROBE) as hesp_probe,
        patch("custom_components.proxon_hesp.async_setup_entry", return_value=True),
    ):
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(form["flow_id"], data)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Warmwasser"
    assert result["data"] == {
        "host": "t300.test",
        "port": 4196,
        CONF_PROFILE: PROFILE_T300,
        CONF_UNIT_ID: 20 if unit_id is None else unit_id,
    }
    local_id = result["result"].unique_id
    assert len(local_id) == 32
    assert int(local_id, 16) >= 0
    assert local_id not in ("0038", "20", "t300.test")
    t300_probe.assert_awaited_once_with(
        hass, "t300.test", 4196, 20 if unit_id is None else unit_id
    )
    hesp_probe.assert_not_called()


@pytest.mark.parametrize("existing_profile", [PROFILE, PROFILE_T300])
async def test_t300_cannot_reuse_any_owned_gateway_endpoint(hass, existing_profile):
    existing = MockConfigEntry(
        domain=DOMAIN,
        unique_id="existing-gateway",
        data={**INPUT, CONF_PROFILE: existing_profile},
    )
    existing.add_to_hass(hass)
    original = dict(existing.data)
    with patch(T300_PROBE) as t300_probe, patch(HESP_PROBE) as hesp_probe:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}, data=INPUT
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert existing.data == original
    t300_probe.assert_not_called()
    hesp_probe.assert_not_called()


@pytest.mark.parametrize("unit_id", [20, 21])
async def test_t300_reconfigure_same_endpoint_never_opens_second_client(hass, unit_id):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Old T300",
        unique_id="stable-t300",
        data={**INPUT, CONF_UNIT_ID: 20},
    )
    entry.add_to_hass(hass)
    with (
        patch(T300_PROBE) as t300_probe,
        patch(HESP_PROBE) as hesp_probe,
        patch.object(hass.config_entries, "async_reload", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
            data={**INPUT, "name": "New T300", CONF_UNIT_ID: unit_id},
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.title == "New T300"
    assert entry.unique_id == "stable-t300"
    assert entry.data[CONF_UNIT_ID] == unit_id
    t300_probe.assert_not_called()
    hesp_probe.assert_not_called()


@pytest.mark.parametrize(
    ("before", "after"), [(PROFILE, PROFILE_T300), (PROFILE_T300, PROFILE)]
)
async def test_reconfigure_never_changes_protocol_of_an_existing_device(
    hass, before, after
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="keep-this-device",
        data={**INPUT, CONF_PROFILE: before},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    with patch(T300_PROBE) as t300_probe, patch(HESP_PROBE) as hesp_probe:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
            data={**INPUT, CONF_PROFILE: after},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "profile_change_not_supported"}
    assert entry.unique_id == "keep-this-device"
    assert entry.data == original
    t300_probe.assert_not_called()
    hesp_probe.assert_not_called()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OSError("No gateway"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (NoSupportedData(), "no_supported_data"),
    ],
)
async def test_t300_probe_error_does_not_create_entry(hass, error, expected):
    with patch(T300_PROBE, side_effect=error), patch(HESP_PROBE) as hesp_probe:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}, data=INPUT
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    assert not hass.config_entries.async_entries(DOMAIN)
    hesp_probe.assert_not_called()


async def test_t300_has_no_rooms_or_hesp_capture_options(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="options-t300", data={**INPUT, CONF_UNIT_ID: 20}
    )
    entry.add_to_hass(hass)
    hesp_entry = MockConfigEntry(domain=DOMAIN, data={CONF_PROFILE: PROFILE})
    assert ProxonConfigFlow.async_get_supported_subentry_types(entry) == {}
    assert "room" in ProxonConfigFlow.async_get_supported_subentry_types(hesp_entry)
    with patch(T300_PROBE) as t300_probe, patch(HESP_PROBE) as hesp_probe:
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert form["type"] is FlowResultType.FORM
        assert form["step_id"] == "t300"
        assert form["data_schema"]({}) == {}
        assert list(form["data_schema"].schema) == ["t300_read_strategy"]
        result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {}
    assert entry.subentries == {}
    t300_probe.assert_not_called()
    hesp_probe.assert_not_called()


@pytest.mark.parametrize("recording", [False, True])
async def test_t300_control_option_preserves_marker_and_never_opens_a_connection(
    hass, recording
):
    original = {CONF_T300_CONTROL_GUARD_CREATED: True, "future_option": "keep"}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="control-option-t300",
        data={**INPUT, CONF_UNIT_ID: 20},
        options=original,
    )
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(
        acquisition=SimpleNamespace(recording=recording)
    )
    with patch(T300_PROBE) as probe:
        form = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE}
        )
        review = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_T300_CONTROL_SETTINGS: ["legionella_config"]}
        )
        assert review["step_id"] == "t300_controls"
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {"confirm": True}
        )
    probe.assert_not_called()
    if recording:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "t300_acquisition_active"}
        assert entry.options == original
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options == {
            **original,
            CONF_T300_READ_STRATEGY: T300_READ_ESPHOME_REFERENCE,
            CONF_T300_CONTROL_SETTINGS: ["legionella_config"],
        }


async def test_t300_disabling_control_retains_persistence_marker(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="disable-t300-control",
        data=INPUT,
        options={
            CONF_T300_LEGIONELLA_CONTROL: True,
            CONF_T300_CONTROL_GUARD_CREATED: True,
        },
    )
    entry.add_to_hass(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    revoke = await hass.config_entries.options.async_configure(
        form["flow_id"], {"t300_read_strategy": "standard"}
    )
    assert revoke["step_id"] == "t300_permissions"
    review = await hass.config_entries.options.async_configure(
        form["flow_id"], {"remove_legionella": True}
    )
    assert review["step_id"] == "t300_controls"
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"confirm": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_T300_LEGIONELLA_CONTROL: False,
        CONF_T300_CONTROL_GUARD_CREATED: True,
    }


async def test_t300_reconfigure_during_acquisition_never_probes_or_saves(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="busy-t300", data=INPUT)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(acquisition=SimpleNamespace(recording=True))
    with patch(T300_PROBE) as probe:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_RECONFIGURE,
                "entry_id": entry.entry_id,
            },
            data={**INPUT, "host": "changed.test"},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "t300_acquisition_active"}
    assert entry.data == INPUT
    probe.assert_not_called()


@pytest.mark.parametrize("endpoint_change", [{"host": "changed.test"}, {"port": 4197}])
async def test_t300_reconfigure_rechecks_capture_started_during_probe(
    hass, endpoint_change
):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Keep T300", unique_id="capture-probe-race", data=INPUT
    )
    entry.add_to_hass(hass)
    acquisition = SimpleNamespace(recording=False)
    entry.runtime_data = SimpleNamespace(acquisition=acquisition)
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_probe(*_args):
        entered.set()
        await release.wait()

    with (
        patch(T300_PROBE, side_effect=delayed_probe) as probe,
        patch.object(hass.config_entries, "async_reload") as reload_entry,
    ):
        task = asyncio.create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": config_entries.SOURCE_RECONFIGURE,
                    "entry_id": entry.entry_id,
                },
                data={**INPUT, **endpoint_change, "name": "Changed T300"},
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), 2)
            acquisition.recording = True
            release.set()
            result = await asyncio.wait_for(task, 2)
            await hass.async_block_till_done()
        finally:
            release.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "t300_acquisition_active"}
    assert entry.data == INPUT
    assert entry.title == "Keep T300"
    assert entry.unique_id == "capture-probe-race"
    assert acquisition.recording is True
    probe.assert_awaited_once()
    reload_entry.assert_not_called()


@pytest.mark.parametrize("service", ["mark_observation", "start_event_capture"])
async def test_hesp_services_reject_t300_before_accessing_runtime(hass, service):
    assert await async_setup_component(hass, DOMAIN, {})
    entry = MockConfigEntry(domain=DOMAIN, data=INPUT, unique_id="no-hesp-runtime")
    entry.add_to_hass(hass)
    data = {"config_entry_id": entry.entry_id, "label": "not HESP"}
    if service == "mark_observation":
        data["observation"] = "T300"
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
    assert error.value.translation_key == "hesp_entry_required"


async def test_t300_diagnostics_are_separate_and_read_only(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=INPUT, unique_id="diagnostics-t300")
    coordinator = entry.runtime_data = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="T300 diagnostics", config_entry=entry
    )
    coordinator.async_set_updated_data(dict(SAMPLE))
    diagnostic = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostic == {
        "profile": PROFILE_T300,
        "read_only": True,
        "read_strategy": "standard",
        "last_update_success": True,
        "values": SAMPLE,
        "last_poll": {},
        "read_diagnostics": None,
        "acquisition": None,
    }


async def test_real_t300_setup_routes_only_read_only_platforms_and_own_device(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Warmwasser T300",
        unique_id="setup-t300",
        data={**INPUT, CONF_UNIT_ID: 20},
    )
    entry.add_to_hass(hass)
    existing = MockConfigEntry(domain=DOMAIN, unique_id="existing-p2")
    existing.add_to_hass(hass)
    devices = dr.async_get(hass)
    p2_device = devices.async_get_or_create(
        config_entry_id=existing.entry_id,
        identifiers={(DOMAIN, "existing-p2")},
        name="Existing P2",
        model="PROXON P2 (HESP)",
    )
    update = AsyncMock(return_value=dict(SAMPLE))
    coordinator = DataUpdateCoordinator(
        hass,
        logging.getLogger(__name__),
        name="T300 mock polling",
        config_entry=entry,
        update_method=update,
    )
    unit = Mock(
        spec=["require_timeout", "set_message_spacing", "disconnect", "connected"]
    )
    unit.connected = False
    unit.disconnect = AsyncMock()
    coordinator.unit = unit
    coordinator.acquisition = T300Acquisition(hass)
    coordinator.operation_lock = asyncio.Lock()
    # This fixture uses the basic profile, with no pending block-read waiters.
    coordinator.reference_read_only = False
    with (
        patch(
            "custom_components.proxon_hesp.t300_connection.async_get_unit",
            return_value=unit,
        ) as get_unit,
        patch(
            "custom_components.proxon_hesp.t300_connection.T300Coordinator",
            return_value=coordinator,
        ) as coordinator_factory,
        patch("custom_components.proxon_hesp.ProxonRuntime") as hesp_runtime,
        patch("custom_components.proxon_hesp.sync_room_devices") as room_setup,
        patch("custom_components.proxon_hesp.async_retire_raw_sensors") as retire,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data is coordinator
        update.assert_awaited_once()
        get_unit.assert_called_once()
        assert get_unit.call_args.args[:2] == (hass, entry)
        assert get_unit.call_args.args[3] == 20
        unit.require_timeout.assert_called_once_with(2.0)
        unit.set_message_spacing.assert_called_once_with(0.1)
        coordinator_factory.assert_called_once_with(hass, entry, unit)
        hesp_runtime.assert_not_called()
        room_setup.assert_not_called()
        retire.assert_not_called()
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert len(entities) == 18
        assert {item.domain for item in entities} == {"sensor", "binary_sensor"}
        device_ids = {item.device_id for item in entities}
        assert len(device_ids) == 1
        t300_device = devices.async_get(device_ids.pop())
        assert t300_device.id != p2_device.id
        assert t300_device.identifiers == {(DOMAIN, "setup-t300")}
        assert t300_device.model == "PROXON T300"
        assert t300_device.sw_version == "0038"
        assert t300_device.via_device_id is None
        assert devices.async_get(p2_device.id).name == "Existing P2"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
