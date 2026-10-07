"""SENSE-X persistence layer.

Storage
-------
* Default : local SQLite file (``data/sensex.db``) - zero-config demo.
* Production: PostgreSQL / Supabase via ``DATABASE_URL`` (``postgresql://...``).
  The same schema is used in both dialects (see ``backend/migrations/``).

Tables (spec)
-------------
users · infrastructure_zones · sensor_readings · anomalies · risk_assessments ·
alerts · inspections · verification_results · system_events
(+ ``signatures``: internal ML table used for historical pattern matching)

Every foreign key and every frequently-queried column (zone_id, recorded_at,
risk_level, status, created_at) is indexed.

Row helpers keep the *API* field names used by the FastAPI routes and the
frontend (``ts``, ``band``, ``title``, ``event_id`` ...) so the schema can follow
the spec without breaking the UI.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from .config import RETENTION_DAYS, RETENTION_MAX_READINGS_PER_ZONE

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SQLITE_PATH = os.path.join(ROOT, "data", "sensex.db")
PG_SCHEMA_PATH = os.path.join(ROOT, "backend", "migrations", "001_postgresql_schema.sql")

_lock = threading.Lock()
_pg_conn = None
_fallback_reason: str | None = None   # set when DATABASE_URL could not be used
_engine = "sqlite"
_dsn = SQLITE_PATH


# ---------------------------------------------------------------------------
# dialect bootstrap
# ---------------------------------------------------------------------------
def _configure() -> None:
    """Pick the storage engine once (PostgreSQL when DATABASE_URL is set)."""
    global _engine, _dsn, _pg_conn, _fallback_reason
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("SENSEX_DATABASE_URL") or ""
    if not dsn.strip():
        _engine, _dsn = "sqlite", SQLITE_PATH
        return
    if not dsn.startswith(("postgres://", "postgresql://")):
        _fallback_reason = "DATABASE_URL is not a postgres:// URL - using the local SQLite store."
        _engine, _dsn = "sqlite", SQLITE_PATH
        return
    try:
        import psycopg  # noqa: F401
    except Exception as exc:  # pragma: no cover - dependency problem
        _fallback_reason = f"psycopg is not installed ({exc}) - using the local SQLite store."
        _engine, _dsn = "sqlite", SQLITE_PATH
        return
    try:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row, connect_timeout=5)
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            cur.fetchone()
        _pg_conn = conn
        _engine, _dsn = "postgresql", _safe_dsn(dsn)
    except Exception as exc:
        _fallback_reason = f"PostgreSQL unavailable ({_short(exc)}) - using the local SQLite store."
        _engine, _dsn = "sqlite", SQLITE_PATH
        _pg_conn = None


def _short(exc: Exception) -> str:
    return " ".join(str(exc).split())[:220]


def _safe_dsn(dsn: str) -> str:
    """Never expose the password: postgres://user:***@host:port/db"""
    try:
        head, tail = dsn.split("@", 1)
        if "://" in head:
            scheme, creds = head.split("://", 1)
            if ":" in creds:
                user = creds.split(":", 1)[0]
                return f"{scheme}://{user}:***@{tail}"
        return f"***@{tail}"
    except Exception:
        return "postgresql://***"


_configure()


def engine() -> str:
    return _engine


def is_postgres() -> bool:
    return _engine == "postgresql"


def q(sql: str) -> str:
    """Translate a neutral ``?`` placeholder SQL string for PostgreSQL."""
    return sql.replace("?", "%s") if is_postgres() else sql


def _sqlite_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(SQLITE_PATH), exist_ok=True)
    conn = sqlite3.connect(SQLITE_PATH, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def get_conn():
    """Backwards-compatible handle (legacy scripts open/close it directly)."""
    if is_postgres():
        if _pg_conn is None or _pg_conn.closed:
            _configure()
        return _pg_conn
    return _sqlite_conn()


@contextmanager
def _cursor():
    """Yield a cursor under the process-wide lock (connection is closed after use)."""
    with _lock:
        if is_postgres():
            if _pg_conn is None or _pg_conn.closed:
                _configure()
                if _engine != "postgresql":
                    raise RuntimeError(_fallback_reason or "database unavailable")
            cur = _pg_conn.cursor()
            try:
                yield cur
            finally:
                cur.close()
        else:
            conn = _sqlite_conn()
            cur = conn.cursor()
            try:
                yield cur
            finally:
                cur.close()
                conn.close()


def _rows(sql: str, params: tuple = ()) -> list[dict]:
    with _cursor() as cur, _commit_if_sqlite(cur):
        cur.execute(q(sql), params)
        if cur.description is None:
            return []
        return [dict(r) for r in cur.fetchall()]


def _one(sql: str, params: tuple = ()) -> dict | None:
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _exec(sql: str, params: tuple = ()) -> int:
    with _cursor() as cur, _commit_if_sqlite(cur):
        cur.execute(q(sql), params)
        return cur.rowcount


def _insert(sql: str, params: tuple = ()) -> int:
    """INSERT returning the new primary key (works in both dialects)."""
    stmt = q(sql)
    with _cursor() as cur, _commit_if_sqlite(cur):
        if is_postgres():
            cur.execute(stmt.rstrip().rstrip(";") + " RETURNING id", params)
            row = cur.fetchone()
            return int(list(row.values())[0])
        cur.execute(stmt, params)
        return int(cur.lastrowid or 0)


class _commit_if_sqlite:
    def __init__(self, cur):
        self.cur = cur

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if not is_postgres() and exc_type is None:
            try:
                self.cur.connection.commit()
            except Exception:
                pass
        return False


# ---------------------------------------------------------------------------
# schema (neutral, dialect-rendered) - mirrored by backend/migrations/*.sql
# ---------------------------------------------------------------------------
SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE,
  name TEXT,
  role TEXT DEFAULT 'operator',
  created_at REAL
);
CREATE TABLE IF NOT EXISTS infrastructure_zones (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  zone_code TEXT,
  infrastructure_type TEXT DEFAULT 'water_main',
  asset TEXT,
  location TEXT,
  latitude REAL,
  longitude REAL,
  status TEXT DEFAULT 'NORMAL',
  risk_score REAL DEFAULT 0,
  failure_probability REAL DEFAULT 0,
  anomaly_detected INTEGER DEFAULT 0,
  created_at REAL,
  updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_zones_status ON infrastructure_zones(status);
CREATE TABLE IF NOT EXISTS sensor_readings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  recorded_at REAL NOT NULL,
  sim_tick INTEGER,
  pressure REAL, moisture REAL, vibration REAL, temperature REAL, flow REAL,
  leak_severity REAL DEFAULT 0,
  source TEXT DEFAULT 'simulator'
);
CREATE INDEX IF NOT EXISTS idx_readings_zone_time ON sensor_readings(zone_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_readings_time ON sensor_readings(recorded_at);
CREATE TABLE IF NOT EXISTS anomalies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  anomaly_type TEXT,
  severity TEXT,
  confidence REAL DEFAULT 0,
  detected_at REAL,
  evidence TEXT,
  status TEXT DEFAULT 'ACTIVE',
  peak_risk REAL DEFAULT 0,
  current_risk REAL DEFAULT 0,
  risk_score REAL DEFAULT 0,
  recommendation TEXT,
  signature TEXT,
  verification TEXT,
  updated_at REAL,
  closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_anomalies_zone ON anomalies(zone_id);
CREATE INDEX IF NOT EXISTS idx_anomalies_status ON anomalies(status);
CREATE INDEX IF NOT EXISTS idx_anomalies_time ON anomalies(detected_at);
CREATE TABLE IF NOT EXISTS risk_assessments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  anomaly_id INTEGER REFERENCES anomalies(id) ON DELETE SET NULL,
  risk_score REAL DEFAULT 0,
  failure_probability REAL DEFAULT 0,
  risk_level TEXT DEFAULT 'NORMAL',
  reason TEXT,
  confidence REAL DEFAULT 0,
  anomaly_detected INTEGER DEFAULT 0,
  sim_tick INTEGER,
  components TEXT,
  sub_scores TEXT,
  evidence TEXT,
  features TEXT,
  recommendation TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_risk_zone_time ON risk_assessments(zone_id, created_at);
CREATE INDEX IF NOT EXISTS idx_risk_level ON risk_assessments(risk_level);
CREATE INDEX IF NOT EXISTS idx_risk_time ON risk_assessments(created_at);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  risk_assessment_id INTEGER REFERENCES risk_assessments(id) ON DELETE SET NULL,
  anomaly_id INTEGER REFERENCES anomalies(id) ON DELETE SET NULL,
  alert_type TEXT NOT NULL,
  priority TEXT,
  message TEXT,
  status TEXT DEFAULT 'ACTIVE',
  risk_score REAL DEFAULT 0,
  created_at REAL,
  acknowledged_at REAL,
  resolved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_alerts_zone ON alerts(zone_id);
CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);
CREATE INDEX IF NOT EXISTS idx_alerts_time ON alerts(created_at);
CREATE TABLE IF NOT EXISTS inspections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  alert_id INTEGER REFERENCES alerts(id) ON DELETE SET NULL,
  anomaly_id INTEGER REFERENCES anomalies(id) ON DELETE SET NULL,
  assigned_to TEXT,
  status TEXT DEFAULT 'RECOMMENDED',
  notes TEXT,
  created_at REAL,
  started_at REAL,
  completed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_inspections_zone ON inspections(zone_id);
CREATE INDEX IF NOT EXISTS idx_inspections_status ON inspections(status);
CREATE INDEX IF NOT EXISTS idx_inspections_time ON inspections(created_at);
CREATE TABLE IF NOT EXISTS verification_results (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inspection_id INTEGER REFERENCES inspections(id) ON DELETE SET NULL,
  anomaly_id INTEGER REFERENCES anomalies(id) ON DELETE SET NULL,
  zone_id TEXT NOT NULL REFERENCES infrastructure_zones(id) ON DELETE CASCADE,
  before_risk REAL,
  after_risk REAL,
  before_band TEXT,
  after_band TEXT,
  verification_score REAL,
  verification_status TEXT,
  details TEXT,
  created_at REAL,
  verified_at REAL
);
CREATE INDEX IF NOT EXISTS idx_verify_zone ON verification_results(zone_id);
CREATE INDEX IF NOT EXISTS idx_verify_time ON verification_results(created_at);
CREATE TABLE IF NOT EXISTS system_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_type TEXT NOT NULL,
  zone_id TEXT REFERENCES infrastructure_zones(id) ON DELETE SET NULL,
  payload TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sys_events_type ON system_events(event_type);
CREATE INDEX IF NOT EXISTS idx_sys_events_zone ON system_events(zone_id);
CREATE INDEX IF NOT EXISTS idx_sys_events_time ON system_events(created_at);
CREATE TABLE IF NOT EXISTS signatures (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT,
  zone_id TEXT,
  vector TEXT,
  created_at REAL
);
"""

LEGACY_TABLES = ("zones", "readings", "predictions", "events", "verifications")


def _load_pg_schema() -> str:
    if not os.path.exists(PG_SCHEMA_PATH):
        raise RuntimeError(
            f"PostgreSQL schema file missing: {PG_SCHEMA_PATH}. "
            "Run backend/migrations/001_postgresql_schema.sql against your database instead."
        )
    with open(PG_SCHEMA_PATH, encoding="utf-8") as f:
        return f.read()


def _exec_script(sql: str) -> None:
    """Execute a multi-statement DDL script on either dialect."""
    with _cursor() as cur, _commit_if_sqlite(cur):
        if is_postgres():
            for chunk in sql.split(";"):
                body = "\n".join(
                    ln for ln in chunk.splitlines() if not ln.strip().startswith("--")
                ).strip()
                if body:
                    cur.execute(body)
        else:
            cur.connection.executescript(sql)


def _table_exists(name: str) -> bool:
    if is_postgres():
        return bool(_one(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
            (name,),
        ))
    return bool(_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)))


# ---------------------------------------------------------------------------
# legacy SQLite migration (prototype schema -> spec schema)
# ---------------------------------------------------------------------------
def _prepare_legacy() -> bool:
    """Step 1 (before schema creation): move the one colliding legacy table aside."""
    if is_postgres() or not _table_exists("readings"):
        return False
    if _table_exists("inspections"):
        _exec("ALTER TABLE inspections RENAME TO legacy_inspections")
    return True


def _copy_legacy() -> bool:
    """Step 2 (after schema creation): move the data into the spec schema."""
    try:
        if _table_exists("zones"):
            _exec(
                "INSERT INTO infrastructure_zones (id,name,asset,location,status,risk_score,"
                "failure_probability,anomaly_detected,updated_at,zone_code,infrastructure_type,created_at) "
                "SELECT id,name,asset,location,status,risk_score,failure_probability,anomaly_detected,"
                "COALESCE(updated_at,0), id, 'water_main', COALESCE(updated_at,0) FROM zones"
            )
        if _table_exists("readings"):
            _exec(
                "INSERT INTO sensor_readings (zone_id,recorded_at,sim_tick,pressure,moisture,vibration,"
                "temperature,flow,leak_severity,source) "
                "SELECT zone_id, ts, sim_tick, pressure, moisture, vibration, temperature, flow, "
                "COALESCE(severity,0), COALESCE(source,'simulator') FROM readings"
            )
        if _table_exists("predictions"):
            _exec(
                "INSERT INTO risk_assessments (id,zone_id,created_at,sim_tick,anomaly_detected,confidence,"
                "failure_probability,risk_score,risk_level,components,sub_scores,evidence,features,recommendation) "
                "SELECT id, zone_id, ts, sim_tick, anomaly_detected, confidence, failure_probability, risk_score, "
                "COALESCE(band,'NORMAL'), components_json, sub_scores_json, evidence_json, features_json, "
                "recommendation_json FROM predictions"
            )
        if _table_exists("events"):
            _exec(
                "INSERT INTO anomalies (id,zone_id,anomaly_type,severity,confidence,detected_at,status,peak_risk,"
                "current_risk,risk_score,evidence,recommendation,signature,updated_at,closed_at) "
                "SELECT id, zone_id, COALESCE(title,'Multi-signal anomaly'), COALESCE(band,'WATCH'), 0, "
                "COALESCE(started_at,0), COALESCE(status,'ACTIVE'), COALESCE(peak_risk,0), COALESCE(current_risk,0), "
                "COALESCE(peak_risk,0), evidence_json, recommendation_json, signature_json, updated_at, closed_at "
                "FROM events"
            )
        if _table_exists("verifications"):
            _exec(
                "INSERT INTO verification_results (id,anomaly_id,zone_id,before_risk,after_risk,before_band,"
                "after_band,verification_score,verification_status,details,created_at,verified_at) "
                "SELECT id, event_id, zone_id, before_risk, after_risk, before_band, after_band, "
                "COALESCE(before_risk,0)-COALESCE(after_risk,0), result, details_json, created_at, created_at "
                "FROM verifications"
            )
        if _table_exists("legacy_inspections"):
            _exec(
                "INSERT INTO inspections (id,zone_id,anomaly_id,status,notes,created_at,completed_at) "
                "SELECT id, zone_id, event_id, COALESCE(status,'RECOMMENDED'), notes, created_at, completed_at "
                "FROM legacy_inspections"
            )
        for t in list(LEGACY_TABLES) + ["legacy_inspections"]:
            if _table_exists(t):
                _exec(f"DROP TABLE {t}")
        return True
    except Exception as exc:  # never block startup on a best-effort migration
        print(f"[db] legacy migration incomplete: {_short(exc)} (old tables kept as legacy_*)")
        return False


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------
def init_db(zones: list[dict]) -> None:
    if is_postgres():
        _exec_script(_load_pg_schema())
    else:
        legacy = _prepare_legacy()
        _exec_script(SCHEMA_SQLITE)
        if legacy:
            copied = _copy_legacy()
            print("[db] migrated the prototype database into the spec schema" if copied
                  else "[db] prototype data left in legacy_* tables (migration incomplete)")
        if _table_exists("legacy_inspections"):
            _exec("DROP TABLE legacy_inspections")

    now = time.time()
    for z in zones:
        _upsert_zone(z, now)
    if not _one("SELECT id FROM users WHERE role = 'operator' LIMIT 1"):
        _insert(
            "INSERT INTO users (email,name,role,created_at) VALUES (?,?,?,?)",
            (os.environ.get("SENSEX_OPERATOR_EMAIL", "operator@sense-x.local"),
             "SENSE-X Operator", "operator", now),
        )


def _upsert_zone(z: dict, now: float) -> None:
    existing = _one("SELECT id FROM infrastructure_zones WHERE id = ?", (z["id"],))
    if existing:
        _exec(
            "UPDATE infrastructure_zones SET name=?, asset=?, location=?, zone_code=?, "
            "infrastructure_type=?, latitude=?, longitude=?, updated_at=? WHERE id=?",
            (z["name"], z.get("asset", ""), z.get("location", ""), z.get("zone_code", z["id"].upper()),
             z.get("infra_type", "water_main"), z.get("latitude"), z.get("longitude"), now, z["id"]),
        )
    else:
        _insert(
            "INSERT INTO infrastructure_zones (id,name,zone_code,infrastructure_type,asset,location,latitude,"
            "longitude,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (z["id"], z["name"], z.get("zone_code", z["id"].upper()), z.get("infra_type", "water_main"),
             z.get("asset", ""), z.get("location", ""), z.get("latitude"), z.get("longitude"),
             "NORMAL", now, now),
        )


# ---------------------------------------------------------------------------
# health / status
# ---------------------------------------------------------------------------
def ping() -> dict:
    try:
        _one("SELECT 1 AS ok")
        out = {"ok": True, "engine": engine(), "target": _dsn if is_postgres() else os.path.relpath(SQLITE_PATH, ROOT)}
    except Exception as exc:
        out = {"ok": False, "engine": engine(), "error": _short(exc)}
    if _fallback_reason:
        out["fallback_reason"] = _fallback_reason
    return out


def table_counts() -> dict:
    tables = ["sensor_readings", "risk_assessments", "anomalies", "alerts", "inspections",
              "verification_results", "system_events"]
    out = {}
    for t in tables:
        try:
            out[t] = int(_one(f"SELECT COUNT(*) AS n FROM {t}").get("n", 0))
        except Exception:
            out[t] = None
    return out


def health() -> dict:
    status = ping()
    status["counts"] = table_counts()
    if status.get("ok"):
        status["readings_24h"] = count_readings_since(time.time() - 86400)
    return status


# ---------------------------------------------------------------------------
# zones / readings
# ---------------------------------------------------------------------------
def zone_rows() -> list[dict]:
    return _rows("SELECT * FROM infrastructure_zones ORDER BY id")


def insert_reading(r: dict) -> int:
    return _insert(
        "INSERT INTO sensor_readings (zone_id,recorded_at,sim_tick,pressure,moisture,vibration,temperature,"
        "flow,leak_severity,source) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (r["zone_id"], r["ts"], r.get("sim_tick"), r["pressure"], r["moisture"], r["vibration"],
         r["temperature"], r["flow"], r.get("leak_severity", 0.0), r.get("source", "simulator")),
    )


def _reading_row(d: dict) -> dict:
    d = dict(d)
    d["ts"] = d.get("recorded_at")
    d["severity"] = d.get("leak_severity")
    return d


def recent_readings(zone_id: str | None = None, limit: int = 200) -> list[dict]:
    limit = max(1, min(int(limit), 5000))
    if zone_id:
        rows = _rows(
            "SELECT * FROM (SELECT * FROM sensor_readings WHERE zone_id=? ORDER BY recorded_at DESC LIMIT ?) "
            "t ORDER BY recorded_at ASC",
            (zone_id, limit),
        )
    else:
        rows = _rows(
            "SELECT * FROM (SELECT * FROM sensor_readings ORDER BY recorded_at DESC LIMIT ?) "
            "t ORDER BY recorded_at ASC",
            (limit,),
        )
    return [_reading_row(r) for r in rows]


def latest_reading(zone_id: str) -> dict | None:
    row = _one("SELECT * FROM sensor_readings WHERE zone_id=? ORDER BY recorded_at DESC LIMIT 1", (zone_id,))
    return _reading_row(row) if row else None


def count_readings_since(since_ts: float) -> int:
    row = _one("SELECT COUNT(*) AS n FROM sensor_readings WHERE recorded_at >= ?", (since_ts,))
    return int(row.get("n", 0)) if row else 0


def readings_range(zone_id: str, since_ts: float, until_ts: float | None = None,
                   max_points: int = 300, force_aggregate: bool = False) -> dict:
    """Readings for a time range, aggregated server-side for long ranges.

    Returns raw rows when the range is small, otherwise bucketed averages
    (one point per bucket) so the browser never receives thousands of rows.
    """
    until = until_ts if until_ts is not None else time.time()
    since = min(since_ts, until)
    max_points = max(20, min(int(max_points), 2000))
    total = int((_one(
        "SELECT COUNT(*) AS n FROM sensor_readings WHERE zone_id=? AND recorded_at>=? AND recorded_at<=?",
        (zone_id, since, until),
    ) or {"n": 0})["n"])

    aggregated = force_aggregate or total > max_points
    if not aggregated:
        rows = _rows(
            "SELECT * FROM sensor_readings WHERE zone_id=? AND recorded_at>=? AND recorded_at<=? "
            "ORDER BY recorded_at ASC",
            (zone_id, since, until),
        )
        return {"zone_id": zone_id, "since": since, "until": until, "count": total,
                "aggregated": False, "readings": [_reading_row(r) for r in rows]}

    stride = max(1, -(-total // max_points))
    rows = _rows(
        "SELECT bucket, MIN(recorded_at) AS recorded_at, AVG(pressure) AS pressure, "
        "AVG(moisture) AS moisture, AVG(vibration) AS vibration, AVG(temperature) AS temperature, "
        "AVG(flow) AS flow, COUNT(*) AS samples "
        "FROM (SELECT *, CAST((ROW_NUMBER() OVER (ORDER BY recorded_at) - 1) / CAST(? AS INTEGER) AS INTEGER) "
        "AS bucket FROM sensor_readings WHERE zone_id=? AND recorded_at>=? AND recorded_at<=?) t "
        "GROUP BY bucket ORDER BY bucket",
        (stride, zone_id, since, until),
    )
    out = []
    for r in rows:
        d = _reading_row(r)
        d["pressure"] = round(float(r["pressure"]), 4)
        d["moisture"] = round(float(r["moisture"]), 3)
        d["vibration"] = round(float(r["vibration"]), 4)
        d["temperature"] = round(float(r["temperature"]), 3)
        d["flow"] = round(float(r["flow"]), 3)
        out.append(d)
    return {"zone_id": zone_id, "since": since, "until": until, "count": total,
            "aggregated": True, "bucket_seconds": stride, "readings": out}


def delete_readings_before(cutoff_ts: float) -> int:
    return _exec("DELETE FROM sensor_readings WHERE recorded_at < ?", (cutoff_ts,))


# ---------------------------------------------------------------------------
# risk assessments (every scoring tick)
# ---------------------------------------------------------------------------
def insert_prediction(p: dict) -> int:
    reason = p.get("reason") or p.get("recommendation", {}).get("detected", "")
    rid = _insert(
        "INSERT INTO risk_assessments (zone_id,anomaly_id,created_at,sim_tick,anomaly_detected,confidence,"
        "failure_probability,risk_score,risk_level,reason,components,sub_scores,evidence,features,recommendation) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (p["zone_id"], p.get("anomaly_id"), p["ts"], p.get("sim_tick"), int(p["anomaly_detected"]),
         p["confidence"], p["failure_probability"], p["risk_score"], p["band"], str(reason)[:400],
         json.dumps(p["components"]), json.dumps(p["sub_scores"]), json.dumps(p["evidence"]),
         json.dumps(p.get("features", {})), json.dumps(p["recommendation"])),
    )
    return rid


def insert_risk_assessment(p: dict) -> int:
    return insert_prediction(p)


def _risk_row(d: dict) -> dict:
    d = dict(d)
    d["ts"] = d.get("created_at")
    d["band"] = d.get("risk_level") or "NORMAL"
    for src, dst in (("components", "components"), ("sub_scores", "sub_scores"),
                     ("evidence", "evidence"), ("recommendation", "recommendation"),
                     ("features", "features")):
        if isinstance(d.get(src), str):
            try:
                d[dst] = json.loads(d[src] or "{}")
            except Exception:
                d[dst] = {}
    return d


def recent_predictions(zone_id: str, limit: int = 120) -> list[dict]:
    rows = _rows(
        "SELECT * FROM (SELECT * FROM risk_assessments WHERE zone_id=? ORDER BY created_at DESC LIMIT ?) "
        "t ORDER BY created_at ASC",
        (zone_id, limit),
    )
    return [_risk_row(r) for r in rows]


def get_assessment(assessment_id: int) -> dict | None:
    row = _one("SELECT * FROM risk_assessments WHERE id=?", (assessment_id,))
    return _risk_row(row) if row else None


def latest_assessment(zone_id: str) -> dict | None:
    row = _one("SELECT * FROM risk_assessments WHERE zone_id=? ORDER BY created_at DESC LIMIT 1", (zone_id,))
    return _risk_row(row) if row else None


def update_zone_status(zone_id: str, status: str, risk: float, prob: float, anomaly: bool) -> None:
    _exec(
        "UPDATE infrastructure_zones SET status=?, risk_score=?, failure_probability=?, anomaly_detected=?, "
        "updated_at=? WHERE id=?",
        (status, risk, prob, int(anomaly), time.time(), zone_id),
    )


# ---------------------------------------------------------------------------
# anomalies (the "event" the dashboard tracks)
# ---------------------------------------------------------------------------
def _anomaly_row(d: dict | None) -> dict | None:
    if not d:
        return None
    d = dict(d)
    d["title"] = d.get("anomaly_type") or "Multi-signal anomaly"
    d["band"] = d.get("severity") or "WATCH"
    d["started_at"] = d.get("detected_at")
    for src in ("evidence", "recommendation", "signature", "verification"):
        if isinstance(d.get(src), str):
            try:
                d[src] = json.loads(d[src] or "{}")
            except Exception:
                d[src] = {}
    return d


def open_event(zone_id: str, title: str, band: str, risk: float, evidence: dict, rec: dict,
               signature: dict) -> int:
    now = time.time()
    return _insert(
        "INSERT INTO anomalies (zone_id,anomaly_type,severity,confidence,detected_at,status,peak_risk,"
        "current_risk,risk_score,evidence,recommendation,signature,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (zone_id, title or "Multi-signal anomaly", band, float(evidence.get("confidence", 0) or 0), now,
         "ACTIVE", risk, risk, risk, json.dumps(evidence), json.dumps(rec),
         json.dumps(signature or {}), now),
    )


def update_event(eid: int, band: str, risk: float, evidence: dict, rec: dict) -> None:
    _exec(
        "UPDATE anomalies SET anomaly_type=CASE WHEN ? >= peak_risk THEN ? ELSE anomaly_type END, "
        "severity=CASE WHEN ? >= peak_risk THEN ? ELSE severity END, current_risk=?, "
        "peak_risk=CASE WHEN ? > peak_risk THEN ? ELSE peak_risk END, risk_score=peak_risk, updated_at=?, "
        "evidence=?, recommendation=?, confidence=? WHERE id=?",
        (risk, rec.get("detected") or "Multi-signal anomaly", risk, band, risk, risk, risk, time.time(),
         json.dumps(evidence), json.dumps(rec), float(evidence.get("confidence", 0) or 0), eid),
    )


def close_event(eid: int, status: str = "RECOVERED") -> None:
    now = time.time()
    _exec("UPDATE anomalies SET status=?, closed_at=?, updated_at=? WHERE id=?", (status, now, now, eid))


def get_open_event(zone_id: str) -> dict | None:
    return _anomaly_row(_one(
        "SELECT * FROM anomalies WHERE zone_id=? AND status='ACTIVE' ORDER BY id DESC LIMIT 1", (zone_id,)))


def get_latest_event(zone_id: str) -> dict | None:
    return _anomaly_row(_one("SELECT * FROM anomalies WHERE zone_id=? ORDER BY id DESC LIMIT 1", (zone_id,)))


def get_event(eid: int) -> dict | None:
    return _anomaly_row(_one("SELECT * FROM anomalies WHERE id=?", (eid,)))


def list_events(limit: int = 20) -> list[dict]:
    rows = _rows("SELECT * FROM (SELECT * FROM anomalies ORDER BY id DESC LIMIT ?) t ORDER BY id ASC",
                 (max(1, min(int(limit), 500),),))
    return [_anomaly_row(r) for r in rows]


# ---------------------------------------------------------------------------
# risk assessments <-> anomaly link (kept current for the newest row)
# ---------------------------------------------------------------------------
def link_assessment_to_anomaly(zone_id: str, anomaly_id: int) -> None:
    _exec(
        "UPDATE risk_assessments SET anomaly_id=? WHERE id=("
        "SELECT id FROM risk_assessments WHERE zone_id=? ORDER BY created_at DESC, id DESC LIMIT 1)",
        (anomaly_id, zone_id),
    )


# ---------------------------------------------------------------------------
# alerts
# ---------------------------------------------------------------------------
def _alert_row(d: dict | None) -> dict | None:
    if not d:
        return None
    return dict(d)


def create_alert(zone_id: str, alert_type: str, priority: str, message: str,
                 risk_score: float, risk_assessment_id: int | None = None,
                 anomaly_id: int | None = None) -> int:
    now = time.time()
    return _insert(
        "INSERT INTO alerts (zone_id,risk_assessment_id,anomaly_id,alert_type,priority,message,status,"
        "risk_score,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (zone_id, risk_assessment_id, anomaly_id, alert_type, priority, message, "ACTIVE", risk_score, now),
    )


def get_open_alert(zone_id: str) -> dict | None:
    """Unresolved alert for the zone: ACTIVE or ACKNOWLEDGED (never RESOLVED)."""
    return _alert_row(_one(
        "SELECT * FROM alerts WHERE zone_id=? AND status IN ('ACTIVE','ACKNOWLEDGED') "
        "ORDER BY id DESC LIMIT 1", (zone_id,)))


def get_alert(alert_id: int) -> dict | None:
    return _alert_row(_one("SELECT * FROM alerts WHERE id=?", (alert_id,)))


def update_alert(alert_id: int, *, status: str | None = None, alert_type: str | None = None,
                 priority: str | None = None, message: str | None = None,
                 risk_score: float | None = None) -> None:
    sets, params = [], []
    if status is not None:
        sets.append("status=?")
        params.append(status)
        if status == "ACKNOWLEDGED":
            sets.append("acknowledged_at=?")
            params.append(time.time())
        if status in ("RESOLVED", "CLOSED"):
            sets.append("resolved_at=?")
            params.append(time.time())
    if alert_type is not None:
        sets.append("alert_type=?")
        params.append(alert_type)
    if priority is not None:
        sets.append("priority=?")
        params.append(priority)
    if message is not None:
        sets.append("message=?")
        params.append(message)
    if risk_score is not None:
        sets.append("risk_score=?")
        params.append(risk_score)
    if not sets:
        return
    params.append(alert_id)
    _exec(f"UPDATE alerts SET {', '.join(sets)} WHERE id=?", tuple(params))


def list_alerts(limit: int = 50, status: str | None = None, active_only: bool = False) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    if active_only:
        rows = _rows("SELECT * FROM (SELECT * FROM alerts WHERE status IN ('ACTIVE','ACKNOWLEDGED') "
                     "ORDER BY id DESC LIMIT ?) t ORDER BY id ASC", (limit,))
    elif status:
        rows = _rows("SELECT * FROM (SELECT * FROM alerts WHERE status=? ORDER BY id DESC LIMIT ?) t "
                     "ORDER BY id ASC", (status, limit))
    else:
        rows = _rows("SELECT * FROM (SELECT * FROM alerts ORDER BY id DESC LIMIT ?) t ORDER BY id ASC",
                     (limit,))
    return [dict(r) for r in rows]


def count_active_alerts() -> int:
    row = _one("SELECT COUNT(*) AS n FROM alerts WHERE status IN ('ACTIVE','ACKNOWLEDGED')")
    return int(row.get("n", 0)) if row else 0


# ---------------------------------------------------------------------------
# inspections
# ---------------------------------------------------------------------------
def create_inspection(event_id: int | None, zone_id: str, status: str, notes: str,
                      alert_id: int | None = None, assigned_to: str | None = None) -> int:
    now = time.time()
    started = now if status in ("IN_PROGRESS", "COMPLETED") else None
    return _insert(
        "INSERT INTO inspections (zone_id,alert_id,anomaly_id,assigned_to,status,notes,created_at,started_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (zone_id, alert_id, event_id, assigned_to, status, notes, now, started),
    )


def update_inspection(iid: int, status: str, notes: str | None = None) -> None:
    now = time.time()
    if status in ("IN_PROGRESS", "COMPLETED"):
        _exec("UPDATE inspections SET started_at=COALESCE(started_at, ?) WHERE id=?", (now, iid))
    if status == "COMPLETED":
        if notes is not None:
            _exec("UPDATE inspections SET status=?, notes=?, completed_at=? WHERE id=?",
                  (status, notes, now, iid))
        else:
            _exec("UPDATE inspections SET status=?, completed_at=? WHERE id=?", (status, now, iid))
    else:
        if notes is not None:
            _exec("UPDATE inspections SET status=?, notes=? WHERE id=?", (status, notes, iid))
        else:
            _exec("UPDATE inspections SET status=? WHERE id=?", (status, iid))


def _inspection_row(d: dict) -> dict:
    d = dict(d)
    d["event_id"] = d.get("anomaly_id")
    return d


def list_inspections(limit: int = 20) -> list[dict]:
    rows = _rows("SELECT * FROM (SELECT * FROM inspections ORDER BY id DESC LIMIT ?) t ORDER BY id ASC",
                 (max(1, min(int(limit), 500)),))
    return [_inspection_row(r) for r in rows]


def get_inspection_for_anomaly(anomaly_id: int) -> dict | None:
    row = _one("SELECT * FROM inspections WHERE anomaly_id=? ORDER BY id DESC LIMIT 1", (anomaly_id,))
    return _inspection_row(row) if row else None


# ---------------------------------------------------------------------------
# verification results (before / after repair)
# ---------------------------------------------------------------------------
def insert_verification(event_id: int | None, zone_id: str, before: dict, after: dict, result: str,
                        details: dict, inspection_id: int | None = None) -> int:
    now = time.time()
    score = round(float(before.get("risk_score", 0)) - float(after.get("risk_score", 0)), 1)
    return _insert(
        "INSERT INTO verification_results (inspection_id,anomaly_id,zone_id,before_risk,after_risk,before_band,"
        "after_band,verification_score,verification_status,details,created_at,verified_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (inspection_id, event_id, zone_id, before.get("risk_score"), after.get("risk_score"),
         before.get("band"), after.get("band"), score, result, json.dumps(details), now, now),
    )


def _verification_row(d: dict) -> dict:
    d = dict(d)
    d["event_id"] = d.get("anomaly_id")
    d["result"] = d.get("verification_status")
    if isinstance(d.get("details"), str):
        try:
            d["details"] = json.loads(d["details"] or "{}")
        except Exception:
            d["details"] = {}
    return d


def list_verifications(limit: int = 20) -> list[dict]:
    rows = _rows("SELECT * FROM (SELECT * FROM verification_results ORDER BY id DESC LIMIT ?) t "
                 "ORDER BY id ASC", (max(1, min(int(limit), 500)),))
    return [_verification_row(r) for r in rows]


# ---------------------------------------------------------------------------
# audit / event log
# ---------------------------------------------------------------------------
def log_system_event(event_type: str, zone_id: str | None = None, payload: dict | None = None) -> int:
    return _insert(
        "INSERT INTO system_events (event_type,zone_id,payload,created_at) VALUES (?,?,?,?)",
        (event_type, zone_id, json.dumps(payload or {}), time.time()),
    )


def _system_event_row(d: dict) -> dict:
    d = dict(d)
    if isinstance(d.get("payload"), str):
        try:
            d["payload"] = json.loads(d["payload"] or "{}")
        except Exception:
            d["payload"] = {}
    return d


def list_system_events(limit: int = 40, event_type: str | None = None) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    if event_type:
        rows = _rows("SELECT * FROM (SELECT * FROM system_events WHERE event_type=? ORDER BY id DESC LIMIT ?) "
                     "t ORDER BY id ASC", (event_type, limit))
    else:
        rows = _rows("SELECT * FROM (SELECT * FROM system_events ORDER BY id DESC LIMIT ?) t ORDER BY id ASC",
                     (limit,))
    return [_system_event_row(r) for r in rows]


# ---------------------------------------------------------------------------
# ML signatures (historical failure patterns)
# ---------------------------------------------------------------------------
def add_signature(source: str, zone_id: str, vector: dict) -> None:
    _insert("INSERT INTO signatures (source,zone_id,vector,created_at) VALUES (?,?,?,?)",
            (source, zone_id, json.dumps(vector), time.time()))


def list_signatures() -> list[dict]:
    rows = _rows("SELECT * FROM signatures ORDER BY id DESC LIMIT 50")
    out = []
    for r in rows:
        d = dict(r)
        raw = d.pop("vector", d.pop("vector_json", "{}"))
        if isinstance(raw, str):
            try:
                d["vector"] = json.loads(raw or "{}")
            except Exception:
                d["vector"] = {}
        else:
            d["vector"] = raw
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# retention
# ---------------------------------------------------------------------------
def prune(keep_per_zone: int = RETENTION_MAX_READINGS_PER_ZONE,
          retention_days: float = RETENTION_DAYS) -> None:
    """Keep the store bounded: newest N rows per zone + a time-based window."""
    keep = max(200, int(keep_per_zone))
    _exec(
        "DELETE FROM sensor_readings WHERE id NOT IN (SELECT id FROM (SELECT id FROM sensor_readings "
        "ORDER BY recorded_at DESC LIMIT ?) newer) ",
        (keep * 4,),
    )
    # per-zone cap (portable: delete rows older than the zone's Nth newest)
    for z in zone_rows():
        _exec(
            "DELETE FROM sensor_readings WHERE zone_id=? AND recorded_at < ("
            "SELECT MIN(recorded_at) FROM (SELECT recorded_at FROM sensor_readings WHERE zone_id=? "
            "ORDER BY recorded_at DESC LIMIT ?) cutoff)",
            (z["id"], z["id"], keep),
        )
    if retention_days and retention_days > 0:
        delete_readings_before(time.time() - float(retention_days) * 86400)
    # keep risk assessments bounded as well (they grow 1:1 with ticks)
    _exec(
        "DELETE FROM risk_assessments WHERE id NOT IN (SELECT id FROM (SELECT id FROM risk_assessments "
        "ORDER BY created_at DESC LIMIT ?) newer)",
        (keep * 4,),
    )
    _exec(
        "DELETE FROM system_events WHERE id NOT IN (SELECT id FROM (SELECT id FROM system_events "
        "ORDER BY created_at DESC LIMIT 2000) newer)"
    )
