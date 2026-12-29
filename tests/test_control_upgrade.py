"""Recorder verification must notice damaged gaps as well as missing readings."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.core import SupportsResponse

from tools import check_control_upgrade as upgrade
from tools.check_control_upgrade import _history


def test_temperature_statistics_follow_the_registered_entity():
    result = {
        "history": {"p2": "sensor.count", "t300": "sensor.store"},
        "entities": {
            "sensor.count": ["a", "control_counter_02d4"],
            "sensor.other": ["b", "other_room_temperature"],
            "sensor.renamed": ["c", "control_room_temperature"],
        },
    }
    assert upgrade._temperature_probes(result) == {
        "sensor.renamed": 21.0,
        "sensor.store": 46.0,
    }


@pytest.fixture
def stats_db(tmp_path):
    with closing(sqlite3.connect(tmp_path / "home-assistant_v2.db")) as db:
        db.executescript(
            """
            CREATE TABLE statistics_meta (
                id INTEGER PRIMARY KEY, statistic_id TEXT, source TEXT,
                unit_of_measurement TEXT, mean_type INTEGER
            );
            INSERT INTO statistics_meta VALUES (5, 'sensor.room', 'recorder', '°C', 1);
            """
        )
        for table, step in (("statistics", 3600), ("statistics_short_term", 300)):
            db.execute(
                f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, metadata_id INTEGER,"
                " start_ts REAL, mean REAL, min REAL)"
            )
            db.executemany(
                f"INSERT INTO {table} (metadata_id, start_ts, mean, min)"
                " VALUES (5, ?, ?, ?)",
                [(t, 21 + t // 3600, 20.5 + t // 3600) for t in range(0, 7200, step)],
            )
        db.commit()
        yield db


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE statistics_meta SET unit_of_measurement = '°F'",
        "UPDATE statistics_meta SET statistic_id = 'sensor.new'",
        "UPDATE statistics_meta SET mean_type = 0",
        "DELETE FROM statistics_short_term WHERE id = 12",
        "UPDATE statistics_short_term SET metadata_id = 7 WHERE id = 1",
        "UPDATE statistics_short_term SET mean = 19 WHERE id = 10",
        "DELETE FROM statistics WHERE id = 2",
        "UPDATE statistics SET min = 5 WHERE id = 2",
        "UPDATE statistics SET start_ts = 10 WHERE id = 1",
    ],
)
def test_statistics_can_grow_but_not_lose_or_rewrite_rows(tmp_path, stats_db, change):
    previous = {}
    probes = {"sensor.room": 21.0}
    upgrade._statistics_history(tmp_path, probes, previous)
    stats_db.execute("INSERT INTO statistics VALUES (3, 5, 7200, 26, 25)")
    stats_db.commit()
    upgrade._statistics_history(tmp_path, probes, previous)
    assert len(previous["sensor.room"]["statistics"]) == 3
    before = previous.copy()
    stats_db.execute(change)
    stats_db.commit()
    with pytest.raises(AssertionError):
        upgrade._statistics_history(tmp_path, probes, previous)
    assert previous == before


@pytest.mark.parametrize("table", ["statistics", "statistics_short_term"])
def test_missing_statistics_at_baseline_fail(tmp_path, stats_db, table):
    stats_db.execute(f"DELETE FROM {table} WHERE id = 1")
    stats_db.commit()
    with pytest.raises(AssertionError):
        upgrade._statistics_history(tmp_path, {"sensor.room": 21.0}, {})


def test_paired_control_round_trips_alone_and_at_the_end_of_all_runs():
    assert upgrade._cases(["--forward"]) == [{"device": "rooms", "forward_only": True}]
    assert upgrade._cases(["--from-0190"]) == [{"control_case": "from_0190"}]
    assert upgrade._cases(["--from-0240"]) == [{"control_case": "from_0240"}]
    assert upgrade._cases([]) == [{"basic": True}, {"basic": False}]
    assert upgrade._cases(["--all"]) == [
        {"basic": True},
        {"basic": False},
        {"device": "paired", "fresh": True},
        {"device": "rooms"},
        {"device": "p2", "fresh": True},
        {"device": "p2", "fresh": False},
        {"device": "t300", "fresh": True},
        {"device": "t300", "fresh": False},
        {"control_case": "from_0190"},
        {"control_case": "from_0240"},
    ]


@pytest.mark.parametrize(
    "stage", ["before", "upgrade", "rollback", "return", "restart"]
)
@pytest.mark.parametrize("field", ["observe_readiness", "observe_boost_sequence"])
def test_schema_checks_both_flags_and_rejects_even_false_after_rollback(stage, field):
    extended = stage in ("upgrade", "return", "restart")
    fields = {vol.Required("config_entry_id"): str}
    if extended:
        fields.update({"observe_readiness": bool, "observe_boost_sequence": bool})
    service = SimpleNamespace(
        schema=vol.Schema(fields), supports_response=SupportsResponse.ONLY
    )
    upgrade._check_timing_schema(service, "panel", stage)
    # Missing a new option or accepting just False in the old version both fail.
    if extended:
        fields.pop(field)
    else:
        fields[field] = vol.In([False])
    service.schema = vol.Schema(fields)
    with pytest.raises(AssertionError):
        upgrade._check_timing_schema(service, "panel", stage)


@pytest.mark.parametrize("extra", ["--all", "--fresh-pair", "--single-device", "HEAD"])
def test_0190_rejects_mixed_selections_and_arbitrary_refs(extra):
    with pytest.raises(SystemExit) as exc:
        upgrade._cases(["--from-0190", extra])
    assert exc.value.code == 2


@pytest.mark.parametrize("ref", ["HEAD", "v0.19.0", "f9465e9", "0" * 40, "", "../"])
def test_only_pinned_source_objects_are_accepted(tmp_path, ref, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("untrusted ref reached git")

    monkeypatch.setattr(upgrade.subprocess, "check_output", unexpected)
    with pytest.raises(ValueError, match="Unsupported upgrade baseline"):
        upgrade._copy_sources(tmp_path, ref)


def test_0190_uses_original_commit_even_if_a_git_replacement_exists(
    tmp_path, monkeypatch
):
    class ArchiveRequested(Exception):
        pass

    def inspect(command, *, cwd):
        assert command == [
            "git",
            "--no-replace-objects",
            "archive",
            "f9465e9e2cf2f40f7e5a82e0d34dbc14cbedccce",
            "custom_components/proxon_hesp",
        ]
        assert cwd == upgrade.ROOT
        raise ArchiveRequested

    monkeypatch.setattr(upgrade.subprocess, "check_output", inspect)
    with pytest.raises(ArchiveRequested):
        upgrade._copy_sources(tmp_path, upgrade.CONTROL_BASE)


def test_0190_must_already_have_the_original_panel_binding():
    data = {"profile": "p2", "host": "127.0.0.1", "port": 2345}
    previous = {"config": [["entry", "panel", 2, 1, data, None]], "panel_options": {}}
    with pytest.raises(KeyError):
        upgrade._check_binding(previous, already_bound=True)
    upgrade._check_binding(previous, already_bound=False)
    pin = previous["panel_options"]["p2_reference_binding"]
    upgrade._check_binding(previous, already_bound=True)
    data["port"] += 1
    with pytest.raises(AssertionError):
        upgrade._check_binding(previous, already_bound=True)
    assert previous["panel_options"]["p2_reference_binding"] == pin


def _create_recorder(db):
    db.executescript(
        """
        CREATE TABLE states_meta (metadata_id INTEGER PRIMARY KEY, entity_id TEXT);
        CREATE TABLE states (
            state_id INTEGER PRIMARY KEY, state TEXT, metadata_id INTEGER,
            last_updated_ts REAL, last_changed_ts REAL, last_reported_ts REAL,
            old_state_id INTEGER, attributes_id INTEGER, context_id_bin BLOB
        );
        CREATE TABLE state_attributes (
            attributes_id INTEGER PRIMARY KEY, hash INTEGER, shared_attrs TEXT
        );
        """
    )


@pytest.mark.parametrize(
    ("name", "expected", "transient"),
    [
        ("p2", "101", "0"),
        ("t300", "46.1", "0"),
        ("fan", "3", "4"),
        ("bottom", "44", "43.5"),
    ],
)
def test_correct_final_reading_cannot_hide_a_spurious_value(
    tmp_path, name, expected, transient
):
    stage = "return" if name == "bottom" else "upgrade"
    ids = {name: "sensor.sample"}
    history = {}
    with closing(sqlite3.connect(tmp_path / "home-assistant_v2.db")) as db:
        _create_recorder(db)
        db.execute("INSERT INTO states_meta VALUES (5, 'sensor.sample')")
        db.executemany(
            "INSERT INTO states (state, metadata_id) VALUES (?, 5)",
            [(transient,), ("unknown",), (expected,), (None,)],
        )
        db.commit()
        with pytest.raises(AssertionError, match=name):
            _history(tmp_path, ids, 1, history, stage)
        assert history == {}
        db.execute("UPDATE states SET state = ? WHERE state_id = 1", (expected,))
        db.commit()
        _history(tmp_path, ids, 1, history, stage)


@pytest.mark.parametrize(
    ("key", "prior", "changed"),
    [
        (
            "tank_options",
            {"t300_control_guard_created": True},
            {"t300_control_guard_created": 1},
        ),
        ("entities", {"sensor.p2": ["id", False]}, {"sensor.p2": ["id", 0]}),
        ("config", [["entry", {"unit_id": 20}]], [["entry", {"unit_id": 20.0}]]),
    ],
)
def test_registry_requires_unchanged_json_types(key, prior, changed):
    with pytest.raises(AssertionError):
        upgrade._verify_registry({key: prior}, {key: changed})


@pytest.mark.parametrize("later", [None, "unavailable", "unknown", "on", "off"])
def test_withdrawn_switch_keeps_its_history_but_cannot_resume(tmp_path, later):
    """The registry may retain just the old stream or append unavailable rows."""
    ids = {"boost": "switch.boost"}
    history = {}
    with closing(sqlite3.connect(tmp_path / "home-assistant_v2.db")) as db:
        _create_recorder(db)
        db.executescript(
            """
            INSERT INTO states_meta VALUES (5, 'switch.boost');
            INSERT INTO states (state_id, state, metadata_id, last_updated_ts)
            VALUES (1, 'on', 5, 1), (2, 'unavailable', 5, 2);
            """
        )
        read = upgrade.recorder_updates
        retired = {"boost"}
        with pytest.raises(AssertionError):
            read(tmp_path, ids, {}, retired=retired)
        assert read(tmp_path, ids, history)["boost"] == ["on", "unavailable"]
        with pytest.raises(AssertionError):
            read(tmp_path, ids, history)
        assert read(tmp_path, ids, history, retired=retired) == {"boost": []}
        db.execute(
            "INSERT INTO states (state_id, state, metadata_id, last_updated_ts)"
            " VALUES (3, ?, 5, 3)",
            (later,),
        )
        db.commit()
        if later in (None, "unavailable"):
            assert read(tmp_path, ids, history, retired=retired)["boost"] == [later]
        else:
            with pytest.raises(AssertionError):
                read(tmp_path, ids, history, retired=retired)
        db.execute("DELETE FROM states WHERE state_id = 1")
        db.commit()
        with pytest.raises(AssertionError):
            read(tmp_path, ids, history, retired=retired)


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM states WHERE state = 'unavailable'",
        "DELETE FROM states WHERE state = 'unknown'",
        "UPDATE states SET state = '100' WHERE state = 'unavailable'",
        "UPDATE states SET last_updated_ts = 0 WHERE state = 'unknown'",
        "DELETE FROM states WHERE state = '101'",
    ],
)
def test_history_rejects_lost_states_or_missing_new_reading(tmp_path, change):
    """A later valid counter must never conceal a gap removed during the upgrade."""
    identifiers = {"p2": "sensor.counter"}
    history = {}
    with closing(sqlite3.connect(tmp_path / "home-assistant_v2.db")) as db:
        _create_recorder(db)
        db.executescript(
            """
            INSERT INTO states_meta VALUES (5, 'sensor.counter');
            INSERT INTO states (state_id, state, metadata_id, last_updated_ts) VALUES
                (1, '100', 5, 1), (2, 'unavailable', 5, 2), (3, 'unknown', 5, 3);
            """
        )
        _history(tmp_path, identifiers, 0, history, "before")
        db.execute(
            "INSERT INTO states (state_id, state, metadata_id, last_updated_ts)"
            " VALUES (4, '101', 5, 4), (5, 'unavailable', 5, 5)"
        )
        db.commit()
        _history(tmp_path, identifiers, 1, history.copy(), "upgrade")
        db.execute(change)
        db.commit()
        with pytest.raises(AssertionError):
            _history(tmp_path, identifiers, 1, history, "upgrade")


@pytest.fixture
def recorder(tmp_path):
    """Include a retired diagnostic, a renamed stream and an unrelated entity."""
    with closing(sqlite3.connect(tmp_path / "home-assistant_v2.db")) as db:
        _create_recorder(db)
        db.executescript(
            """
            INSERT INTO states_meta VALUES (1, 'sensor.counter'),
                (2, 'binary_sensor.renamed'), (3, 'sensor.unrelated');
            INSERT INTO state_attributes VALUES
                (4, 111, '{"unit_of_measurement":"s"}'),
                (5, 222, '{"state_basis":"inferred_continuity"}');
            INSERT INTO states VALUES
                (1, '100', 1, 1, 1, NULL, NULL, 4, NULL),
                (2, 'on', 2, 2, 1, 3, NULL, 5, X'01'),
                (3, 'unavailable', 2, 3, NULL, NULL, 2, NULL, NULL),
                (4, 'other', 3, 4, 4, NULL, NULL, NULL, NULL);
            """
        )
        yield db


def test_inactive_stream_can_be_quiet_and_new_streams_are_protected(tmp_path, recorder):
    ids = {"p2": "sensor.counter"}
    history = {}
    registry = {"sensor.counter", "binary_sensor.renamed", "sensor.unused"}
    _history(tmp_path, ids, 0, history, "before", registered=registry)
    assert set(history) == {"sensor.counter", "binary_sensor.renamed"}
    recorder.executescript(
        """
        DELETE FROM states WHERE metadata_id = 3;
        INSERT INTO states_meta VALUES (4, 'sensor.unused');
        INSERT INTO states (state_id, state, metadata_id, last_updated_ts)
        VALUES (5, '101', 1, 5), (6, 'unknown', 4, 6);
        """
    )
    _history(tmp_path, ids, 1, history, "upgrade", registered=registry)
    assert set(history) == registry
    recorder.executescript(
        """
        DELETE FROM states WHERE state_id = 6;
        INSERT INTO states (state_id, state, metadata_id, last_updated_ts)
        VALUES (7, '102', 1, 7);
        """
    )
    with pytest.raises(AssertionError, match="history changed"):
        _history(tmp_path, ids, 2, history, "rollback", registered=registry)


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM states WHERE state_id = 3",
        "UPDATE states SET last_changed_ts = 2 WHERE state_id = 2",
        "UPDATE states SET last_reported_ts = 2 WHERE state_id = 2",
        "UPDATE states SET old_state_id = NULL WHERE state_id = 3",
        "UPDATE states SET context_id_bin = X'02' WHERE state_id = 2",
        "UPDATE states SET attributes_id = 4 WHERE state_id = 2",
        "UPDATE state_attributes SET shared_attrs = '{}' WHERE attributes_id = 5",
        "UPDATE state_attributes SET shared_attrs = '{}' WHERE attributes_id = 4",
        "DELETE FROM state_attributes WHERE attributes_id = 5",
        "UPDATE states_meta SET entity_id = 'binary_sensor.new' WHERE metadata_id = 2",
    ],
)
def test_recorder_detects_damage_outside_live_probes(tmp_path, recorder, change):
    history = {}
    ids = {"p2": "sensor.counter"}
    registered = {"sensor.counter", "binary_sensor.renamed"}
    _history(tmp_path, ids, 0, history, "before", registered=registered)
    original = history.copy()
    recorder.execute(change)
    recorder.execute("INSERT INTO states (state, metadata_id) VALUES ('101', 1)")
    recorder.commit()
    with pytest.raises(AssertionError) as error:
        _history(tmp_path, ids, 1, history, "upgrade", registered=registered)
    assert history == original
    assert "inferred_continuity" not in str(error.value)
    assert "binary_sensor.renamed" not in str(error.value)


def test_interrupted_run_rejects_lost_shared_attributes(tmp_path, recorder):
    history = {}
    ids = {"indicator": "binary_sensor.renamed"}
    upgrade.recorder_updates(tmp_path, ids, history)
    recorder.execute("DELETE FROM state_attributes WHERE attributes_id = 5")
    recorder.execute("INSERT INTO states (state, metadata_id) VALUES ('on', 2)")
    recorder.commit()
    with pytest.raises(AssertionError):
        upgrade.recorder_updates(tmp_path, ids, history)
    with pytest.raises(AssertionError):
        upgrade.recorder_updates(tmp_path, ids, {})
