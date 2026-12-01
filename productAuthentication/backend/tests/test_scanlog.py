import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.scanlog import SQLiteScanLog, to_geohash


def test_hash_chain_head_and_hashed_verifier(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    first = log.append_scan(7, "verifier@example.test", "u4pru", 1_700_000_001)
    second = log.append_scan(8, "verifier@example.test", "u4prv", 1_700_000_002)

    assert log.head() == (second.id, second.entry_hash)
    assert first.prev_hash == b"\x00" * 32
    assert second.prev_hash == first.entry_hash
    assert log.verify_chain()

    with sqlite3.connect(log.path) as connection:
        stored_verifier = connection.execute(
            "SELECT verifier FROM scans WHERE id = 1"
        ).fetchone()[0]
    assert stored_verifier != "verifier@example.test"
    assert log.scans_for(7) == [("u4pru", 1_700_000_001)]


def test_scan_rows_cannot_be_updated_or_deleted(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    log.append_scan(7, "verifier", "u4pru", 100)

    with sqlite3.connect(log.path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE scans SET geo = 'u4prv' WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM scans WHERE id = 1")


@pytest.mark.parametrize("operation", ["edit", "delete", "reorder"])
def test_hash_chain_detects_manual_tampering(tmp_path, operation):
    log = SQLiteScanLog(tmp_path / f"{operation}.sqlite3", hash_salt="test-salt")
    for pid in (1, 2, 3):
        log.append_scan(pid, "verifier", "u4pru", 100 + pid)

    with sqlite3.connect(log.path) as connection:
        connection.execute("DROP TRIGGER scans_no_update")
        connection.execute("DROP TRIGGER scans_no_delete")
        if operation == "edit":
            connection.execute("UPDATE scans SET geo = 'u4prv' WHERE id = 2")
        elif operation == "delete":
            connection.execute("DELETE FROM scans WHERE id = 2")
        else:
            connection.execute("UPDATE scans SET id = 20 WHERE id = 2")
    assert not log.verify_chain()


def test_activation_is_atomic_for_concurrent_scans(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    with ThreadPoolExecutor(max_workers=16) as executor:
        wins = list(executor.map(lambda _: log.activate_if_first(9, 100), range(50)))

    assert sum(wins) == 1
    assert log.is_activated(9)


def test_registration_scans_ignore_older_reused_product_ids(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    log.append_scan(1, "old", "u4pru", 100)
    log.activate_if_first(1, 100)
    first, history = log.append_registration_scan(1, b"a" * 32, 200, "new", "u4pru", 210)
    assert history == []
    _, history = log.append_registration_scan(1, b"a" * 32, 200, "new", "u4pru", 220)
    assert history == [("u4pru", 210)]
    _, history = log.append_registration_scan(1, b"b" * 32, 300, "new", "u4pru", 310)
    assert history == []
    assert first.id == 2
    assert log.verify_chain()


def test_registration_scan_adopts_post_registration_legacy_scans(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    log.append_scan(1, "old", "u4pru", 100)
    log.append_scan(1, "current", "u4pru", 210)
    _, history = log.append_registration_scan(1, b"a" * 32, 200, "current", "u4pru", 220)
    assert history == [("u4pru", 210)]


def test_registration_scans_are_atomic(tmp_path):
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    def scan(_):
        return log.append_registration_scan(9, b"x" * 32, 90, "verifier", "u4pru", 100)[1]
    with ThreadPoolExecutor(max_workers=10) as executor:
        histories = list(executor.map(scan, range(20)))
    assert sorted(map(len, histories)) == list(range(20))
    assert log.verify_chain()


def test_geohash_coarsens_location_and_validates_coordinates():
    assert to_geohash(42.6, -5.6) == "ezs42"
    with pytest.raises(ValueError):
        to_geohash(91, 0)
    with pytest.raises(ValueError):
        to_geohash(0, 0, precision=6)
