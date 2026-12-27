"""Recorder verification must notice damaged gaps as well as missing readings."""

import sqlite3
from contextlib import closing

import pytest

from tools.check_control_upgrade import _history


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
        db.executescript(
            """
            CREATE TABLE states_meta (metadata_id INTEGER, entity_id TEXT);
            INSERT INTO states_meta VALUES (5, 'sensor.counter');
            CREATE TABLE states (
                state_id INTEGER, state TEXT, metadata_id INTEGER, last_updated_ts REAL
            );
            INSERT INTO states VALUES
                (1, '100', 5, 1), (2, 'unavailable', 5, 2), (3, 'unknown', 5, 3);
            """
        )
        _history(tmp_path, identifiers, 0, history, "before")
        db.execute(
            "INSERT INTO states VALUES (4, '101', 5, 4), (5, 'unavailable', 5, 5)"
        )
        db.commit()
        _history(tmp_path, identifiers, 1, history.copy(), "upgrade")
        db.execute(change)
        db.commit()
        with pytest.raises(AssertionError):
            _history(tmp_path, identifiers, 1, history, "upgrade")
