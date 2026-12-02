"""SQLite-backed historical reading storage."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import StlReading, TransmitterReading

READING_COLUMNS = (
    "timestamp",
    "tx_id",
    "host",
    "name",
    "model",
    "location",
    "station",
    "status",
    "fwd_pwr_w",
    "rfl_pwr_w",
    "vswr",
    "heatsink_temp_c",
    "pa_volts_v",
    "pa_current_1_a",
    "ipa_current_a",
    "plus48_v",
    "plus15_v",
    "minus15_v",
    "plus5_v",
    "fan1_rpm",
    "fan2_rpm",
    "rf_state",
    "local_remote",
    "active_alarms",
    "error",
    "meters_json",
)

SCALAR_KEYS = frozenset(
    {
        "fwd_pwr_w",
        "rfl_pwr_w",
        "vswr",
        "heatsink_temp_c",
        "pa_volts_v",
        "pa_current_1_a",
        "ipa_current_a",
        "plus48_v",
        "plus15_v",
        "minus15_v",
        "plus5_v",
        "fan1_rpm",
        "fan2_rpm",
        "rf_state",
        "local_remote",
        "active_alarms",
    }
)


def _meters_payload(reading: TransmitterReading) -> str:
    payload: dict[str, float | int] = {}
    for meter in reading.meters:
        if meter.value is None:
            continue
        if isinstance(meter.value, bool):
            continue
        if isinstance(meter.value, (int, float)):
            payload[meter.key] = meter.value
    return json.dumps(payload, separators=(",", ":"))


def _stl_point(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    point = dict(row)
    extra_raw = point.pop("meters_json", None) or "{}"
    alarms_raw = point.pop("alarms_json", None) or "[]"
    try:
        extra = json.loads(extra_raw) if isinstance(extra_raw, str) else {}
    except json.JSONDecodeError:
        extra = {}
    try:
        alarms = json.loads(alarms_raw) if isinstance(alarms_raw, str) else []
    except json.JSONDecodeError:
        alarms = []
    point["alarms"] = alarms if isinstance(alarms, list) else []
    point["reachable"] = bool(point.get("reachable"))
    if isinstance(extra, dict):
        for key, value in extra.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                point[key] = value
    return point


def _row_to_point(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    point = dict(row)
    extra_raw = point.pop("meters_json", None) or "{}"
    try:
        extra = json.loads(extra_raw) if isinstance(extra_raw, str) else {}
    except json.JSONDecodeError:
        extra = {}
    if isinstance(extra, dict):
        for key, value in extra.items():
            if key in SCALAR_KEYS and point.get(key) is not None:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                point[key] = value
    return point


ALARM_RETENTION_DAYS = 730

# Columns of daily_rollups after (day, unit_kind, unit_id).
ROLLUP_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "TEXT"),
    ("model", "TEXT"),
    ("location", "TEXT"),
    ("station", "TEXT"),
    ("samples", "INTEGER"),
    ("up_samples", "INTEGER"),  # TX: not offline. STL: reachable.
    ("ok_samples", "INTEGER"),  # TX: on air. STL: link up.
    ("first_ts", "TEXT"),
    ("last_ts", "TEXT"),
    ("fwd_sum", "REAL"),
    ("fwd_n", "INTEGER"),
    ("fwd_min", "REAL"),
    ("fwd_max", "REAL"),
    ("rfl_sum", "REAL"),
    ("rfl_n", "INTEGER"),
    ("rfl_max", "REAL"),
    ("vswr_sum", "REAL"),
    ("vswr_n", "INTEGER"),
    ("vswr_max", "REAL"),
    ("temp_sum", "REAL"),
    ("temp_n", "INTEGER"),
    ("temp_max", "REAL"),
)
ROLLUP_COLUMNS = ("day", "unit_kind", "unit_id") + tuple(n for n, _ in ROLLUP_FIELDS)
_ROLLUP_SELECT = ", ".join(ROLLUP_COLUMNS)
_ROLLUP_INSERT = (
    f"INSERT OR IGNORE INTO daily_rollups ({_ROLLUP_SELECT}) "
    f"VALUES ({', '.join('?' for _ in ROLLUP_COLUMNS)})"
)

# On air: RF state reports on, or (no RF state) forward power is present.
_ON_AIR_SQL = (
    "(status != 'offline' AND ((rf_state IS NOT NULL AND rf_state = 1) "
    "OR (rf_state IS NULL AND COALESCE(fwd_pwr_w, 0) > 0)))"
)

_TX_ROLLUP_SQL = f"""
SELECT date(timestamp, 'localtime') AS day,
       'tx' AS unit_kind,
       tx_id AS unit_id,
       MAX(name) AS name, MAX(model) AS model,
       MAX(location) AS location, MAX(station) AS station,
       COUNT(*) AS samples,
       SUM(status != 'offline') AS up_samples,
       SUM({_ON_AIR_SQL}) AS ok_samples,
       MIN(timestamp) AS first_ts, MAX(timestamp) AS last_ts,
       SUM(CASE WHEN {_ON_AIR_SQL} THEN fwd_pwr_w END) AS fwd_sum,
       COUNT(CASE WHEN {_ON_AIR_SQL} THEN fwd_pwr_w END) AS fwd_n,
       MIN(CASE WHEN {_ON_AIR_SQL} THEN fwd_pwr_w END) AS fwd_min,
       MAX(CASE WHEN {_ON_AIR_SQL} THEN fwd_pwr_w END) AS fwd_max,
       SUM(CASE WHEN {_ON_AIR_SQL} THEN rfl_pwr_w END) AS rfl_sum,
       COUNT(CASE WHEN {_ON_AIR_SQL} THEN rfl_pwr_w END) AS rfl_n,
       MAX(CASE WHEN {_ON_AIR_SQL} THEN rfl_pwr_w END) AS rfl_max,
       SUM(CASE WHEN {_ON_AIR_SQL} THEN vswr END) AS vswr_sum,
       COUNT(CASE WHEN {_ON_AIR_SQL} THEN vswr END) AS vswr_n,
       MAX(CASE WHEN {_ON_AIR_SQL} THEN vswr END) AS vswr_max,
       SUM(heatsink_temp_c) AS temp_sum,
       COUNT(heatsink_temp_c) AS temp_n,
       MAX(heatsink_temp_c) AS temp_max
FROM readings
WHERE timestamp >= ? AND timestamp < ?
GROUP BY day, tx_id
"""

_STL_ROLLUP_SQL = """
SELECT date(timestamp, 'localtime') AS day,
       'stl' AS unit_kind,
       stl_id AS unit_id,
       MAX(name) AS name, MAX(model) AS model,
       MAX(location) AS location, MAX(station) AS station,
       COUNT(*) AS samples,
       SUM(reachable = 1) AS up_samples,
       SUM(reachable = 1 AND link_state = 'up') AS ok_samples,
       MIN(timestamp) AS first_ts, MAX(timestamp) AS last_ts,
       NULL AS fwd_sum, 0 AS fwd_n, NULL AS fwd_min, NULL AS fwd_max,
       NULL AS rfl_sum, 0 AS rfl_n, NULL AS rfl_max,
       NULL AS vswr_sum, 0 AS vswr_n, NULL AS vswr_max,
       NULL AS temp_sum, 0 AS temp_n, NULL AS temp_max
FROM stl_readings
WHERE timestamp >= ? AND timestamp < ?
GROUP BY day, stl_id
"""


def local_midnight_utc(day: date) -> datetime:
    """UTC instant of local midnight at the start of ``day``."""
    local = datetime(day.year, day.month, day.day).astimezone()
    return local.astimezone(timezone.utc)


def split_alert_key(key: str) -> tuple[str, str, str]:
    """('tx'|'stl', unit_id, condition) from an alert key."""
    if key.startswith("stl:"):
        parts = key.split(":", 2)
        unit = parts[1] if len(parts) > 1 else ""
        return "stl", unit, parts[2] if len(parts) > 2 else ""
    unit, _, condition = key.partition(":")
    return "tx", unit, condition


class HistoryStore:
    def __init__(
        self,
        db_path: str | Path,
        retention_days: int = 90,
        min_interval: int = 60,
    ) -> None:
        self.db_path = Path(db_path)
        self.retention_days = retention_days
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last_save: dict[str, datetime] = {}
        self._last_save_stl: dict[str, datetime] = {}
        self._last_rollup: datetime | None = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS readings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    tx_id TEXT NOT NULL,
                    host TEXT,
                    name TEXT,
                    model TEXT,
                    location TEXT,
                    station TEXT,
                    status TEXT,
                    fwd_pwr_w REAL,
                    rfl_pwr_w REAL,
                    vswr REAL,
                    heatsink_temp_c REAL,
                    pa_volts_v REAL,
                    pa_current_1_a REAL,
                    ipa_current_a REAL,
                    plus48_v REAL,
                    plus15_v REAL,
                    minus15_v REAL,
                    plus5_v REAL,
                    fan1_rpm INTEGER,
                    fan2_rpm INTEGER,
                    rf_state INTEGER,
                    local_remote INTEGER,
                    active_alarms INTEGER,
                    error TEXT
                )
                """
            )
            self._ensure_columns(conn)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_readings_tx_ts "
                "ON readings(tx_id, timestamp)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stl_readings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    stl_id TEXT NOT NULL,
                    host TEXT,
                    name TEXT,
                    model TEXT,
                    location TEXT,
                    station TEXT,
                    reachable INTEGER,
                    status TEXT,
                    link_state TEXT,
                    active_alarms INTEGER,
                    error TEXT,
                    meters_json TEXT,
                    alarms_json TEXT
                )
                """
            )
            stl_existing = {
                row[1]
                for row in conn.execute("PRAGMA table_info(stl_readings)").fetchall()
            }
            if "station" not in stl_existing:
                conn.execute("ALTER TABLE stl_readings ADD COLUMN station TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_stl_readings_id_ts "
                "ON stl_readings(stl_id, timestamp)"
            )
            # One row per alarm episode (start to clear). Kept longer than raw
            # readings so monthly and yearly reports can count alarms.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alarm_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_key TEXT NOT NULL,
                    unit_kind TEXT NOT NULL,
                    unit_id TEXT NOT NULL,
                    condition TEXT,
                    message TEXT,
                    started_at TEXT NOT NULL,
                    cleared_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alarm_events_start "
                "ON alarm_events(started_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alarm_events_open "
                "ON alarm_events(alert_key, cleared_at)"
            )
            # Per-unit, per-local-day summaries. Completed days are written once
            # and kept after raw readings are purged, so trends outlive retention.
            rollup_cols = ", ".join(f"{name} {kind}" for name, kind in ROLLUP_FIELDS)
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS daily_rollups (
                    day TEXT NOT NULL,
                    unit_kind TEXT NOT NULL,
                    unit_id TEXT NOT NULL,
                    {rollup_cols},
                    PRIMARY KEY (day, unit_kind, unit_id)
                )
                """
            )

    def _ensure_columns(self, conn: sqlite3.Connection) -> None:
        existing = {
            row[1] for row in conn.execute("PRAGMA table_info(readings)").fetchall()
        }
        wanted = {
            "pa_volts_v": "REAL",
            "pa_current_1_a": "REAL",
            "ipa_current_a": "REAL",
            "plus48_v": "REAL",
            "plus15_v": "REAL",
            "minus15_v": "REAL",
            "plus5_v": "REAL",
            "fan1_rpm": "INTEGER",
            "fan2_rpm": "INTEGER",
            "meters_json": "TEXT",
            "station": "TEXT",
        }
        for name, col_type in wanted.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE readings ADD COLUMN {name} {col_type}")

    def maybe_save(self, reading: TransmitterReading) -> bool:
        last = self._last_save.get(reading.tx_id)
        if last is not None:
            elapsed = (reading.timestamp - last).total_seconds()
            if elapsed < self.min_interval:
                return False
        self.save(reading)
        self._last_save[reading.tx_id] = reading.timestamp
        return True

    def save(self, reading: TransmitterReading) -> None:
        row = (
            reading.timestamp.isoformat(),
            reading.tx_id,
            reading.host,
            reading.name,
            reading.model,
            reading.location,
            reading.station,
            reading.status,
            reading.fwd_pwr_w,
            reading.rfl_pwr_w,
            reading.vswr,
            reading.heatsink_temp_c,
            reading.pa_volts_v,
            reading.pa_current_1_a,
            reading.ipa_current_a,
            reading.plus48_v,
            reading.plus15_v,
            reading.minus15_v,
            reading.plus5_v,
            reading.fan1_rpm,
            reading.fan2_rpm,
            reading.rf_state,
            reading.local_remote,
            reading.active_alarm_count,
            reading.error,
            _meters_payload(reading),
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                f"""
                INSERT INTO readings ({", ".join(READING_COLUMNS)})
                VALUES ({", ".join("?" for _ in READING_COLUMNS)})
                """,
                row,
            )
            self._purge_old(conn)

    def _purge_old(self, conn: sqlite3.Connection) -> None:
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        ).isoformat()
        now = datetime.now(timezone.utc)
        if self._last_rollup is None or now - self._last_rollup > timedelta(hours=1):
            # Summarize completed days before their raw rows can be purged.
            self._rollup_completed_locked(conn)
            self._last_rollup = now
            alarm_cutoff = (now - timedelta(days=ALARM_RETENTION_DAYS)).isoformat()
            conn.execute(
                "DELETE FROM alarm_events "
                "WHERE started_at < ? AND cleared_at IS NOT NULL",
                (alarm_cutoff,),
            )
        conn.execute("DELETE FROM readings WHERE timestamp < ?", (cutoff,))
        conn.execute("DELETE FROM stl_readings WHERE timestamp < ?", (cutoff,))

    def maybe_save_stl(self, reading: StlReading) -> bool:
        last = self._last_save_stl.get(reading.stl_id)
        if last is not None:
            elapsed = (reading.timestamp - last).total_seconds()
            if elapsed < self.min_interval:
                return False
        self.save_stl(reading)
        self._last_save_stl[reading.stl_id] = reading.timestamp
        return True

    def save_stl(self, reading: StlReading) -> None:
        meters: dict[str, float | int] = {}
        for meter in reading.meters:
            if isinstance(meter.value, bool) or meter.value is None:
                continue
            if isinstance(meter.value, (int, float)):
                meters[meter.key] = meter.value
        alarms = [
            {"key": alarm.key, "label": alarm.label, "active": alarm.active}
            for alarm in reading.alarms
        ]
        row = (
            reading.timestamp.isoformat(),
            reading.stl_id,
            reading.host,
            reading.name,
            reading.model,
            reading.location,
            reading.station,
            1 if reading.reachable else 0,
            reading.status,
            reading.link_state,
            reading.active_alarm_count,
            reading.error,
            json.dumps(meters, separators=(",", ":")),
            json.dumps(alarms, separators=(",", ":")),
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO stl_readings (
                    timestamp, stl_id, host, name, model, location, station,
                    reachable, status, link_state, active_alarms, error,
                    meters_json, alarms_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            self._purge_old(conn)

    def query_stl(
        self,
        stl_id: str,
        hours: float = 24,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        end = datetime.now(timezone.utc)
        start = end - timedelta(hours=hours)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, stl_id, host, name, model, location, station,
                       reachable, status, link_state, active_alarms, error,
                       meters_json, alarms_json
                FROM stl_readings
                WHERE stl_id = ? AND timestamp >= ? AND timestamp <= ?
                ORDER BY timestamp ASC
                """,
                (stl_id, start.isoformat(), end.isoformat()),
            ).fetchall()
        if len(rows) > limit:
            rows = self._downsample(rows, limit)
        return [_stl_point(row) for row in rows]

    def query(
        self,
        tx_id: str,
        hours: float = 24,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        end = datetime.now(timezone.utc)
        start = end - timedelta(hours=hours)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT {", ".join(READING_COLUMNS)}
                FROM readings
                WHERE tx_id = ? AND timestamp >= ? AND timestamp <= ?
                ORDER BY timestamp ASC
                """,
                (tx_id, start.isoformat(), end.isoformat()),
            ).fetchall()

        if len(rows) > limit:
            rows = self._downsample(rows, limit)
        return [_row_to_point(row) for row in rows]

    @staticmethod
    def _downsample(rows: list[sqlite3.Row], limit: int) -> list[sqlite3.Row]:
        if limit <= 0 or len(rows) <= limit:
            return rows
        if limit == 1:
            return [rows[-1]]
        last = len(rows) - 1
        indices = [round(i * last / (limit - 1)) for i in range(limit)]
        return [rows[i] for i in indices]

    def stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
            oldest = conn.execute(
                "SELECT MIN(timestamp) FROM readings"
            ).fetchone()[0]
            newest = conn.execute(
                "SELECT MAX(timestamp) FROM readings"
            ).fetchone()[0]
            stl_count = conn.execute("SELECT COUNT(*) FROM stl_readings").fetchone()[0]
        return {
            "count": count,
            "oldest": oldest,
            "newest": newest,
            "retention_days": self.retention_days,
            "min_interval_seconds": self.min_interval,
            "stl_count": stl_count,
        }

    def export_csv(
        self,
        tx_id: str | None = None,
        hours: float = 24,
        limit: int = 50000,
    ) -> str:
        end = datetime.now(timezone.utc)
        start = end - timedelta(hours=hours)
        with self._lock, self._connect() as conn:
            if tx_id:
                rows = conn.execute(
                    f"""
                    SELECT {", ".join(READING_COLUMNS)} FROM (
                        SELECT {", ".join(READING_COLUMNS)}
                        FROM readings
                        WHERE tx_id = ? AND timestamp >= ? AND timestamp <= ?
                        ORDER BY timestamp DESC
                        LIMIT ?
                    ) AS newest
                    ORDER BY timestamp ASC
                    """,
                    (tx_id, start.isoformat(), end.isoformat(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT {", ".join(READING_COLUMNS)} FROM (
                        SELECT {", ".join(READING_COLUMNS)}
                        FROM readings
                        WHERE timestamp >= ? AND timestamp <= ?
                        ORDER BY timestamp DESC
                        LIMIT ?
                    ) AS newest
                    ORDER BY timestamp ASC
                    """,
                    (start.isoformat(), end.isoformat(), limit),
                ).fetchall()

        points = [_row_to_point(row) for row in rows]
        # Flatten meters_json extras into CSV columns (union of keys).
        fieldnames = list(READING_COLUMNS)
        extra_keys: list[str] = []
        for point in points:
            for key in point:
                if key not in fieldnames and key not in extra_keys:
                    extra_keys.append(key)
        fieldnames = [c for c in fieldnames if c != "meters_json"] + sorted(extra_keys)

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for point in points:
            row = {key: point.get(key) for key in fieldnames}
            writer.writerow(row)
        return output.getvalue()

    # ----- alarm log -------------------------------------------------------

    def record_alarm_start(self, key: str, message: str, started_at: str) -> None:
        kind, unit_id, condition = split_alert_key(key)
        with self._lock, self._connect() as conn:
            open_row = conn.execute(
                "SELECT id FROM alarm_events "
                "WHERE alert_key = ? AND cleared_at IS NULL",
                (key,),
            ).fetchone()
            if open_row is not None:
                return
            conn.execute(
                """
                INSERT INTO alarm_events
                    (alert_key, unit_kind, unit_id, condition, message, started_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (key, kind, unit_id, condition, message, started_at),
            )

    def record_alarm_end(self, key: str, cleared_at: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE alarm_events SET cleared_at = ? "
                "WHERE alert_key = ? AND cleared_at IS NULL",
                (cleared_at, key),
            )

    def reconcile_alarms(self, active: dict[str, tuple[str, str]]) -> None:
        """Match open alarm rows to the alert engine's active set after a restart.

        ``active`` maps alert key -> (message, started_at).
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            open_keys = {
                row[0]
                for row in conn.execute(
                    "SELECT alert_key FROM alarm_events WHERE cleared_at IS NULL"
                ).fetchall()
            }
            for key in open_keys - set(active):
                conn.execute(
                    "UPDATE alarm_events SET cleared_at = ? "
                    "WHERE alert_key = ? AND cleared_at IS NULL",
                    (now, key),
                )
            for key in set(active) - open_keys:
                message, started = active[key]
                kind, unit_id, condition = split_alert_key(key)
                conn.execute(
                    """
                    INSERT INTO alarm_events
                        (alert_key, unit_kind, unit_id, condition, message, started_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (key, kind, unit_id, condition, message, started or now),
                )

    def alarm_log_start(self) -> str | None:
        """When the alarm log began (oldest episode start), or None if empty."""
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT MIN(started_at) FROM alarm_events").fetchone()[0]

    def alarm_episodes(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Episodes that overlap [start, end)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT alert_key, unit_kind, unit_id, condition, message,
                       started_at, cleared_at
                FROM alarm_events
                WHERE started_at < ? AND (cleared_at IS NULL OR cleared_at >= ?)
                ORDER BY started_at ASC
                """,
                (end.isoformat(), start.isoformat()),
            ).fetchall()
        return [dict(row) for row in rows]

    # ----- daily rollups ---------------------------------------------------

    def _rollup_completed_locked(self, conn: sqlite3.Connection) -> None:
        """Write rollups for completed local days that are not stored yet."""
        today = datetime.now().astimezone().date()
        oldest = conn.execute(
            "SELECT MIN(t) FROM (SELECT MIN(timestamp) AS t FROM readings "
            "UNION ALL SELECT MIN(timestamp) FROM stl_readings)"
        ).fetchone()[0]
        if not oldest:
            return
        try:
            first_day = datetime.fromisoformat(oldest).astimezone().date()
        except ValueError:
            return
        done = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT day FROM daily_rollups WHERE day >= ?",
                (first_day.isoformat(),),
            ).fetchall()
        }
        day = first_day
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        if local_midnight_utc(day) < cutoff:
            day += timedelta(days=1)  # oldest day is already partly purged
        while day < today:
            if day.isoformat() not in done:
                start = local_midnight_utc(day)
                end = local_midnight_utc(day + timedelta(days=1))
                for row in self._aggregate_locked(conn, start, end):
                    if row["day"] != day.isoformat():
                        continue
                    conn.execute(
                        _ROLLUP_INSERT, tuple(row[col] for col in ROLLUP_COLUMNS)
                    )
            day += timedelta(days=1)

    @staticmethod
    def _aggregate_locked(
        conn: sqlite3.Connection, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        params = (start.isoformat(), end.isoformat())
        rows = conn.execute(_TX_ROLLUP_SQL, params).fetchall()
        rows += conn.execute(_STL_ROLLUP_SQL, params).fetchall()
        return [dict(row) for row in rows]

    def rollup_completed(self) -> None:
        with self._lock, self._connect() as conn:
            self._rollup_completed_locked(conn)
            self._last_rollup = datetime.now(timezone.utc)

    def daily_rows(self, first_day: date, last_day: date) -> list[dict[str, Any]]:
        """Per-unit, per-day rows for local days first_day..last_day inclusive.

        Completed days come from daily_rollups; today is aggregated live.
        """
        today = datetime.now().astimezone().date()
        self.rollup_completed()
        with self._lock, self._connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    f"SELECT {_ROLLUP_SELECT} FROM daily_rollups "
                    "WHERE day >= ? AND day <= ? ORDER BY day, unit_kind, unit_id",
                    (first_day.isoformat(), last_day.isoformat()),
                ).fetchall()
            ]
            if first_day <= today <= last_day:
                live = self._aggregate_locked(
                    conn,
                    local_midnight_utc(today),
                    local_midnight_utc(today + timedelta(days=1)),
                )
                rows += [row for row in live if row["day"] == today.isoformat()]
        return rows
