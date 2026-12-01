from __future__ import annotations

import sqlite3
import json
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from eth_utils import keccak

from app.core.config import settings

ZERO_HASH = b"\x00" * 32
GEOHASH_ALPHABET = "0123456789bcdefghjkmnpqrstuvwxyz"


@dataclass(frozen=True)
class ScanEntry:
    id: int
    pid: int
    verifier_hash: bytes
    geo: str
    ts: int
    leaf: bytes
    prev_hash: bytes
    entry_hash: bytes


def to_geohash(lat: float, lon: float, precision: int = 5) -> str:
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("latitude or longitude is out of range")
    if not 4 <= precision <= 5:
        raise ValueError("geohash precision must be 4 or 5")

    lat_range = [-90.0, 90.0]
    lon_range = [-180.0, 180.0]
    bits = (16, 8, 4, 2, 1)
    encoded = []
    bit = 0
    value = 0
    even = True
    while len(encoded) < precision:
        current_range = lon_range if even else lat_range
        coordinate = lon if even else lat
        midpoint = (current_range[0] + current_range[1]) / 2
        if coordinate >= midpoint:
            value |= bits[bit]
            current_range[0] = midpoint
        else:
            current_range[1] = midpoint
        even = not even
        if bit < 4:
            bit += 1
        else:
            encoded.append(GEOHASH_ALPHABET[value])
            bit = 0
            value = 0
    return "".join(encoded)


class SQLiteScanLog:
    """Local append-only scan log; clone detection trusts the operator's log."""

    def __init__(self, path: str | Path | None = None, hash_salt: str | None = None):
        self.path = Path(path or settings.SCANLOG_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        salt = hash_salt if hash_salt is not None else settings.SCANLOG_HASH_SALT
        if not salt:
            raise ValueError("SCANLOG_HASH_SALT must be configured")
        self._salt = salt.encode("utf-8")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS scans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pid INTEGER NOT NULL,
                    verifier TEXT NOT NULL,
                    geo TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    leaf BLOB NOT NULL,
                    prev_hash BLOB NOT NULL,
                    entry_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS activations (
                    pid INTEGER PRIMARY KEY,
                    ts INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scan_registration_bindings (
                    scan_id INTEGER PRIMARY KEY REFERENCES scans(id),
                    registration_key BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS scan_registration_key_idx
                    ON scan_registration_bindings(registration_key, scan_id);
                CREATE TABLE IF NOT EXISTS publication_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_published_id INTEGER NOT NULL DEFAULT 0,
                    segments_json TEXT NOT NULL DEFAULT '[]',
                    index_cid TEXT,
                    ipns_name TEXT,
                    last_publish_ts INTEGER NOT NULL DEFAULT 0,
                    head_id INTEGER NOT NULL DEFAULT 0,
                    head_hash BLOB NOT NULL DEFAULT X'0000000000000000000000000000000000000000000000000000000000000000',
                    head_signature TEXT,
                    head_ts INTEGER NOT NULL DEFAULT 0,
                    chain_id INTEGER,
                    contract_address TEXT
                );
                INSERT OR IGNORE INTO publication_state(id) VALUES (1);
                CREATE TRIGGER IF NOT EXISTS scans_no_update
                BEFORE UPDATE ON scans
                BEGIN
                    SELECT RAISE(ABORT, 'scan log is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS scans_no_delete
                BEFORE DELETE ON scans
                BEGIN
                    SELECT RAISE(ABORT, 'scan log is append-only');
                END;
                """
            )

    def entries_after(self, entry_id: int, limit: int = 100) -> list[ScanEntry]:
        if entry_id < 0 or limit <= 0:
            raise ValueError("entry_id must be non-negative and limit positive")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT id, pid, verifier, geo, ts, leaf, prev_hash, entry_hash
                FROM scans WHERE id > ? ORDER BY id LIMIT ?
                """,
                (entry_id, limit),
            ).fetchall()
        return [
            ScanEntry(
                id=int(row["id"]),
                pid=int(row["pid"]),
                verifier_hash=bytes.fromhex(row["verifier"]),
                geo=str(row["geo"]),
                ts=int(row["ts"]),
                leaf=bytes(row["leaf"]),
                prev_hash=bytes(row["prev_hash"]),
                entry_hash=bytes(row["entry_hash"]),
            )
            for row in rows
        ]

    def publication_state(self) -> dict[str, object]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM publication_state WHERE id = 1"
            ).fetchone()
        if row is None:
            raise RuntimeError("scan-log publication state is missing")
        return {
            "last_published_id": int(row["last_published_id"]),
            "segments": json.loads(row["segments_json"]),
            "index_cid": row["index_cid"],
            "ipns_name": row["ipns_name"],
            "last_publish_ts": int(row["last_publish_ts"]),
            "head_id": int(row["head_id"]),
            "head_hash": bytes(row["head_hash"]),
            "head_signature": row["head_signature"],
            "head_ts": int(row["head_ts"]),
            "chain_id": row["chain_id"],
            "contract_address": row["contract_address"],
        }

    def save_publication_state(
        self,
        *,
        last_published_id: int,
        segments: list[str],
        index_cid: str,
        ipns_name: str,
        published_at: int,
        head_id: int,
        head_hash: bytes,
        head_signature: str,
        head_ts: int,
        chain_id: int,
        contract_address: str,
    ) -> None:
        if len(head_hash) != 32:
            raise ValueError("published head hash must be 32 bytes")
        with closing(self._connect()) as connection:
            connection.execute(
                """
                UPDATE publication_state
                SET last_published_id = ?, segments_json = ?, index_cid = ?,
                    ipns_name = ?, last_publish_ts = ?, head_id = ?,
                    head_hash = ?, head_signature = ?, head_ts = ?, chain_id = ?,
                    contract_address = ?
                WHERE id = 1
                """,
                (
                    last_published_id,
                    json.dumps(segments, separators=(",", ":")),
                    index_cid,
                    ipns_name,
                    published_at,
                    head_id,
                    head_hash,
                    head_signature,
                    head_ts,
                    chain_id,
                    contract_address,
                ),
            )

    def _verifier_hash(self, verifier: str) -> bytes:
        return keccak(self._salt + b"\x00" + verifier.encode("utf-8"))

    @staticmethod
    def _leaf(pid: int, verifier_hash: bytes, geo: str, ts: int) -> bytes:
        if not 0 <= pid < 2**256 or not 0 <= ts < 2**64:
            raise ValueError("scan pid or timestamp is out of range")
        if len(verifier_hash) != 32:
            raise ValueError("verifier hash must be 32 bytes")
        if not 4 <= len(geo) <= 5 or any(c not in GEOHASH_ALPHABET for c in geo):
            raise ValueError("geo must be a precision-4 or precision-5 geohash")
        return keccak(
            pid.to_bytes(32, "big")
            + verifier_hash
            + geo.encode("ascii")
            + ts.to_bytes(8, "big")
        )

    def append_scan(self, pid: int, verifier: str, geo: str, ts: int) -> ScanEntry:
        verifier_hash = self._verifier_hash(verifier)
        leaf = self._leaf(pid, verifier_hash, geo, ts)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT entry_hash FROM scans ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = bytes(previous["entry_hash"]) if previous else ZERO_HASH
            entry_hash = keccak(prev_hash + leaf)
            cursor = connection.execute(
                """
                INSERT INTO scans(pid, verifier, geo, ts, leaf, prev_hash, entry_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    verifier_hash.hex(),
                    geo,
                    ts,
                    leaf,
                    prev_hash,
                    entry_hash,
                ),
            )
            entry_id = int(cursor.lastrowid)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

        return ScanEntry(
            id=entry_id,
            pid=pid,
            verifier_hash=verifier_hash,
            geo=geo,
            ts=ts,
            leaf=leaf,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )

    def append_registration_scan(
        self, pid: int, registration_key: bytes, registered_at: int,
        verifier: str, geo: str, ts: int,
    ) -> tuple[ScanEntry, list[tuple[str, int]]]:
        if len(registration_key) != 32:
            raise ValueError("registration key must be 32 bytes")
        verifier_hash = self._verifier_hash(verifier)
        leaf = self._leaf(pid, verifier_hash, geo, ts)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO scan_registration_bindings(scan_id, registration_key)
                SELECT s.id, ? FROM scans s
                LEFT JOIN scan_registration_bindings b ON b.scan_id = s.id
                WHERE s.pid = ? AND s.ts >= ? AND b.scan_id IS NULL
                """,
                (registration_key, pid, registered_at),
            )
            previous_scans = connection.execute(
                """
                SELECT s.geo, s.ts FROM scans s
                JOIN scan_registration_bindings b ON b.scan_id = s.id
                WHERE b.registration_key = ? ORDER BY s.id
                """,
                (registration_key,),
            ).fetchall()
            previous = connection.execute(
                "SELECT entry_hash FROM scans ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = bytes(previous["entry_hash"]) if previous else ZERO_HASH
            entry_hash = keccak(prev_hash + leaf)
            cursor = connection.execute(
                """
                INSERT INTO scans(pid, verifier, geo, ts, leaf, prev_hash, entry_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, verifier_hash.hex(), geo, ts, leaf, prev_hash, entry_hash),
            )
            entry_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO scan_registration_bindings(scan_id, registration_key) VALUES (?, ?)",
                (entry_id, registration_key),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

        return (
            ScanEntry(entry_id, pid, verifier_hash, geo, ts, leaf, prev_hash, entry_hash),
            [(str(row["geo"]), int(row["ts"])) for row in previous_scans],
        )

    def head(self) -> tuple[int, bytes]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT id, entry_hash FROM scans ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return 0, ZERO_HASH
        return int(row["id"]), bytes(row["entry_hash"])

    def verify_chain(self) -> bool:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT id, pid, verifier, geo, ts, leaf, prev_hash, entry_hash "
                "FROM scans ORDER BY id"
            ).fetchall()

        previous_hash = ZERO_HASH
        previous_id = 0
        for row in rows:
            entry_id = int(row["id"])
            verifier_hash = bytes.fromhex(row["verifier"])
            try:
                leaf = self._leaf(
                    int(row["pid"]),
                    verifier_hash,
                    str(row["geo"]),
                    int(row["ts"]),
                )
            except (TypeError, ValueError):
                return False
            entry_hash = keccak(previous_hash + leaf)
            if (
                entry_id != previous_id + 1
                or bytes(row["leaf"]) != leaf
                or bytes(row["prev_hash"]) != previous_hash
                or bytes(row["entry_hash"]) != entry_hash
            ):
                return False
            previous_id = entry_id
            previous_hash = entry_hash
        return True

    def is_activated(self, pid: int) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT 1 FROM activations WHERE pid = ?",
                (pid,),
            ).fetchone()
        return row is not None

    def activate_if_first(self, pid: int, ts: int) -> bool:
        if not 0 <= pid < 2**256 or not 0 <= ts < 2**64:
            raise ValueError("activation pid or timestamp is out of range")
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO activations(pid, ts) VALUES (?, ?)",
                (pid, ts),
            )
            return cursor.rowcount == 1

    def scans_for(self, pid: int) -> list[tuple[str, int]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT geo, ts FROM scans WHERE pid = ? ORDER BY id",
                (pid,),
            ).fetchall()
        return [(str(row["geo"]), int(row["ts"])) for row in rows]

    def entry(self, entry_id: int) -> ScanEntry | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT id, pid, verifier, geo, ts, leaf, prev_hash, entry_hash "
                "FROM scans WHERE id = ?",
                (entry_id,),
            ).fetchone()
        if row is None:
            return None
        return ScanEntry(
            id=int(row["id"]),
            pid=int(row["pid"]),
            verifier_hash=bytes.fromhex(row["verifier"]),
            geo=str(row["geo"]),
            ts=int(row["ts"]),
            leaf=bytes(row["leaf"]),
            prev_hash=bytes(row["prev_hash"]),
            entry_hash=bytes(row["entry_hash"]),
        )
