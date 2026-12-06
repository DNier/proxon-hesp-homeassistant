"""Entry-scoped T300 setup, with an explicit single-capability control opt-in."""

import asyncio
import hashlib
import ipaddress
import re

from homeassistant.components.modbus import async_get_temporary_unit, async_get_unit
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import ModbusError, ModbusSerialParams

from .const import (
    CONF_PROFILE,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_UNIT_ID,
    DEFAULT_T300_UNIT_ID,
    PROFILE_T300,
)
from .hesp.transport import NoSupportedData
from .t300 import T300Coordinator
from .t300_commands import WritePolicy
from .t300_write_guard import WriteGuardError

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]


def _platforms(coordinator):
    return (
        [*PLATFORMS, Platform.SWITCH]
        if "legionella_config" in getattr(coordinator, "control_capabilities", ())
        else PLATFORMS
    )


async def _close_link(unit, owner=None) -> None:
    """Finish releasing our old link before allowing a replacement setup.

    The native HA unload callback has a timeout. Explicitly disconnect the
    public unit while polling is revoked, then let that callback release its
    bookkeeping. Cancellation cannot turn an unfinished close into a handover.
    """
    close = owner.async_close if owner is not None else unit.disconnect
    task = asyncio.create_task(close())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if unit.connected is not False:
        raise UpdateFailed("T300 previous connection is not closed")
    if cancelled:
        raise asyncio.CancelledError


async def _close_owner(coordinator) -> None:
    await _close_link(coordinator.unit, getattr(coordinator, "control_owner", None))


def connection_params(host: str, port: int) -> ModbusSerialParams:
    """Use the already configured serial server; never configure its UART."""
    if ":" in host:
        host = f"[{ipaddress.IPv6Address(host.strip('[]'))}]"
    elif not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", host):
        raise ValueError("Invalid gateway hostname")
    return ModbusSerialParams(
        device=f"socket://{host}:{port}",
        framer="rtu",
        baudrate=19200,
        bytesize=8,
        parity="E",
        stopbits=1,
    )


def configure_unit(unit) -> None:
    """Bound reads and leave space between single-register messages."""
    unit.require_timeout(2.0)
    unit.set_message_spacing(0.1)


def command_guard_binding(entry: ConfigEntry, *, port_config=None) -> dict:
    """Bind a prepared ledger to the selected entry and normalized endpoint."""
    if entry.data.get(CONF_PROFILE) != PROFILE_T300:
        raise ValueError("t300_guard_profile_mismatch")
    host = entry.data[CONF_HOST] if port_config is None else port_config.host
    port = entry.data[CONF_PORT] if port_config is None else port_config.port
    unit_id = (
        entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID)
        if port_config is None
        else port_config.unit_id
    )
    params = connection_params(host.strip().lower(), port)
    return {
        "profile": PROFILE_T300,
        "entry_unique_id": entry.unique_id,
        "endpoint_sha256": hashlib.sha256(params.device.encode("ascii")).hexdigest(),
        "unit_id": unit_id,
    }


async def async_probe_t300(
    hass: HomeAssistant, host: str, port: int, unit_id: int
) -> None:
    """Check only the selected T300 profile, never scan a network or bus."""
    try:
        params = connection_params(host, port)
        async with async_get_temporary_unit(hass, params, unit_id) as unit:
            configure_unit(unit)
            software = await unit.read_input_registers(81, 1)
            bottom = await unit.read_input_registers(13, 1)
            middle = await unit.read_input_registers(14, 1)
    except ModbusError as err:
        raise OSError("T300 Modbus read failed") from err
    except ValueError as err:
        raise NoSupportedData("Invalid T300 gateway endpoint") from err
    if software != [38] or any(
        len(words) != 1 or type(words[0]) is not int or not 500 <= words[0] <= 1800
        for words in (bottom, middle)
    ):
        raise NoSupportedData("No supported T300 V3.8 read response")


async def async_setup_t300_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep the shared reader default; an opted-in owner handles all T300 I/O."""
    from .t300_control_setup import (
        ControlSetupError,
        async_load_control_guard,
        async_prepare_control_owner,
    )

    controls = {
        "legionella_config": entry.options.get(CONF_T300_LEGIONELLA_CONTROL, False),
        "clock_minute_qualification": entry.options.get(
            CONF_T300_CLOCK_MINUTE_QUALIFICATION, False
        ),
    }
    if any(type(value) is not bool for value in controls.values()):
        raise UpdateFailed("Invalid T300 control configuration")
    capabilities = frozenset(key for key, enabled in controls.items() if enabled)
    policy = WritePolicy(
        enabled=bool(capabilities),
        allowed_capabilities=capabilities,
    )

    def options_current():
        return controls == {
            "legionella_config": entry.options.get(CONF_T300_LEGIONELLA_CONTROL, False),
            "clock_minute_qualification": entry.options.get(
                CONF_T300_CLOCK_MINUTE_QUALIFICATION, False
            ),
        }

    try:
        owner = await async_prepare_control_owner(hass, entry, policy)
        readonly_guard = (
            await async_load_control_guard(hass, entry) if owner is None else None
        )
    except ControlSetupError, WriteGuardError:
        raise ConfigEntryError("T300 control history requires investigation") from None
    coordinator = None
    unit = None
    try:
        if not options_current():
            raise UpdateFailed("T300 control configuration changed during setup")
        if owner is None:
            unit = async_get_unit(
                hass,
                entry,
                connection_params(entry.data[CONF_HOST], entry.data[CONF_PORT]),
                entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
            )
            configure_unit(unit)
        else:
            await owner.async_start()
            unit = owner.port
        coordinator = T300Coordinator(hass, entry, unit)
        coordinator.control_owner = owner
        if owner is not None:
            coordinator.prepare_controls(owner.guard, owner.policy)
        elif readonly_guard is not None:
            coordinator.prepare_readonly_reconciliation(readonly_guard)
        await coordinator.async_config_entry_first_refresh()
        if not options_current():
            raise UpdateFailed("T300 control configuration changed during setup")
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(
            entry, _platforms(coordinator)
        )
    except BaseException as err:
        if coordinator is not None:
            coordinator.closing = True
            if getattr(coordinator, "commands", None) is not None:
                coordinator.commands.close()
        if unit is not None:
            await _close_link(unit, owner)
        elif owner is not None:
            await owner.async_close()
        if isinstance(err, ValueError):
            raise UpdateFailed("Invalid T300 connection configuration") from err
        raise
    entry.async_on_unload(entry.add_update_listener(async_update_t300_entry))
    return True


async def async_update_t300_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload only this T300 entry when its endpoint or unit is reconfigured."""
    runtime = entry.runtime_data
    runtime.closing = True
    commands = getattr(runtime, "commands", None)
    if commands is not None:
        commands.close()
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_t300_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """The shared API releases its unit automatically on successful entry unload."""
    # Revoke queued work before waiting behind an in-flight poll or command.
    # A refused unload may resume reads; revoked write intents stay revoked.
    entry.runtime_data.closing = True
    commands = getattr(entry.runtime_data, "commands", None)
    if commands is not None:
        commands.close()
    async with entry.runtime_data.operation_lock:
        await entry.runtime_data.acquisition.stop("entry_unload")
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, _platforms(entry.runtime_data)
    )
    if unloaded:
        async with entry.runtime_data.operation_lock:
            await _close_owner(entry.runtime_data)
    if not unloaded:
        entry.runtime_data.closing = False
    return unloaded
