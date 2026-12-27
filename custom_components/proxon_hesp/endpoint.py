"""Local gateway ownership shared by setup and controls. Never resolve DNS."""

import re
from collections.abc import Mapping
from functools import lru_cache
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from .const import CONF_PROFILE, DOMAIN, PROFILE
from .p2_binding import binding_matches

type Endpoint = tuple[str, int]
_HISTORY_BLOCKED = f"{DOMAIN}.foreign_journals"
_NUMERIC_PART = re.compile(r"(?:[0-9]+|0x[0-9a-f]+)")


@lru_cache(maxsize=128)
def _possible_hosts(host: str) -> frozenset[str]:
    """Reserve numeric aliases even for restored entries that cannot write."""
    parts = host.split(".", 4)
    if len(parts) > 4 or not all(_NUMERIC_PART.fullmatch(p) for p in parts):
        return frozenset((host,))
    # Legacy IPv4 syntax packs the last number into the remaining octets.
    # A leading zero is octal on some systems and decimal on others. Compare
    # both interpretations locally, never choose one for the connection.
    targets = set()
    for leading_zero_base in (8, 10):
        try:
            numbers = [
                int(part, 16)
                if part.startswith("0x")
                else int(part, leading_zero_base if part.startswith("0") else 10)
                for part in parts
            ]
            head = bytes(numbers[:-1])
            packed = head + numbers[-1].to_bytes(4 - len(head), "big")
        except ValueError, OverflowError:
            continue
        targets.add(str(IPv4Address(packed)))
    return frozenset(targets)


def unambiguous(endpoint: Endpoint) -> bool:
    """Require dotted decimal for IPv4, retaining normal names and IPv6."""
    host, _ = endpoint
    return host in _possible_hosts(host)


def endpoint_key(data: Mapping[str, Any]) -> Endpoint | None:
    """Compare equivalent host spellings without changing a saved binding."""
    host, port = data.get(CONF_HOST), data.get(CONF_PORT)
    if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
        return None
    host = host.strip().lower()
    if not host.isascii() and ":" not in host:
        # Match Python's local hostname encoding, including alternate dots
        # and digits that can turn an apparent hostname into an IPv4 literal.
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None
    host = host.rstrip(".")
    if not host:
        return None
    if ":" in host:
        try:
            address = IPv6Address(host.removeprefix("[").removesuffix("]"))
        except ValueError:
            return None
        host = str(address.ipv4_mapped or address)
    return host, port


def overlaps(first: Endpoint, second: Endpoint) -> bool:
    """Include legacy numeric aliases when comparing stored assignments."""
    return first[1] == second[1] and (
        first == second or bool(_possible_hosts(first[0]) & _possible_hosts(second[0]))
    )


def endpoint_in_use(
    hass: HomeAssistant, endpoint: Endpoint, *, exclude: ConfigEntry | None = None
) -> bool:
    """Count even unloaded or disabled entries with potentially open journals."""
    for other in hass.config_entries.async_entries(DOMAIN, include_ignore=False):
        if other is exclude:
            continue
        key = endpoint_key(other.data)
        if key and overlaps(endpoint, key):
            return True
    return False


def history_blocked(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Use the setup result without waiting for disk I/O in a send window."""
    return entry.entry_id in hass.data.get(_HISTORY_BLOCKED, ())


def owns_endpoint(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Check current ownership on each send, independently of saved permissions."""
    endpoint = endpoint_key(entry.data)
    return (
        endpoint is not None
        and unambiguous(endpoint)
        and hass.config_entries.async_get_entry(entry.entry_id) is entry
        and (entry.data.get(CONF_PROFILE) != PROFILE or binding_matches(entry))
        and not history_blocked(hass, entry)
        and not endpoint_in_use(hass, endpoint, exclude=entry)
    )
