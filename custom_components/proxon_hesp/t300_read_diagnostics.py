"""Bounded runtime read observations; no I/O, retries or exception text.

API/backend invocation is not proof of an electrical frame. Explicit local
strict-port refusals are retained separately and never replace a real failure.
Reloading the owner resets these observations; this is not a durable journal.
"""

import copy
import re
import time
from datetime import UTC, datetime
from enum import IntEnum

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_MODULES = (
    "builtins",
    "asyncio",
    "tmodbus",
    "serialx",
    "modbus_connection",
    "homeassistant.helpers.update_coordinator",
    "custom_components.proxon_hesp",
)
_CODES = frozenset(
    {
        "timeout",
        "device_busy",
        "device_exception",
        "invalid_response",
        "connection_error",
        "backend_error",
        "invalid_register_response",
        "port_not_open",
        "port_closing",
        "connection_lost",
        "cancelled",
        "invalid_single_register_response",
    }
)
LOCAL_REFUSAL = "strict_local_refusal"
BACKEND_INVOKED = "strict_backend_invoked"
UNKNOWN_IO = "reader_api_invoked_io_unknown"


def exception_chain(error: BaseException | None) -> list[dict]:
    """Keep public class/code/errno only; never args, messages, bytes or paths.

    Context remains labelled even when suppressed for display by ``from None``;
    it is not silently promoted into an explicit causal relationship.
    """
    if not isinstance(error, BaseException):
        return []
    result, seen, relation = [], set(), "raised"
    while error is not None and id(error) not in seen and len(result) < 6:
        seen.add(id(error))
        cls = type(error)
        trusted = any(
            cls.__module__ == prefix or cls.__module__.startswith(prefix + ".")
            for prefix in _MODULES
        )
        name = (
            cls.__name__ if trusted and _NAME.fullmatch(cls.__name__) else "Exception"
        )
        row = {"type": name, "relation": relation}
        for attribute in (
            "error_code",
            "modbus_exception_code",
            "function_code",
            "errno",
        ):
            try:
                value = getattr(error, attribute, None)
            except Exception:
                value = None
            maximum = 4095 if attribute == "errno" else 255
            if attribute == "error_code" and type(value) is str and value in _CODES:
                row[attribute] = value
            elif (
                type(value) is int or isinstance(value, IntEnum)
            ) and 0 <= value <= maximum:
                row[attribute] = int(value)
        result.append(row)
        if error.__cause__ is not None:
            error, relation = error.__cause__, "cause"
        else:
            suppressed = error.__suppress_context__
            error, relation = (
                error.__context__,
                "suppressed_context" if suppressed else "context",
            )
    return result


def error_code(error: BaseException) -> str:
    chain = exception_chain(error)
    for row in chain:
        value = row.get("error_code")
        if type(value) is str:
            return value
    if isinstance(error, TimeoutError):
        return "timeout"
    if type(error).__name__ == "CancelledError":
        return "cancelled"
    return "backend_error"


def begin_read(
    function,
    address,
    count,
    stage,
    *,
    poll_id=None,
    started_utc=None,
    started_monotonic_ns=None,
):
    return {
        "function": function,
        "address": address,
        "count": count,
        "stage": stage,
        "poll_id": poll_id,
        "request_start_utc": (started_utc or datetime.now(UTC)).isoformat(),
        "request_start_monotonic_ns": (
            time.monotonic_ns()
            if started_monotonic_ns is None
            else started_monotonic_ns
        ),
    }


def mark_backend(context):
    context["backend_start_utc"] = datetime.now(UTC).isoformat()
    context["backend_start_monotonic_ns"] = time.monotonic_ns()


class ReadDiagnostics:
    """A fixed number of observations; subsequent local failures only count."""

    def __init__(self):
        self.first_failure = self.last_failure = None
        self.first_connection_loss = self.last_connection_loss = None
        self.last_local_refusal = self.last_successful_read = None
        self.failure_count = self.local_refusal_count = self.success_count = 0

    def record(self, context, io_state, *, error=None, code=None):
        now = time.monotonic_ns()
        row = dict(context)
        row.update(
            request_end_utc=datetime.now(UTC).isoformat(),
            request_end_monotonic_ns=now,
            duration_ns=now - context["request_start_monotonic_ns"],
            io_state=io_state,
            backend_invoked=True
            if io_state == BACKEND_INVOKED
            else False
            if io_state == LOCAL_REFUSAL
            else None,
            wire_frame_available=False,
        )
        if error is None and code is None:
            self.success_count += 1
            self.last_successful_read = row
        else:
            row["error_code"] = code or error_code(error)
            row["exception_chain"] = exception_chain(error)
            if io_state == LOCAL_REFUSAL:
                self.local_refusal_count += 1
                self.last_local_refusal = row
            else:
                self.failure_count += 1
                if self.first_failure is None:
                    self.first_failure = row
                self.last_failure = row
        return copy.deepcopy(row)

    def connection_lost(self, context, error):
        row = self.record(
            context, "transport_callback", error=error, code="connection_lost"
        )
        if self.first_connection_loss is None:
            self.first_connection_loss = row
        self.last_connection_loss = row

    def snapshot(self):
        return copy.deepcopy(
            {
                "scope": "runtime_owner; resets_on_reload; API_times_not_wire_times",
                "first_failure": self.first_failure,
                "last_failure": self.last_failure,
                "first_connection_loss": self.first_connection_loss,
                "last_connection_loss": self.last_connection_loss,
                "last_local_refusal": self.last_local_refusal,
                "last_successful_read": self.last_successful_read,
                # Callback and read exception can describe the same incident.
                "failure_observation_count": self.failure_count,
                "local_refusal_count": self.local_refusal_count,
                "success_count": self.success_count,
            }
        )
