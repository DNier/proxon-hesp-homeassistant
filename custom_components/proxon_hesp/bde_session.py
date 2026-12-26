"""One explicit P2 operation on the current receiver, with no background queue."""

import asyncio
import time
from select import select

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError

from .bde_controls import bde_current_value, bde_operating_conditions, bde_permissions
from .const import BDE_CONTROL_OPTIONS, DOMAIN, PROFILE
from .hesp.bde_transaction import TIMEOUT, BdeTransaction


def _error(reason: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=f"bde_control_{reason}"
    )


class BdeSession:
    """Bind the transaction lifetime to one connection and one authorization."""

    def __init__(self, runtime, reference: bool) -> None:
        self.runtime = runtime
        self.reference = reference and runtime.profile == PROFILE
        self.entry = None
        self.permissions = frozenset()
        self.pending = None
        self._action = self._writer = None
        self.attempted = self.confirmed = self.sent_bytes = 0
        self.status = "idle"
        self.last_key = None
        self._set_started = False

    def configure(self, permissions: frozenset[str]) -> None:
        granted = (
            frozenset(BDE_CONTROL_OPTIONS).intersection(permissions)
            if self.reference
            else frozenset()
        )
        if self.permissions != granted:
            self.abort()
        self.permissions = granted

    def _allowed(self, key: str) -> bool:
        rt, entry = self.runtime, self.entry
        return (
            self.reference
            and rt.profile == PROFILE
            and key in self.permissions
            and entry is not None
            and entry.state is ConfigEntryState.LOADED
            and getattr(entry, "runtime_data", None) is rt
            and key in bde_permissions(entry)
            and (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
            == (rt.host, rt.port)
            and rt.connected
            and rt.writer is not None
            and not rt.writer.is_closing()
            and rt._clock_pending is None
        )

    def abort(self, key: str | None = None) -> None:
        """Stop the current operation, optionally only for its owning control."""
        if key is not None and key != self.last_key:
            return
        if self.pending is not None and not self.pending.done():
            self.pending.set_result(False)

    async def execute(self, key: str, value) -> None:
        try:
            action = BdeTransaction(key, value, time.monotonic())
        except ValueError as exc:
            raise _error("invalid") from exc
        if self.pending is not None or not self._allowed(key):
            raise _error("busy")
        current = bde_current_value(self.runtime, key)
        if current is None:
            raise _error("unavailable")
        if current == value:
            return

        self._writer = self.runtime.writer
        self._action = action
        self.last_key = key
        self._set_started = False
        self.pending = asyncio.get_running_loop().create_future()
        self.status = "pending"
        try:
            try:
                async with asyncio.timeout(TIMEOUT):
                    if await self.pending:
                        self.confirmed += 1
                        self.status = "confirmed"
                        return
            except TimeoutError:
                pass
            raise _error("unconfirmed" if self._set_started else "aborted")
        finally:
            if self.status == "pending":
                self.status = "unconfirmed" if self._set_started else "aborted"
            self._writer = self._action = self.pending = None
            self.runtime._notify_diagnostics()

    def feed(self, data: bytes) -> None:
        """Never await between receiving an isolated trigger and using its slot."""
        if self.pending is None or self.pending.done():
            return
        now = time.monotonic()
        writer, action = self._writer, self._action
        try:
            if self.runtime.writer is not writer or not self._allowed(action.key):
                self.abort()
                return
            if not bde_operating_conditions(self.runtime, action.key):
                self.abort()
                return
            frame = action.feed(data, now)
            if action.confirmed:
                self.pending.set_result(True)
                return
            if frame is None:
                return
            # A zero-time readiness check consumes no bytes. Refuse when
            # another frame is already queued or output could be deferred.
            sock = writer.get_extra_info("socket")
            if (
                sock is None
                or select([sock], [sock], [sock], 0) != ([], [sock], [])
                or writer.transport.get_write_buffer_size() != 0
                or not 0 <= time.monotonic() - now < 0.0015
            ):
                self.abort()
                return
            if frame[0] == 0x31:
                self._set_started = True
                self.attempted += 1
            writer.write(frame)
            self.sent_bytes += len(frame)
            self.runtime.application_bytes_sent += len(frame)
            if writer.transport.get_write_buffer_size():
                # Drop deferred output instead of flushing into another slot.
                self.abort()
                writer.transport.abort()
        except ValueError, OSError, RuntimeError, AttributeError, TypeError:
            self.abort()

    def diagnostics(self) -> dict:
        return {
            "enabled": sorted(self.permissions),
            "last_setting": self.last_key,
            "status": self.status,
            "settings_attempted": self.attempted,
            "settings_confirmed": self.confirmed,
            "bytes_sent": self.sent_bytes,
        }
