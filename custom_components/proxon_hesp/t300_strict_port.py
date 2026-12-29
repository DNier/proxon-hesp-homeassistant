"""Prepared exclusive T300 owner using only public tmodbus APIs.

Explicit control setup must close the former owner before starting this port.
The local reservation prevents duplicate instances for the
same configured endpoint; it cannot detect other masters or address aliases.
Errors/cancellation close the connection. SDK auto-reconnect stays disabled;
the caller may recover a failed link through the restricted read lifecycle.
In the reference strategy only the coordinator's bounded failed-cycle path may
reopen a link this port invalidated; it never repeats the failed request.
Neither reconnect nor this port clears an application's pending-write guard.
"""

import asyncio
import copy
import hashlib
import inspect
import ipaddress
import math
import re
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from modbus_connection import ModbusError, ModbusTimeoutError
from serialx import Parity, StopBits
from tenacity import AsyncRetrying, retry_never, stop_after_attempt, wait_none
from tmodbus import (
    AsyncModbusClient,
    AsyncRtuTransport,
    AsyncSmartTransport,
    create_async_rtu_client,
)
from tmodbus.exceptions import (
    InvalidResponseError,
    ModbusConnectionError,
    ModbusResponseError,
)
from tmodbus.pdu import WriteSingleRegisterPDU

from .const import T300_BLOCK_CONTROLS
from .t300_clock_qualification import MinuteIntent, clock_time_intent
from .t300_read_diagnostics import (
    BACKEND_INVOKED,
    LOCAL_REFUSAL,
    ReadDiagnostics,
    begin_read,
    mark_backend,
)
from .t300_reference import CLOCK_SNAPSHOT, COUNTER_SNAPSHOT, REFERENCE_RANGES
from .t300_settings import SETTINGS

REQUIRED_VERSIONS = {"tmodbus": "1.1.0", "modbus-connection": "4.12.8"}
_OWNERS: dict[tuple[str, int], weakref.ReferenceType] = {}


class StrictPortError(ModbusError):
    """Safe transport classification without exception text or response bytes."""

    def __init__(self, error_code: str, modbus_exception_code: int | None = None):
        self.error_code = error_code
        self.modbus_exception_code = modbus_exception_code
        super().__init__(error_code)


class StrictPortTimeoutError(ModbusTimeoutError):
    """A timeout is an unconfirmed outcome, not a reason to repeat a write."""

    error_code = "timeout"
    modbus_exception_code = None

    def __init__(self):
        super().__init__(self.error_code)


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid_{name}")
    return value


@dataclass(frozen=True, slots=True)
class StrictPortConfig:
    host: str
    port: int
    unit_id: int
    timeout_seconds: float = 2.0
    message_spacing_seconds: float = 0.1
    reference_control: str | None = None
    allowed_settings: frozenset[str] | None = None

    def __post_init__(self):
        if self.reference_control is not None and (
            type(self.reference_control) is not str
            or self.reference_control not in T300_BLOCK_CONTROLS.values()
        ):
            raise ValueError("invalid_reference_control")
        if self.reference_control == "combined":
            if (
                type(self.allowed_settings) is not frozenset
                or not self.allowed_settings
                or any(
                    type(key) is not str or key not in SETTINGS
                    for key in self.allowed_settings
                )
            ):
                raise ValueError("invalid_reference_permissions")
        elif self.allowed_settings is not None:
            raise ValueError("invalid_reference_permissions")
        if not isinstance(self.host, str) or not self.host or len(self.host) > 253:
            raise ValueError("invalid_host")
        host = self.host
        try:
            host = str(ipaddress.ip_address(host.strip("[]")))
        except ValueError:
            if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
                raise ValueError("invalid_host") from None
            host = host.lower()
        _integer(self.port, 1, 65535, "port")
        _integer(self.unit_id, 1, 247, "unit_id")
        for value, minimum, maximum, name in (
            (self.timeout_seconds, 0.01, 30, "timeout"),
            (self.message_spacing_seconds, 0, 1, "message_spacing"),
        ):
            if (
                type(value) not in (int, float)
                or not minimum <= value <= maximum
                or not math.isfinite(value)
            ):
                raise ValueError(f"invalid_{name}")
        object.__setattr__(self, "host", host)

    @property
    def device(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"socket://{host}:{self.port}"


def _require_versions(versions):
    if versions != REQUIRED_VERSIONS:
        raise StrictPortError("unsupported_runtime_version")


def _runtime_proof():
    versions = {}
    for package in REQUIRED_VERSIONS:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            raise StrictPortError("unsupported_runtime_version") from None
    _require_versions(versions)
    required = {
        "unit_id",
        "timeout",
        "auto_reconnect",
        "response_retry_strategy",
        "retry_on_device_busy",
        "retry_on_device_failure",
        "on_connection_lost",
    }
    if not required <= inspect.signature(create_async_rtu_client).parameters.keys():
        raise StrictPortError("unsupported_factory_api")
    for method in (
        "connect",
        "disconnect",
        "read_input_registers",
        "read_holding_registers",
        "write_single_register",
    ):
        if not inspect.iscoroutinefunction(getattr(AsyncModbusClient, method, None)):
            raise StrictPortError("unsupported_client_api")
    if not isinstance(
        inspect.getattr_static(AsyncModbusClient, "connected", None), property
    ):
        raise StrictPortError("unsupported_client_api")
    sources = {}
    for owner in (
        create_async_rtu_client,
        AsyncModbusClient,
        AsyncSmartTransport,
        AsyncRtuTransport,
        WriteSingleRegisterPDU,
    ):
        name = f"{owner.__module__}.{owner.__name__}"
        sources[name] = hashlib.sha256(
            Path(inspect.getfile(owner)).read_bytes()
        ).hexdigest()
    return {
        "versions": versions,
        "supporting_versions": {
            name: metadata.version(name) for name in ("serialx", "tenacity")
        },
        "source_sha256": sources,
        "response_attempt_limit": 1,
        "retry_on_device_busy": False,
        "retry_on_device_failure": False,
        "auto_reconnect": False,
        "serial": {"baudrate": 19200, "bytesize": 8, "parity": "E", "stopbits": 1},
    }


async def _settle(task):
    """Finish owned cleanup before propagating even repeated cancellation."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    try:
        result = task.result()
    except Exception:
        if cancelled:
            raise asyncio.CancelledError from None
        raise
    return result, cancelled


def _mapped(error):
    if isinstance(error, TimeoutError):
        return StrictPortTimeoutError()
    if isinstance(error, ModbusResponseError):
        code = error.error_code
        return StrictPortError("device_busy" if code == 6 else "device_exception", code)
    if isinstance(error, InvalidResponseError):
        return StrictPortError("invalid_response")
    if isinstance(error, (ModbusConnectionError, OSError)):
        return StrictPortError("connection_error")
    return StrictPortError("backend_error")


class T300StrictPort:
    """One exclusive connection; reads and FC06 share the same operation lock."""

    def __init__(
        self,
        config: StrictPortConfig,
        *,
        on_state_change: Callable[[str], None] | None = None,
        reference_read_only: bool = False,
        counter_snapshot_allowed: bool = True,
    ):
        if type(config) is not StrictPortConfig:
            raise ValueError("invalid_strict_port_config")
        if on_state_change is not None and not callable(on_state_change):
            raise ValueError("invalid_state_callback")
        if type(reference_read_only) is not bool:
            raise ValueError("invalid_reference_read_only")
        if config.reference_control and reference_read_only:
            raise ValueError("conflicting_reference_modes")
        self._config = config
        self._allowed_registers = {
            SETTINGS[key].address: SETTINGS[key]
            for key in config.allowed_settings or ()
        }
        # A retired clock profile becomes a reader without gaining the
        # counter snapshot previously reserved for the pure reference profile.
        self._counter_snapshot_allowed = (
            reference_read_only and counter_snapshot_allowed is True
        )
        self._reference_read_only = reference_read_only
        self._reference_firmware_attempted = False
        self._reference_firmware_verified = False
        self._clock_firmware_epoch: object | None = None
        # Package metadata and source hashes require disk I/O. Only verify
        # them in the worker used by _open_locked, before creating a client.
        self._proof = {}
        self._state = "new"
        self._closing = False
        self._client = None
        self._lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._close_revision = 0
        self._close_task = None
        self._on_state_change = on_state_change
        self.callback_failed = False
        self.cleanup_failed = False
        self.generation = 0
        self._read_observations = ReadDiagnostics()
        self._active_read = None

    @property
    def config(self) -> StrictPortConfig:
        return self._config

    @property
    def single_frame_writes_verified(self) -> bool:
        return bool(self._proof) and not self._reference_read_only

    @property
    def reference_read_only(self) -> bool:
        return self._reference_read_only

    @property
    def state(self) -> str:
        return self._state

    @property
    def connected(self) -> bool:
        return (
            self._state == "open"
            and not self._closing
            and self._client is not None
            and self._client.connected
        )

    @property
    def runtime_proof(self) -> dict:
        proof = copy.deepcopy(self._proof)
        if self._reference_read_only:
            proof["reference_read_only"] = True
            proof["reference_ranges"] = [list(item) for item in REFERENCE_RANGES]
            proof["firmware_request_limit"] = 1
            proof["firmware_request_limit_scope"] = "per_connection"
            proof["writes_allowed"] = False
            proof["reconnect_allowed"] = False
            proof["reopen_after_failed_cycle"] = True
        if self.config.reference_control:
            proof["reference_ranges"] = [list(item) for item in REFERENCE_RANGES]
            proof["write_registers"] = {
                "legionella_config": [25],
                "target_temperature": [0],
                "combined": sorted(self._allowed_registers),
            }[self.config.reference_control]
        return proof

    @property
    def read_diagnostics(self) -> dict:
        return self._read_observations.snapshot()

    def _state_changed(self, state):
        if state == self._state:
            return
        self._state = state
        if self._on_state_change is not None:
            try:
                self._on_state_change(state)
            except Exception:
                self.callback_failed = True

    def _connection_lost(self, _error):
        if not self._closing and self._state in {"opening", "open"}:
            context = (
                dict(self._active_read)
                if self._active_read
                else begin_read(None, None, None, "connection_lost")
            )
            context["stage"] = "connection_lost"
            self._read_observations.connection_lost(context, _error)
            self._state_changed("failed")

    def _claim(self):
        key = (self.config.host, self.config.port)
        owner = _OWNERS.get(key)
        if owner is not None and owner() is not None and owner() is not self:
            raise StrictPortError("endpoint_already_owned")
        _OWNERS[key] = weakref.ref(self)

    def _release(self):
        key = (self.config.host, self.config.port)
        owner = _OWNERS.get(key)
        if owner is not None and owner() is self:
            del _OWNERS[key]

    async def _disconnect_locked(self):
        if self._client is not None:
            await self._client.disconnect()
            if self._client.connected:
                raise StrictPortError("disconnect_incomplete")
            self._client = None

    async def _invalidate_locked(self):
        self._state_changed("failed")
        try:
            _, cancelled = await _settle(asyncio.create_task(self._disconnect_locked()))
            return cancelled
        except Exception:
            self.cleanup_failed = True
            return False

    async def _open_locked(self, is_current=None):
        self._proof = {}
        self._proof = await asyncio.to_thread(_runtime_proof)
        if self._closing or (is_current is not None and not is_current()):
            raise StrictPortError("port_closing")
        self._claim()
        self._close_task = None
        self._state_changed("opening")
        try:
            strategy = AsyncRetrying(
                retry=retry_never,
                stop=stop_after_attempt(1),
                wait=wait_none(),
                reraise=True,
            )
            self._client = create_async_rtu_client(
                self.config.device,
                unit_id=self.config.unit_id,
                timeout=float(self.config.timeout_seconds),
                wait_between_requests=float(self.config.message_spacing_seconds),
                auto_reconnect=False,
                response_retry_strategy=strategy,
                retry_on_device_busy=False,
                retry_on_device_failure=False,
                on_connection_lost=self._connection_lost,
                baudrate=19200,
                bytesize=8,
                parity=Parity.EVEN,
                stopbits=StopBits.ONE,
            )
            _, cancelled = await _settle(asyncio.create_task(self._client.connect()))
            if cancelled:
                raise asyncio.CancelledError
            if self._closing:
                await self._disconnect_locked()
                raise StrictPortError("port_closing")
            if not self._client.connected:
                raise StrictPortError("connection_not_open")
        except asyncio.CancelledError:
            await self._invalidate_locked()
            if self._client is None:
                self._release()
            raise
        except Exception as error:
            cancelled = await self._invalidate_locked()
            if self._client is None:
                self._release()
            if cancelled:
                raise asyncio.CancelledError from None
            if isinstance(error, StrictPortError):
                raise
            raise _mapped(error) from None
        self.generation += 1
        self._state_changed("open")

    async def start(self):
        async with self._lifecycle_lock:
            async with self._lock:
                if self._state != "new" or self._closing:
                    raise StrictPortError("explicit_reconnect_required")
                await self._open_locked()

    async def _close_owned(self):
        async with self._lifecycle_lock:
            async with self._lock:
                self._state_changed("closing")
                try:
                    await self._disconnect_locked()
                except Exception as error:
                    self._state_changed("failed")
                    if isinstance(error, StrictPortError):
                        raise
                    raise _mapped(error) from None
                self._release()
                self._state_changed("closed")

    async def close(self):
        self._close_revision += 1
        self._closing = True
        if self._state == "closed":
            return
        if self._close_task is None or self._close_task.done():
            self._close_task = asyncio.create_task(self._close_owned())
        _, cancelled = await _settle(self._close_task)
        if cancelled:
            raise asyncio.CancelledError

    async def disconnect(self):
        """Use the native read-unit cleanup shape without enabling reconnection."""
        await self.close()

    async def reconnect(self):
        """Explicitly replace a closed link; never repeat any prior operation."""
        if self._reference_read_only:
            raise StrictPortError("reference_read_only")
        await self._reconnect()

    async def reconnect_for_read(self, is_current=None):
        """Recover a failed live owner, never a deliberately closed connection."""
        if self._reference_read_only:
            raise StrictPortError("reference_read_only")
        await self._reconnect(read_recovery=True, is_current=is_current)

    async def reopen_after_failed_cycle(self, is_current=None):
        """Reference only: replace a link this port invalidated after an error.

        A deliberately closed port, failed cleanup or failed callback stays
        closed. The new connection allows one more firmware check, because the
        caller repeats it only until the first valid answer.
        """
        if not self._reference_read_only:
            raise StrictPortError("reference_reopen_not_allowed")
        await self._reconnect(
            read_recovery=True, is_current=is_current, reference_reopen=True
        )

    async def _reconnect(
        self, *, read_recovery=False, is_current=None, reference_reopen=False
    ):
        if self._reference_read_only and not reference_reopen:
            raise StrictPortError("reference_read_only")
        async with self._lifecycle_lock:
            if read_recovery and (
                self._closing
                or self.cleanup_failed
                or self.callback_failed
                or self._state not in {"open", "failed"}
                or self.connected
                or (is_current is not None and not is_current())
            ):
                raise StrictPortError("read_reconnect_not_allowed")
            if self._state == "new":
                raise StrictPortError("port_not_started")
            revision = self._close_revision
            self._closing = True
            async with self._lock:
                self._state_changed("closing")
                try:
                    _, cancelled = await _settle(
                        asyncio.create_task(self._disconnect_locked())
                    )
                except Exception as error:
                    self._state_changed("failed")
                    if isinstance(error, StrictPortError):
                        raise
                    raise _mapped(error) from None
                self._release()
                self._state_changed("closed")
                if cancelled:
                    raise asyncio.CancelledError
                if revision != self._close_revision:
                    raise StrictPortError("port_closing")
                if is_current is not None and not is_current():
                    raise StrictPortError("port_closing")
                self._closing = False
                await self._open_locked(is_current)
                if reference_reopen:
                    self._reference_firmware_attempted = False
                    self._reference_firmware_verified = False

    @property
    def reference_firmware_verified(self) -> bool:
        """I81 confirmed on this read-only connection, never a cached poll."""
        return self.connected and self._reference_firmware_verified

    @property
    def clock_firmware_epoch(self) -> object | None:
        """Track consecutive 0038 observations across polls, never authorize writes."""
        return self._clock_firmware_epoch

    def _require_open(self):
        if not self.connected:
            raise StrictPortError("port_not_open")

    async def _execute(self, operation, *, before_dispatch=None):
        if self._closing:
            raise StrictPortError("port_closing")
        async with self._lock:
            self._require_open()
            if before_dispatch is not None:
                # Wait under this owner's lock, before the final synchronous
                # decision. Keep the SDK limits unchanged. At 19200 8E1 the
                # 3.5-character RTU pause is just over 2 ms.
                await asyncio.sleep(max(0.003, self.config.message_spacing_seconds))
                self._require_open()
                before_dispatch()
            try:
                return await operation(self._client)
            except asyncio.CancelledError:
                await self._invalidate_locked()
                raise
            except Exception as error:
                if await self._invalidate_locked():
                    raise asyncio.CancelledError from None
                if isinstance(error, StrictPortError):
                    raise
                raise _mapped(error) from None

    async def _read(self, function, address, count, *, snapshot_check=None):
        _integer(address, 0, 65535, "address")
        blocks = self._reference_read_only or self.config.reference_control
        # Manual snapshots have fixed shapes and a final owner check.
        # Generic reads retain the original allowlist and length cap.
        snapshot = snapshot_check is not None
        if snapshot:
            request = (function, address, count)
            if not (
                (blocks and request == CLOCK_SNAPSHOT)
                or (self._counter_snapshot_allowed and request == COUNTER_SNAPSHOT)
            ):
                raise StrictPortError("reference_read_not_allowed")
        else:
            _integer(count, 1, 6 if blocks else 1, "count")
        firmware_read = (function, address, count) == (4, 81, 1)
        if (
            blocks
            and not snapshot
            and (function, address, count) not in REFERENCE_RANGES
            and not firmware_read
            and not (
                self.config.reference_control
                and (function, address, count) == (3, 39, 1)
            )
            and not (
                self.config.reference_control == "target_temperature"
                and (function, address, count) == (3, 0, 1)
            )
        ):
            raise StrictPortError("reference_read_not_allowed")
        if (
            self._reference_read_only
            and firmware_read
            and self._reference_firmware_attempted
        ):
            raise StrictPortError("reference_firmware_already_read")
        context = begin_read(function, address, count, "register_read")
        backend_invoked = False

        async def read(client):
            nonlocal backend_invoked
            if self._reference_read_only and firmware_read:
                # This check is repeated under the operation lock: concurrent
                # queued calls cannot perform a second firmware request.
                if self._reference_firmware_attempted:
                    raise StrictPortError("reference_firmware_already_read")
                self._reference_firmware_attempted = True
            method = (
                client.read_input_registers
                if function == 4
                else client.read_holding_registers
            )
            backend_invoked = True
            mark_backend(context)
            self._active_read = context
            words = await method(address, count)
            if (
                not isinstance(words, list)
                or len(words) != count
                or any(
                    type(word) is not int or not 0 <= word <= 65535 for word in words
                )
            ):
                raise StrictPortError("invalid_register_response")
            if firmware_read:
                # Polls reuse setup identity. An explicit I81 preflight can
                # contradict it even on the same connection in combined mode.
                if words != [38]:
                    self._clock_firmware_epoch = None
                elif self._clock_firmware_epoch is None:
                    self._clock_firmware_epoch = object()
                if self._reference_read_only:
                    self._reference_firmware_verified = words == [38]
            return list(words)

        try:
            words = await self._execute(read, before_dispatch=snapshot_check)
        except BaseException as error:
            io_state = BACKEND_INVOKED if backend_invoked else LOCAL_REFUSAL
            self._read_observations.record(context, io_state, error=error)
            try:
                error.t300_read_io_state = io_state
            except AttributeError, TypeError:
                pass  # A non-extensible exception must still propagate intact.
            raise
        else:
            self._read_observations.record(context, BACKEND_INVOKED)
            return words
        finally:
            if self._active_read is context:
                self._active_read = None

    async def read_input_registers(self, address: int, count: int) -> list[int]:
        return await self._read(4, address, count)

    async def read_holding_registers(self, address: int, count: int) -> list[int]:
        return await self._read(3, address, count)

    async def read_clock_words(self, check_current: Callable[[], None]) -> list[int]:
        """One explicit D06 block. Never used by polling."""
        return await self._read(*CLOCK_SNAPSHOT, snapshot_check=check_current)

    async def read_counter_words(self, check_current: Callable[[], None]) -> list[int]:
        """One fixed input block on the existing read-only connection."""
        return await self._read(*COUNTER_SNAPSHOT, snapshot_check=check_current)

    async def write_register_once(
        self,
        address: int,
        value: int,
        *,
        before_dispatch: Callable[[], None] | None = None,
    ) -> None:
        if self._reference_read_only:
            raise StrictPortError("reference_read_only")
        _integer(address, 0, 65535, "address")
        _integer(value, 0, 65535, "value")
        if self.config.reference_control == "combined":
            setting = self._allowed_registers.get(address)
            if (
                setting is None
                or not setting.valid_write(value)
                or not callable(before_dispatch)
            ):
                raise StrictPortError("reference_combined_only")
        if self.config.reference_control == "target_temperature" and (
            address != 0 or not 200 <= value <= 550 or before_dispatch is None
        ):
            raise StrictPortError("reference_menu_b_only")
        if self.config.reference_control == "legionella_config" and (
            address != 25 or value not in (0, 1)
        ):
            raise StrictPortError("reference_d04_only")

        # The base (non-reference) port also has no calendar write path.
        if 200 <= address <= 206:
            raise StrictPortError("calendar_write_not_allowed")

        await self._write_echo(address, value, before_dispatch)

    async def write_clock_once(
        self, plan: MinuteIntent, *, before_dispatch: Callable[[], None]
    ) -> None:
        """Only the explicit HA sync can set H200, H201 or the pair in one frame."""
        if (
            self._reference_read_only
            or self.config.reference_control != "combined"
            or not self.single_frame_writes_verified
            or type(plan) is not MinuteIntent
            or not callable(before_dispatch)
            or clock_time_intent(plan.before_words, *plan.target_words[:2]) != plan
        ):
            raise StrictPortError("calendar_write_not_allowed")
        if (
            plan.before_words[0] == plan.target_words[0]
            or plan.before_words[1] == plan.target_words[1]
        ):
            await self._write_echo(plan.address, plan.requested_raw, before_dispatch)
            return

        # No intermediate wrong time between two single-register writes.
        # tmodbus validates the echoed starting address and quantity.
        async def write_pair(client):
            count = await client.write_multiple_registers(
                200, list(plan.target_words[:2])
            )
            if type(count) is not int or count != 2:
                raise StrictPortError("invalid_write_echo")

        await self._execute(write_pair, before_dispatch=before_dispatch)

    async def _write_echo(self, address: int, value: int, before_dispatch):
        async def write(client):
            echoed = await client.write_single_register(address, value)
            if type(echoed) is not int or echoed != value:
                raise StrictPortError("invalid_write_echo")

        await self._execute(write, before_dispatch=before_dispatch)
