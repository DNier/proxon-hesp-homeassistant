"""Entry-scoped T300 setup with explicitly selected control profiles."""

import asyncio
import hashlib
import ipaddress
import re

from homeassistant.components.modbus import async_get_temporary_unit, async_get_unit
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import ModbusError, ModbusSerialParams

from .const import (
    CONF_PROFILE,
    CONF_T300_CLOCK_MINUTE_QUALIFICATION,
    CONF_T300_CONTROL_GUARD_CREATED,
    CONF_T300_LEGIONELLA_CONTROL,
    CONF_T300_REFERENCE_STOPPED,
    CONF_UNIT_ID,
    DEFAULT_T300_UNIT_ID,
    PROFILE_T300,
    T300_BLOCK_CONTROLS,
    T300_BLOCK_STRATEGIES,
)
from .hesp.transport import NoSupportedData
from .t300 import T300Coordinator, _ReadingNotAllowed
from .t300_commands import WritePolicy
from .t300_reference import (
    REFERENCE_SPACING_SECONDS,
    REFERENCE_TIMEOUT_SECONDS,
    read_strategy,
)
from .t300_settings import SETTINGS
from .t300_write_guard import WriteGuardError
from .t300_write_plan import WriteRange

# Menu B observed on the reference controller 0038. This is not the D01 range.
_MENU_B = SETTINGS["target_temperature"]
MENU_B_0038 = WriteRange(
    _MENU_B.minimum / _MENU_B.scale,
    _MENU_B.maximum / _MENU_B.scale,
    _MENU_B.step / _MENU_B.scale,
    _MENU_B.source_id,
)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]


def _platforms(coordinator):
    capabilities = getattr(coordinator, "control_capabilities", ())
    platforms = list(PLATFORMS)
    if "legionella_config" in capabilities:
        platforms.append(Platform.SWITCH)
    if "target_temperature" in capabilities:
        platforms.append(Platform.NUMBER)
    return platforms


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
    stopped = entry.options.get(CONF_T300_REFERENCE_STOPPED, False)
    if type(stopped) is not bool:
        raise ConfigEntryError("Invalid T300 reference stop marker")
    if stopped:
        raise ConfigEntryError(
            "T300 reference reading is stopped; disable the entry and explicitly reset"
        )
    try:
        strategy = read_strategy(entry.options)
    except ValueError as err:
        raise ConfigEntryError("Invalid T300 read strategy") from err
    if strategy in T300_BLOCK_STRATEGIES:
        control = T300_BLOCK_CONTROLS.get(strategy)
        if (
            control == "legionella_config"
            and entry.options.get(CONF_T300_LEGIONELLA_CONTROL) is not True
        ):
            raise ConfigEntryError("D04 control requires explicit permission")
        if (
            control == "clock_minute_qualification"
            and entry.options.get(CONF_T300_CLOCK_MINUTE_QUALIFICATION) is not True
        ):
            raise ConfigEntryError("D06 qualification requires explicit permission")
        return await _async_setup_reference_entry(hass, entry, control=control)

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
    endpoint = entry.unique_id, entry.title, dict(entry.data)

    def options_current():
        try:
            same_strategy = read_strategy(entry.options) == strategy
        except ValueError:
            return False
        return (
            same_strategy
            and not hass.is_stopping
            and entry.disabled_by is None
            and entry.options.get(CONF_T300_REFERENCE_STOPPED, False) is False
            and endpoint == (entry.unique_id, entry.title, dict(entry.data))
            and controls
            == {
                "legionella_config": entry.options.get(
                    CONF_T300_LEGIONELLA_CONTROL, False
                ),
                "clock_minute_qualification": entry.options.get(
                    CONF_T300_CLOCK_MINUTE_QUALIFICATION, False
                ),
            }
        )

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
        if not options_current():
            raise UpdateFailed("T300 control configuration changed during setup")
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


class _SetupStopping(ConfigEntryError):
    """HA stopped setup without a device or configuration fault."""


async def _async_setup_reference_entry(
    hass: HomeAssistant, entry: ConfigEntry, *, control: str | None
) -> bool:
    """Let HA retry a cleanly closed gateway or an opted-in first read.

    The read-only profile never prepares a writer, even with a saved control opt-in.
    """
    from .t300_control_setup import (
        async_load_control_guard,
        async_prepare_control_owner,
    )
    from .t300_strict_port import (
        StrictPortConfig,
        StrictPortError,
        StrictPortTimeoutError,
        T300StrictPort,
    )

    options = dict(entry.options)
    initial = entry.unique_id, entry.title, dict(entry.data), options
    coordinator = None
    unit = None
    owner = None
    published = False
    opening = False

    def ensure_current():
        if (
            entry.disabled_by is not None
            or hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or entry.state is not ConfigEntryState.SETUP_IN_PROGRESS
            or initial
            != (entry.unique_id, entry.title, dict(entry.data), dict(entry.options))
            or (published and getattr(entry, "runtime_data", None) is not coordinator)
        ):
            raise ConfigEntryError("T300 reference setup changed; reader stopped")
        if hass.is_stopping:
            raise _SetupStopping("T300 setup interrupted by HA shutdown")

    try:
        ensure_current()
        if control is not None:
            capabilities = (
                frozenset(SETTINGS) if control == "combined" else frozenset({control})
            )
            policy = WritePolicy(
                enabled=True,
                allowed_capabilities=capabilities,
                temperature_range=MENU_B_0038
                if "target_temperature" in capabilities
                else None,
            )
            owner = await async_prepare_control_owner(hass, entry, policy)
            unit = owner.port
            guard = owner.guard
            # Creating the journal can set this one internal marker on first use.
            options[CONF_T300_CONTROL_GUARD_CREATED] = True
        else:
            guard = await async_load_control_guard(hass, entry)
            ensure_current()
            unit = T300StrictPort(
                StrictPortConfig(
                    entry.data[CONF_HOST].strip().lower(),
                    entry.data[CONF_PORT],
                    entry.data.get(CONF_UNIT_ID, DEFAULT_T300_UNIT_ID),
                    timeout_seconds=REFERENCE_TIMEOUT_SECONDS,
                    message_spacing_seconds=REFERENCE_SPACING_SECONDS,
                ),
                reference_read_only=True,
            )
        ensure_current()
        opening = True
        if owner is None:
            await unit.start()
        else:
            await owner.async_start()
        opening = False
        ensure_current()
        coordinator = T300Coordinator(hass, entry, unit)
        coordinator.control_owner = owner
        coordinator.reference_guard = guard
        if owner is not None:
            coordinator.prepare_controls(guard, owner.policy)
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady as error:
            # HA wraps a lifecycle refusal between two blocks. Only reclassify
            # that refusal, never an actual failed response during shutdown.
            if isinstance(error.__cause__, _ReadingNotAllowed) and hass.is_stopping:
                ensure_current()
            raise
        ensure_current()
        entry.runtime_data = coordinator
        published = True
        await hass.config_entries.async_forward_entry_setups(
            entry, _platforms(coordinator)
        )
        ensure_current()
    except BaseException as err:
        if coordinator is not None:
            coordinator.closing = True
            if getattr(coordinator, "commands", None) is not None:
                coordinator.commands.close()
        retry_connect = (
            (
                opening
                and isinstance(err, (StrictPortTimeoutError, StrictPortError))
                and err.error_code
                in {"timeout", "connection_error", "connection_not_open"}
            )
            or (
                not published
                and coordinator is not None
                and coordinator.reference_retry_pending
            )
        ) and not (unit.cleanup_failed or unit.callback_failed)
        latch_error = None
        interrupted = isinstance(err, (asyncio.CancelledError, _SetupStopping))
        if not retry_connect and not interrupted:
            try:
                _latch_reference_stop(hass, entry)
            except Exception as stop_error:
                latch_error = stop_error
        try:
            if unit is not None:
                await _close_link(unit, owner)
                if unit.cleanup_failed or unit.callback_failed:
                    raise UpdateFailed("T300 reference transport cleanup failed")
        except BaseException as cleanup_error:
            if retry_connect or interrupted:
                _latch_reference_stop(hass, entry)
            if isinstance(err, asyncio.CancelledError) or isinstance(
                cleanup_error, asyncio.CancelledError
            ):
                raise asyncio.CancelledError from None
            raise ConfigEntryError(
                "T300 reference setup stopped; connection cleanup incomplete"
            ) from cleanup_error
        if interrupted:
            raise
        if latch_error is not None:
            raise ConfigEntryError(
                "T300 reference setup stopped; stop marker could not be saved"
            ) from latch_error
        if retry_connect:
            ensure_current()
            if not opening:
                raise ConfigEntryNotReady("T300 first read unavailable") from err
            raise ConfigEntryNotReady(
                f"T300 gateway unavailable before the first register read "
                f"({err.error_code})"
            ) from err
        raise ConfigEntryError(
            "T300 reference setup stopped; explicit retry required"
        ) from err
    entry.async_on_unload(entry.add_update_listener(async_update_t300_entry))
    return True


def _latch_reference_stop(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep the stop across reloads without changing guards or enabling entries."""
    if (
        hass.config_entries.async_get_entry(entry.entry_id) is entry
        and entry.options.get(CONF_T300_REFERENCE_STOPPED) is not True
    ):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_T300_REFERENCE_STOPPED: True}
        )


async def async_update_t300_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload only this T300 entry when its endpoint or unit is reconfigured."""
    if entry.disabled_by is not None or entry.state is not ConfigEntryState.LOADED:
        return
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return
    if getattr(runtime, "uses_reference_blocks", False) and (
        getattr(runtime, "reference_stopped", False)
        or entry.options.get(CONF_T300_REFERENCE_STOPPED) is True
    ):
        return
    runtime.closing = True
    commands = getattr(runtime, "commands", None)
    if commands is not None:
        commands.close()
    if (
        entry.disabled_by is not None
        or entry.state is not ConfigEntryState.LOADED
        or getattr(entry, "runtime_data", None) is not runtime
    ):
        return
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
