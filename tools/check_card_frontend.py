"""Exercise the bundled cards in a temporary native HA frontend on loopback."""

import asyncio
import json
import socket
import struct
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.check_control_upgrade import (  # noqa: E402
    DOMAIN,
    LOCAL,
    _copy_sources,
    _entry,
)
from tools.check_p2_native import frame, telemetry  # noqa: E402
from tools.check_t300_native import WORDS, crc  # noqa: E402


async def run(root):
    peers = set()
    faults = []
    tasks = set()

    def guard(event, args):
        if event == "socket.connect" and args[1] not in peers:
            raise AssertionError("Only the two synthetic receivers are allowed")
        if event == "socket.bind" and args[1][0] != LOCAL:
            raise AssertionError("Only loopback listeners are allowed")
        if event == "socket.getaddrinfo" and args[0] != LOCAL:
            raise AssertionError("Unexpected name lookup")

    sys.addaudithook(guard)
    from homeassistant import bootstrap, config_entries, loader, setup
    from homeassistant.auth import auth_manager_from_config
    from homeassistant.components import onboarding
    from homeassistant.components.http.config import async_get_and_load_store
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.recorder import async_initialize_recorder

    _copy_sources(root, None)
    sys.path.insert(0, str(root))
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        port = sock.getsockname()[1]
    url = f"http://{LOCAL}:{port}"
    cards = [
        {"type": "custom:proxon-airflow-card"},
        {"type": "custom:proxon-t300-card"},
    ]
    view = {"path": "test", "title": "Offline", "cards": cards}
    (root / "cards.yaml").write_text(json.dumps({"views": [view]}))
    config = {
        "http": {"server_host": [LOCAL], "server_port": port},
        "lovelace": {
            "dashboards": {
                "test-cards": {
                    "mode": "yaml",
                    "title": "Cards",
                    "filename": "cards.yaml",
                }
            }
        },
        "frontend": {},
        "recorder": {"auto_purge": False, "commit_interval": 0},
        "persistent_notification": {},
        "brands": {},
        "history": {},
    }
    hass = HomeAssistant(str(root))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, config)
    await loader.async_get_custom_components(hass)
    assert await bootstrap.async_load_base_functionality(hass)
    hass.auth = await auth_manager_from_config(hass, [], [])
    owner = await hass.auth.async_create_user("Local frontend test", local_only=True)
    await onboarding.OnboardingStorage(
        hass, onboarding.STORAGE_VERSION, onboarding.STORAGE_KEY, private=True
    ).async_save({"done": onboarding.STEPS})
    from custom_components.proxon_hesp import const as c

    assert Path(c.__file__).is_relative_to(root)
    words = dict(WORDS)

    async def accept(reader, writer, *, panel):
        tasks.add(asyncio.current_task())
        try:
            if panel:
                while not reader.at_eof():
                    writer.write(
                        telemetry(3)
                        + frame(
                            "224000",
                            0x03B7,
                            struct.pack(
                                "<10h2x", 278, 210, 87, 42, 110, 75, 58, 244, 281, 451
                            ),
                        )
                    )
                    await writer.drain()
                    try:
                        data = await asyncio.wait_for(reader.read(1), timeout=2)
                    except TimeoutError:
                        continue
                    assert not data, "P2 command issued"
                    break
            else:
                while True:
                    query = await reader.readexactly(8)
                    unit, fc, address, count = struct.unpack(">BBHH", query[:6])
                    assert crc(query[:6]) == query[6:]
                    assert unit == 20 and fc in (3, 4) and count == 1
                    reply = bytes((20, fc, 2)) + words[fc, address].to_bytes(2, "big")
                    writer.write(reply + crc(reply))
                    await writer.drain()
        except asyncio.IncompleteReadError as error:
            if error.partial:
                faults.append("partial frame")
        except Exception as error:
            faults.append(repr(error))
        finally:
            writer.close()
            await writer.wait_closed()
            tasks.discard(asyncio.current_task())

    async with AsyncExitStack() as stack:
        try:
            setup.async_set_domains_to_be_loaded(hass, {*config, "labs", DOMAIN})
            async_initialize_recorder(hass)
            for name in (
                "http",
                "recorder",
                "history",
                "persistent_notification",
                "labs",
                "brands",
                "frontend",
                DOMAIN,
            ):
                assert await setup.async_setup_component(hass, name, config), name
            store = await async_get_and_load_store(hass)
            if store.pending is not None:
                await store.async_promote_pending()
            await hass.async_start()
            for name, profile in (("panel", c.PROFILE), ("tank", c.PROFILE_T300)):
                peer = await stack.enter_async_context(
                    await asyncio.start_server(
                        lambda r, w, p=name == "panel": accept(r, w, panel=p), LOCAL, 0
                    )
                )
                address = peer.sockets[0].getsockname()
                peers.add(address)
                data = {"host": LOCAL, "port": address[1], "profile": profile}
                if name == "tank":
                    data["unit_id"] = 20
                entry = _entry(config_entries, name, data, {})
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                assert entry.state is config_entries.ConfigEntryState.LOADED, name
            registry = er.async_get(hass)
            ids = [
                registry.async_get_entity_id("sensor", DOMAIN, unique)
                for unique in ("panel_temperature_fresh", "tank_tank_middle")
            ]
            assert [float(hass.states.get(eid).state) for eid in ids] == [4.2, 46.0]
            refresh = await hass.auth.async_create_refresh_token(
                owner, client_id=url + "/"
            )
            access = hass.auth.async_create_access_token(refresh, LOCAL)
            browser = await asyncio.create_subprocess_exec(
                "node",
                str(ROOT / "tools/check_card_frontend.cjs"),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            try:
                browser.stdin.write(
                    json.dumps({"url": url, "access": access, "ids": ids}).encode()
                    + b"\n"
                )
                await browser.stdin.drain()
                async with asyncio.timeout(90):
                    assert await browser.stdout.readline() == b"rename\n"
                    renamed = ["sensor.test_frischluft", "sensor.test_speicher"]
                    for old, new in zip(ids, renamed, strict=True):
                        registry.async_update_entity(old, new_entity_id=new)
                    await hass.async_block_till_done()
                    assert all(hass.states.get(old) is None for old in ids)
                    assert [float(hass.states.get(new).state) for new in renamed] == [
                        4.2,
                        46.0,
                    ]
                    browser.stdin.write(json.dumps(renamed).encode() + b"\n")
                    await browser.stdin.drain()
                    assert await browser.wait() == 0
                    print(
                        "HA frontend: both cards, four details, two renamed sensors."
                        " No control calls."
                    )
            finally:
                if browser.returncode is None:
                    browser.kill()
                    await browser.wait()
        finally:
            for entry in hass.config_entries.async_entries(DOMAIN):
                if entry.state is config_entries.ConfigEntryState.LOADED:
                    await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_stop(force=True)
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
    assert not faults, faults


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory(prefix="proxon-cards-") as directory:
        asyncio.run(run(Path(directory)))
