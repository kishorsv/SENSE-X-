"""SENSE-X backend: sensor API, AI pipeline, risk engine, alerts, realtime.

Run:  uvicorn app.main:app --reload --port 8000   (from backend/)

Pipeline (spec section 1):
  sensor / simulator -> POST /api/sensors/readings -> database -> AI/ML ->
  risk engine -> realtime event -> dashboard -> alert -> inspection ->
  verification -> database update.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Path, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool

from .config import (
    AI_ANALYSIS_TIMEOUT_S,
    AI_RATE_LIMIT_PER_MIN,
    ALERT_CRITICAL_RISK,
    ALERT_WARNING_RISK,
    BANDS,
    DEFAULT_RANGE,
    HISTORY_RANGES,
    LEAK_RAMP_TICKS,
    MAX_POINTS_PER_RANGE,
    RISK_WEIGHTS,
    SENSORS,
    TICK_SECONDS,
    WATCH_RISK,
    WINDOW,
    ZONES,
    band_for,
)
from . import db
from .ml import load_bundle
from .pipeline import score_window, with_trajectory
from .risk import sub_scores
from .simulator import SensorHub

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
METRICS_PATH = os.path.join(ROOT, "data", "model", "metrics.json")
EXPERIMENTS_PATH = os.path.join(ROOT, "data", "experiments.json")
VERSION = "2.0.0"
CORS_ORIGINS = [o.strip() for o in os.environ.get("SENSEX_CORS_ORIGINS", "*").split(",") if o.strip()] or ["*"]
AI_RATE_LIMIT = int(os.environ.get("AI_RATE_LIMIT_PER_MIN") or AI_RATE_LIMIT_PER_MIN)

app = FastAPI(title="SENSE-X API", version=VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

ZONE_META = {z["id"]: z for z in ZONES}

# ---------------------------------------------------------------------------
# runtime state
# ---------------------------------------------------------------------------
S = {
    "running": False,
    "tick": 0,
    "hub": SensorHub(seed=7),
    "bundle": None,
    "windows": {z["id"]: deque(maxlen=WINDOW) for z in ZONES},
    "composite_hist": {z["id"]: deque(maxlen=15) for z in ZONES},
    "risk_hist": {z["id"]: deque(maxlen=90) for z in ZONES},
    "current": {},
    "transitions": {z["id"]: [] for z in ZONES},
    "normal_streak": {z["id"]: 0 for z in ZONES},
    "active_event": {z["id"]: None for z in ZONES},
    "last_assessment": {z["id"]: None for z in ZONES},
    "clients": [],
    "last_tick_wall": 0.0,
    "started_at": time.time(),
    "seq": 0,
    "status_dirty": True,
    "last_status": 0.0,
    "last_heartbeat": 0.0,
    "health_cached": None,
    "health_cached_at": 0.0,
    "errors": [],
}

_outbox: deque[dict] = deque(maxlen=400)
_outbox_lock = threading.Lock()
_ai_hits: dict[str, deque] = defaultdict(deque)

ZONE_STATE_TEMPLATE = {
    "risk_score": 0.0,
    "band": "NORMAL",
    "failure_probability": 0.0,
    "confidence": 0.0,
    "anomaly_detected": False,
    "latest": {},
}


def ensure_state() -> None:
    for z in ZONES:
        S["current"].setdefault(z["id"], dict(ZONE_STATE_TEMPLATE))


def note_error(message: str) -> None:
    S["errors"] = ([{"ts": time.time(), "message": str(message)[:300]}] + S["errors"])[:10]


# ---------------------------------------------------------------------------
# realtime fan-out (sync producers -> event loop)
# ---------------------------------------------------------------------------
def emit(msg: dict) -> None:
    """Queue one realtime event (thread-safe, never blocks)."""
    with _outbox_lock:
        S["seq"] += 1
        msg["seq"] = S["seq"]
        msg["server_time"] = time.time()
        _outbox.append(msg)


def request_status() -> None:
    S["status_dirty"] = True


async def flush_outbox() -> None:
    with _outbox_lock:
        if not _outbox:
            return
        if not S["clients"]:
            _outbox.clear()
            return
        batch = list(_outbox)
        _outbox.clear()
    payload = json.dumps({"type": "events", "events": batch}, default=str)
    dead = []
    for ws in list(S["clients"]):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in S["clients"]:
            S["clients"].remove(ws)


async def send_status(ws: WebSocket | None = None) -> None:
    try:
        payload = json.dumps({"type": "status", "seq": S["seq"], "server_time": time.time(),
                              "status": build_status()}, default=str)
    except Exception as exc:  # never kill the socket over one bad payload
        note_error(f"status build failed: {exc}")
        return
    if ws is not None:
        try:
            await ws.send_text(payload)
        except Exception:
            pass
    else:
        await flush_outbox()
        for client in list(S["clients"]):
            try:
                await client.send_text(payload)
            except Exception:
                if client in S["clients"]:
                    S["clients"].remove(client)


# ---------------------------------------------------------------------------
# scoring one zone
# ---------------------------------------------------------------------------
def process_zone(zone_id: str, reading: dict, source: str = "simulator") -> dict | None:
    win = S["windows"][zone_id]
    win.append(reading)

    emit({
        "type": "reading",
        "zone_id": zone_id,
        "ts": reading["ts"],
        "sim_tick": reading.get("sim_tick"),
        "source": source,
        "readings": {s: round(float(reading[s]), 4) for s in SENSORS},
        "window_fill": len(win),
        "window_ready": len(win) >= WINDOW,
    })

    if len(win) < WINDOW:
        return None
    bundle = S["bundle"]
    zone_meta = ZONE_META[zone_id]
    res = score_window(
        bundle,
        list(win),
        zone_id,
        history=list(S["composite_hist"][zone_id]),
        signatures=db.list_signatures(),
        zone_meta=zone_meta,
    )
    S["composite_hist"][zone_id].append(res["composite"])

    rh = list(S["risk_hist"][zone_id]) + [res["risk_score"]]
    res = with_trajectory(res, rh)
    res["ts"] = reading["ts"]
    res["sim_tick"] = reading.get("sim_tick")
    res["source"] = source
    res["window_samples"] = len(win)

    prev_band = S["current"][zone_id]["band"]
    if res["band"] != prev_band:
        S["transitions"][zone_id].append({"band": res["band"], "ts": reading["ts"], "risk": res["risk_score"]})
        S["transitions"][zone_id] = S["transitions"][zone_id][-12:]
        db.log_system_event(
            "RISK_SCORE_CHANGED", zone_id,
            {"from": prev_band, "to": res["band"], "risk_score": res["risk_score"],
             "failure_probability": res["failure_probability"], "ts": reading["ts"]},
        )

    S["current"][zone_id] = res
    S["risk_hist"][zone_id].append(res["risk_score"])

    assessment_id = db.insert_prediction(
        {
            "zone_id": zone_id,
            "ts": reading["ts"],
            "sim_tick": reading.get("sim_tick"),
            "anomaly_detected": res["anomaly_detected"],
            "confidence": res["confidence"],
            "failure_probability": res["failure_probability"],
            "risk_score": res["risk_score"],
            "band": res["band"],
            "reason": res["recommendation"].get("detected", ""),
            "components": res["components"],
            "sub_scores": res["sub_scores"],
            "evidence": res["evidence"],
            "features": {},
            "recommendation": res["recommendation"],
        }
    )
    S["last_assessment"][zone_id] = assessment_id
    db.update_zone_status(zone_id, res["band"], res["risk_score"], res["failure_probability"], res["anomaly_detected"])

    band_changed = res["band"] != prev_band
    recovered = manage_event(zone_id, res, band_changed=band_changed)
    manage_alerts(zone_id, res, recovered=recovered)

    emit({
        "type": "risk",
        "zone_id": zone_id,
        "ts": reading["ts"],
        "risk_score": res["risk_score"],
        "band": res["band"],
        "previous_band": prev_band,
        "failure_probability": res["failure_probability"],
        "confidence": res["confidence"],
        "anomaly_detected": res["anomaly_detected"],
        "risk_assessment_id": assessment_id,
        "trajectory": res.get("trajectory", {}),
    })
    if res["band"] != prev_band:
        request_status()
    return res


def manage_event(zone_id: str, res: dict, band_changed: bool = False) -> bool:
    """Anomaly event lifecycle. Returns True when an event just recovered."""
    eid = S["active_event"][zone_id]
    recovered = False
    if res["risk_score"] >= WATCH_RISK:
        S["normal_streak"][zone_id] = 0
        if eid is None:
            detected = res["recommendation"]["detected"]
            if detected in ("No abnormality detected", ""):
                hot = [s["label"] for s in res["evidence"]["sensors"] if s["sub_score"] >= 30]
                detected = ("Multi-signal anomaly led by " + ", ".join(hot)) if hot else \
                    "Coherent multi-signal drift outside the learned healthy envelope"
            eid = db.open_event(
                zone_id,
                detected,
                res["band"],
                res["risk_score"],
                res["evidence"],
                res["recommendation"],
                res["evidence"].get("historical_pattern", {}),
            )
            S["active_event"][zone_id] = eid
            db.link_assessment_to_anomaly(zone_id, eid)
            db.create_inspection(eid, zone_id, "RECOMMENDED", res["recommendation"]["action"])
            db.log_system_event(
                "ANOMALY_DETECTED", zone_id,
                {"anomaly_id": eid, "anomaly_type": res["recommendation"]["detected"],
                 "risk_score": res["risk_score"], "risk_level": res["band"],
                 "confidence": res["confidence"],
                 "evidence": [s["label"] for s in res["evidence"]["sensors"] if s["sub_score"] >= 30]},
            )
            emit({"type": "anomaly", "action": "opened", "anomaly": db.get_event(eid)})
        else:
            db.update_event(eid, res["band"], res["risk_score"], res["evidence"], res["recommendation"])
            if band_changed:      # only push a frame when the classification actually moved
                emit({"type": "anomaly", "action": "updated", "anomaly": db.get_event(eid)})
    elif eid is not None:
        S["normal_streak"][zone_id] += 1
        if S["normal_streak"][zone_id] >= 5:
            db.close_event(eid, status="RECOVERED")
            db.log_system_event("ANOMALY_RESOLVED", zone_id,
                                {"anomaly_id": eid, "risk_score": res["risk_score"]})
            emit({"type": "anomaly", "action": "closed", "anomaly": db.get_event(eid)})
            S["active_event"][zone_id] = None
            S["normal_streak"][zone_id] = 0
            recovered = True
    return recovered


def alert_message(kind: str, zone: dict, res: dict) -> str:
    hot = [s["label"] for s in res["evidence"]["sensors"] if s["sub_score"] >= 30]
    evidence = ", ".join(hot) if hot else "multi-signal deviation"
    return (
        f"{kind} EARLY WARNING — {zone['name']} — risk {res['risk_score']:.0f}/100 — "
        f"failure probability {res['failure_probability']:.0f}% — evidence: {evidence} — "
        f"recommended action: {res['recommendation']['action']}"
    )


def manage_alerts(zone_id: str, res: dict, recovered: bool = False) -> None:
    """Spec section 7: WARNING alert at >= 61, CRITICAL alert at >= 81."""
    risk = float(res["risk_score"])
    open_alert = db.get_open_alert(zone_id)
    zone = ZONE_META[zone_id]

    if risk >= ALERT_CRITICAL_RISK:
        kind, priority = "CRITICAL", "HIGH"
    elif risk >= ALERT_WARNING_RISK:
        kind, priority = "WARNING", "MEDIUM"
    else:
        kind = None

    if kind:
        # an alert never downgrades: a CRITICAL alert stays CRITICAL until it
        # resolves, only its score/message are refreshed while risk falls back
        rank = {"WARNING": 1, "CRITICAL": 2}
        desired = kind
        if open_alert and rank.get(open_alert["alert_type"], 0) > rank[kind]:
            desired = open_alert["alert_type"]
        priority = "HIGH" if desired == "CRITICAL" else "MEDIUM"
        message = alert_message(desired, zone, res)
        if open_alert is None:
            aid = db.create_alert(
                zone_id, desired, priority, message, risk,
                S["last_assessment"].get(zone_id), S["active_event"].get(zone_id),
            )
            db.log_system_event("ALERT_CREATED", zone_id,
                                {"alert_id": aid, "alert_type": desired, "priority": priority,
                                 "risk_score": risk, "failure_probability": res["failure_probability"],
                                 "message": message})
            emit({"type": "alert", "action": "created", "alert": db.get_alert(aid)})
            request_status()
        elif open_alert["alert_type"] != desired:
            db.update_alert(open_alert["id"], alert_type=desired, priority=priority, message=message,
                            risk_score=risk, status="ACTIVE")
            db.log_system_event("ALERT_ESCALATED", zone_id,
                                {"alert_id": open_alert["id"], "alert_type": desired,
                                 "from": open_alert["alert_type"], "risk_score": risk})
            emit({"type": "alert", "action": "escalated", "alert": db.get_alert(open_alert["id"])})
            request_status()
        elif abs(float(open_alert.get("risk_score") or 0) - risk) >= 3.0:
            db.update_alert(open_alert["id"], risk_score=risk, message=message)
            emit({"type": "alert", "action": "updated", "alert": db.get_alert(open_alert["id"])})
    elif (open_alert is not None and risk < WATCH_RISK
          and (recovered or S["active_event"].get(zone_id) is None
               or S["normal_streak"][zone_id] >= 5)):
        db.update_alert(open_alert["id"], status="RESOLVED")
        db.log_system_event("ALERT_RESOLVED", zone_id,
                            {"alert_id": open_alert["id"], "risk_score": risk})
        emit({"type": "alert", "action": "resolved", "alert": db.get_alert(open_alert["id"])})
        request_status()


# ---------------------------------------------------------------------------
# tick loop
# ---------------------------------------------------------------------------
def run_ticks(n: int = 1) -> list[dict]:
    results = []
    for _ in range(n):
        S["tick"] += 1
        for reading in S["hub"].tick():
            db.insert_reading(reading)
            res = process_zone(reading["zone_id"], reading)
            if res:
                results.append(res)
    if S["tick"] % 30 == 0:
        try:
            db.prune()
        except Exception as exc:
            note_error(f"retention prune failed: {exc}")
    S["last_tick_wall"] = time.time()
    if S["tick"] % 5 == 0:
        request_status()
    return results


def reset_state() -> None:
    """Full demo reset - shared by POST /simulate?action=reset and the experiments."""
    S["running"] = False
    for z in ZONES:
        eid = S["active_event"].get(z["id"])
        if eid:
            db.close_event(eid, status="INTERRUPTED")
        alert = db.get_open_alert(z["id"])
        if alert:
            db.update_alert(alert["id"], status="RESOLVED")
    S["hub"] = SensorHub(seed=7)
    for z in ZONES:
        S["windows"][z["id"]].clear()
        S["composite_hist"][z["id"]].clear()
        S["risk_hist"][z["id"]].clear()
        S["transitions"][z["id"]] = []
        S["active_event"][z["id"]] = None
        S["last_assessment"][z["id"]] = None
        S["normal_streak"][z["id"]] = 0
        S["current"][z["id"]] = dict(ZONE_STATE_TEMPLATE)
    S["tick"] = 0
    db.log_system_event("SIMULATION_RESET", None, {"tick": 0})
    request_status()


async def realtime_loop() -> None:
    ensure_state()
    next_tick = time.time()
    while True:
        await asyncio.sleep(0.25)
        now = time.time()
        if S["running"] and now >= next_tick:
            try:
                run_ticks(1)
            except Exception as exc:  # keep the demo alive even if one tick fails
                note_error(f"tick error: {exc}")
                print("tick error:", exc)
            next_tick = now + TICK_SECONDS
        try:
            if S["clients"]:
                if now - S["last_heartbeat"] >= 10:
                    S["last_heartbeat"] = now
                    emit({"type": "heartbeat"})
                if S["status_dirty"] or now - S["last_status"] >= 5:
                    S["status_dirty"] = False
                    S["last_status"] = now
                    emit({"type": "status", "status": build_status()})
                await flush_outbox()
            else:
                S["status_dirty"] = True
                with _outbox_lock:
                    _outbox.clear()
        except Exception as exc:
            note_error(f"realtime error: {exc}")


def reconcile_stale_state() -> int:
    """Close alerts/anomalies left ACTIVE by a previous process.

    A restart (or a demo script run against the live database) can leave
    warnings that no live window owns any more. Reconcile them at startup so the
    dashboard never shows a CRITICAL warning for a zone that is actually NORMAL.
    """
    closed = 0
    for z in ZONES:
        ev = db.get_open_event(z["id"])
        if ev:
            db.close_event(ev["id"], status="INTERRUPTED")
            db.log_system_event("ANOMALY_RESOLVED", z["id"],
                                {"anomaly_id": ev["id"], "reason": "stale state reconciled at startup"})
            closed += 1
        alert = db.get_open_alert(z["id"])
        if alert:
            db.update_alert(alert["id"], status="RESOLVED")
            db.log_system_event("ALERT_RESOLVED", z["id"],
                                {"alert_id": alert["id"], "reason": "stale state reconciled at startup"})
            closed += 1
        db.update_zone_status(z["id"], "NORMAL", 0, 0, False)
    if closed:
        db.log_system_event("STATE_RECONCILED", None, {"records": closed})
        request_status()
    return closed


@app.on_event("startup")
async def startup() -> None:
    try:
        db.init_db(ZONES)
    except Exception as exc:
        note_error(f"database init failed: {exc}")
        print("[db] init failed:", exc)
    try:
        n = reconcile_stale_state()
        if n:
            print(f"[startup] reconciled {n} stale record(s) left by a previous process")
    except Exception as exc:
        note_error(f"startup reconcile failed: {exc}")
    S["bundle"] = load_bundle()
    if S["bundle"] is None:
        note_error("AI model bundle unavailable - run backend/train.py")
    seed_signatures()
    ensure_state()
    asyncio.create_task(realtime_loop())


# ---------------------------------------------------------------------------
# historical failure signatures (for "similar to previous failure" evidence)
# ---------------------------------------------------------------------------
def seed_signatures() -> None:
    if db.list_signatures():
        return
    import pandas as pd

    from .ml import DATA_DIR

    path = os.path.join(DATA_DIR, "dataset", "train.csv")
    if not os.path.exists(path):
        return
    df = pd.read_csv(path)
    df = df[df["label"] == 1]
    bundle_stats = S["bundle"]["stats"] if S.get("bundle") else None
    if not bundle_stats:
        return
    for lo, hi, name in ((0.15, 0.40, "early hidden-leak signature"),
                         (0.40, 0.70, "developing leak signature"),
                         (0.70, 1.01, "advanced leak signature")):
        sel = df[(df["severity"] >= lo) & (df["severity"] < hi)]
        if not len(sel):
            continue
        vec = {}
        for z, g in sel.groupby("zone_id"):
            st = bundle_stats.get(z)
            if not st:
                continue
            s = sub_scores([{"pressure": r.pressure, "moisture": r.moisture, "vibration": r.vibration,
                             "temperature": r.temperature, "flow": r.flow} for r in g.head(200).itertuples()], st)
            for k, v in s.items():
                vec.setdefault(k, []).append(v)
        if not vec:
            continue
        mean_vec = {k: sum(v) / len(v) for k, v in vec.items()}
        db.add_signature(f"{name} (prototype simulation dataset)", "all", mean_vec)


# ---------------------------------------------------------------------------
# health / status payload
# ---------------------------------------------------------------------------
def system_health(force: bool = False) -> dict:
    now = time.time()
    if not force and S["health_cached"] and now - S["health_cached_at"] < 5:
        cached = dict(S["health_cached"])
        cached["last_tick_age_s"] = round(now - S["last_tick_wall"], 1) if S["last_tick_wall"] else None
        return cached
    try:
        h = db.health()
    except Exception as exc:
        h = {"ok": False, "engine": db.engine(), "error": str(exc)[:200]}
    database = "ok" if h.get("ok") else "unavailable"
    health = {
        "overall": "ok" if (database == "ok" and S["bundle"] is not None) else "degraded",
        "database": database,
        "database_engine": h.get("engine"),
        "database_target": h.get("target"),
        "database_fallback": h.get("fallback_reason"),
        "database_error": h.get("error"),
        "readings_24h": h.get("readings_24h"),
        "stored_rows": h.get("counts"),
        "ai_model": "loaded" if S["bundle"] is not None else "unavailable",
        "simulator": "running" if S["running"] else "idle",
        "realtime_clients": len(S["clients"]),
        "uptime_s": round(now - S["started_at"], 1),
        "last_tick_age_s": round(now - S["last_tick_wall"], 1) if S["last_tick_wall"] else None,
        "recent_errors": S["errors"][:3],
    }
    S["health_cached"] = health
    S["health_cached_at"] = now
    return dict(health)


def build_status() -> dict:
    now = time.time()
    zones = []
    last_reading_ts = 0.0
    for z in ZONES:
        cur = S["current"].get(z["id"], dict(ZONE_STATE_TEMPLATE))
        latest = db.latest_reading(z["id"]) or {}
        if latest.get("ts"):
            last_reading_ts = max(last_reading_ts, float(latest["ts"]))
        hist = list(S["risk_hist"][z["id"]])
        zones.append(
            {
                **z,
                "status": cur["band"],
                "risk_score": cur.get("risk_score", 0),
                "band": cur.get("band", "NORMAL"),
                "failure_probability": cur.get("failure_probability", 0),
                "confidence": cur.get("confidence", 0),
                "anomaly_detected": cur.get("anomaly_detected", False),
                "recommendation": cur.get("recommendation", {}),
                "trend": cur.get("trajectory", {}),
                "readings": {k: latest.get(k) for k in SENSORS},
                "recorded_at": latest.get("ts"),
                "source": latest.get("source"),
                "sub_scores": cur.get("sub_scores", {}),
                "components": cur.get("components", {}),
                "evidence": cur.get("evidence", {}),
                "risk_history": [round(h, 1) for h in hist],
                "transitions": S["transitions"].get(z["id"], []),
                "active_event_id": S["active_event"].get(z["id"]),
            }
        )
    bands = {"NORMAL": 0, "WATCH": 0, "WARNING": 0, "CRITICAL": 0}
    for z in zones:
        bands[z["status"]] = bands.get(z["status"], 0) + 1
    warnings = [z for z in zones if z["status"] in ("WATCH", "WARNING", "CRITICAL")]
    highest = max(zones, key=lambda z: z["risk_score"])
    anomalies = db.list_events(8)
    alerts = _active_alerts()
    inspections = [i for i in db.list_inspections(10) if i["status"] in ("RECOMMENDED", "OPEN", "IN_PROGRESS")]
    health = system_health()
    return {
        "server_time": now,
        "last_updated": now,
        "last_reading_ts": last_reading_ts or None,
        "version": VERSION,
        "simulation": {
            "running": S["running"],
            "tick": S["tick"],
            "mode": "time-compressed simulation (1 tick = 1 simulated minute, 1 s wall clock)",
            "leak_zones": [z for z, h in S["hub"].zones.items() if h.leak_active],
        },
        "kpi": {
            "total_zones": len(zones),
            "bands": bands,
            "active_early_warnings": len(warnings),
            "active_alerts": len(alerts),
            "acknowledged_alerts": len([a for a in alerts if a["status"] == "ACKNOWLEDGED"]),
            "highest_risk_zone": highest["id"],
            "highest_risk_location": f'{highest["name"]} — {highest["location"]}',
            "highest_risk_score": highest["risk_score"],
            "max_failure_probability": max(z["failure_probability"] for z in zones),
            "latest_anomalies": len(anomalies),
            "system_health": health["overall"],
        },
        "system_health": health,
        "database": {"engine": db.engine(), "ok": health["database"] == "ok"},
        "zones": zones,
        "alerts": alerts,
        "recent_anomalies": anomalies,
        "recent_events": db.list_system_events(25),
        "recommended_actions": inspections,
        "latest_signals": {z["id"]: z["readings"] for z in zones},
    }


def alert_context(a: dict) -> dict:
    """Evidence, recommendation and probability frozen at the moment the alert fired.

    Falls back to the anomaly record (and finally to the alert message) when the
    linked risk assessment has been pruned.
    """
    assessment = db.get_assessment(a["risk_assessment_id"]) if a.get("risk_assessment_id") else None
    anomaly = db.get_event(a["anomaly_id"]) if a.get("anomaly_id") else None
    ev = (assessment or {}).get("evidence") or (anomaly or {}).get("evidence") or {}
    signals = [s["label"] for s in ev.get("sensors", []) if s.get("sub_score", 0) >= 30]
    if not signals:
        # fall back to the evidence clause recorded in the alert message
        msg = a.get("message") or ""
        if "evidence:" in msg:
            tail = msg.split("evidence:", 1)[1].split("—")[0].strip()
            signals = [s.strip() for s in tail.split(",")
                       if s.strip() and s.strip() != "multi-signal deviation"]
    return {
        "evidence_signals": signals,
        "recommendation": (assessment or {}).get("recommendation")
                           or (anomaly or {}).get("recommendation") or {},
        "failure_probability": (assessment or {}).get("failure_probability"),
        "confidence": (assessment or {}).get("confidence"),
    }


def alert_evidence(a: dict) -> list[str]:
    """Signals that triggered this alert (frozen at alert time when possible)."""
    return alert_context(a)["evidence_signals"]


def _active_alerts() -> list[dict]:
    rows = db.list_alerts(10, active_only=True)
    out = []
    for a in rows:
        z = ZONE_META.get(a["zone_id"], {})
        ctx = alert_context(a)
        out.append({
            **a,
            **ctx,
            "zone_name": z.get("name", a["zone_id"]),
            "zone_asset": z.get("asset", ""),
            "zone_location": z.get("location", ""),
            "headline": f'{a["alert_type"]} EARLY WARNING',
        })
    out.sort(key=lambda a: (a["alert_type"] != "CRITICAL", -float(a.get("risk_score") or 0)))
    return out


# ---------------------------------------------------------------------------
# request models
# ---------------------------------------------------------------------------
def _norm_ts(value: float | None) -> float:
    if value is None:
        return time.time()
    ts = float(value)
    if ts > 1e12:          # milliseconds -> seconds
        ts /= 1000.0
    now = time.time()
    if ts > now + 600:
        raise ValueError("timestamp is more than 10 minutes in the future")
    if ts < now - 30 * 86400:
        raise ValueError("timestamp is older than the retention window (30 days)")
    if ts <= 0:
        raise ValueError("timestamp must be a positive epoch value")
    return ts


class SensorReadingIn(BaseModel):
    """POST /api/sensors/readings - one sensor sample (spec section 4)."""
    model_config = ConfigDict(populate_by_name=True)

    zone_id: str
    pressure: float = Field(ge=0.0, le=100.0, description="bar")
    moisture: float = Field(ge=0.0, le=100.0, description="%")
    vibration: float = Field(ge=0.0, le=100.0, description="mm/s")
    temperature: float = Field(ge=-50.0, le=150.0, description="degC")
    flow_rate: float = Field(alias="flow", ge=0.0, le=10000.0, description="L/min")
    timestamp: float | None = Field(default=None, alias="ts")
    source: str = "external-sensor"
    sim_tick: int | None = None

    @field_validator("zone_id")
    @classmethod
    def _zone_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("zone_id must not be empty")
        return v.strip()

    @field_validator("timestamp")
    @classmethod
    def _ts_ok(cls, v: float | None) -> float | None:
        return None if v is None else _norm_ts(v)

    def reading(self) -> dict:
        return {
            "zone_id": self.zone_id,
            "ts": _norm_ts(self.timestamp),
            "sim_tick": self.sim_tick,
            "pressure": self.pressure,
            "moisture": self.moisture,
            "vibration": self.vibration,
            "temperature": self.temperature,
            "flow": self.flow_rate,
            "leak_severity": 0.0,
            "source": self.source,
        }


class SimulateIn(BaseModel):
    action: str = Field(..., description="start|stop|introduce_failure|repair|reset|tick")
    zone_id: str | None = None
    magnitude: float = Field(default=1.0, ge=0.1, le=3.0)
    ticks: int = Field(default=1, ge=1, le=600)


class InjectAnomalyIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone_id: str
    mode: str = Field(default="hidden_leak", description="hidden_leak|escalate|normal")
    magnitude: float = Field(default=1.0, ge=0.1, le=3.0)

    @field_validator("mode")
    @classmethod
    def _mode_ok(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("hidden_leak", "escalate", "normal"):
            raise ValueError("mode must be one of: hidden_leak, escalate, normal")
        return v


class InspectionIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    event_id: int | None = None
    anomaly_id: int | None = None
    alert_id: int | None = None
    zone_id: str | None = None
    status: str = "IN_PROGRESS"
    notes: str | None = None
    assigned_to: str | None = None

    @field_validator("status")
    @classmethod
    def _status_ok(cls, v: str) -> str:
        allowed = ("RECOMMENDED", "OPEN", "IN_PROGRESS", "COMPLETED", "DISMISSED")
        if v not in allowed:
            raise ValueError(f"status must be one of {allowed}")
        return v


class VerificationIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    event_id: int | None = None
    anomaly_id: int | None = None
    zone_id: str | None = None
    warmup_ticks: int = Field(default=40, ge=1, le=600)


class AnalyzeSensor(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    pressure: float = Field(ge=0.0, le=100.0)
    moisture: float = Field(ge=0.0, le=100.0)
    vibration: float = Field(ge=0.0, le=100.0)
    temperature: float = Field(ge=-50.0, le=150.0)
    flow_rate: float = Field(alias="flow", ge=0.0, le=10000.0)
    timestamp: float | None = Field(default=None, alias="ts")

    @field_validator("timestamp")
    @classmethod
    def _ts_ok(cls, v: float | None) -> float | None:
        return None if v is None else _norm_ts(v)

    def as_reading(self) -> dict:
        return {
            "pressure": self.pressure,
            "moisture": self.moisture,
            "vibration": self.vibration,
            "temperature": self.temperature,
            "flow": self.flow_rate,
            "ts": _norm_ts(self.timestamp),
        }


class AnalyzeIn(BaseModel):
    """POST /api/ai/analyze - real analysis of the supplied readings."""
    model_config = ConfigDict(populate_by_name=True)

    zone_id: str | None = None
    readings: list[AnalyzeSensor] = Field(default_factory=list, max_length=500)
    pressure: float | None = Field(default=None, ge=0.0, le=100.0)
    moisture: float | None = Field(default=None, ge=0.0, le=100.0)
    vibration: float | None = Field(default=None, ge=0.0, le=100.0)
    temperature: float | None = Field(default=None, ge=-50.0, le=150.0)
    flow_rate: float | None = Field(default=None, alias="flow", ge=0.0, le=10000.0)
    timestamp: float | None = Field(default=None, alias="ts")

    @field_validator("zone_id")
    @classmethod
    def _zone_blank(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v

    @field_validator("timestamp")
    @classmethod
    def _ts_ok(cls, v: float | None) -> float | None:
        return None if v is None else _norm_ts(v)


# ---------------------------------------------------------------------------
# error handling (spec section 21)
# ---------------------------------------------------------------------------
@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", []) if x != "body")
        details.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    return JSONResponse(
        status_code=422,
        content={"error": "Invalid input", "message": "; ".join(details) or "validation failed",
                 "detail": json.loads(json.dumps(list(exc.errors()), default=str))},
    )


@app.exception_handler(HTTPException)
async def http_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, default=str)
    return JSONResponse(status_code=exc.status_code,
                        content={"error": detail or "request failed", "message": detail,
                                 "detail": exc.detail})


@app.exception_handler(Exception)
async def generic_handler(request: Request, exc: Exception) -> JSONResponse:
    text = " ".join(str(exc).split())[:300] or exc.__class__.__name__
    lowered = text.lower()
    if any(k in lowered for k in ("database", "connection", "psycopg", "sqlite", "operationalerror")):
        note_error(f"database error: {text}")
        return JSONResponse(status_code=503, content={
            "error": "Database unavailable",
            "message": "Database unavailable — sensor data cannot be stored right now. "
                       "The dashboard keeps running on the last known state.",
            "detail": text,
        })
    note_error(f"internal error: {text}")
    return JSONResponse(status_code=500, content={
        "error": "Internal error",
        "message": f"Request failed: {text}. Check the backend log for the full trace.",
        "detail": text,
    })


# ---------------------------------------------------------------------------
# legacy endpoints (kept - existing UI/scripts depend on them)
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> dict:
    return {"ok": True, "models_loaded": S["bundle"] is not None, "running": S["running"],
            "engine": db.engine(), "version": VERSION}


@app.post("/sensor-data")
def sensor_data(payload: SensorReadingIn | list[SensorReadingIn]) -> dict:
    """Ingest readings from real sensors (ESP32 etc.) - same pipeline as the simulator."""
    items = payload if isinstance(payload, list) else [payload]
    if len(items) > 1000:
        raise HTTPException(413, "batch too large (max 1000 readings per request)")
    out = []
    for it in items:
        if it.zone_id not in ZONE_META:
            raise HTTPException(422, f"unknown zone_id '{it.zone_id}' - expected one of "
                                     f"{', '.join(ZONE_META)}")
        reading = it.reading()
        db.insert_reading(reading)
        res = process_zone(it.zone_id, reading, source=it.source)
        out.append(res if res else {"zone_id": it.zone_id, "status": "buffering", "needed": WINDOW})
    request_status()
    return {"accepted": len(items), "stored": len(items), "results": out, "server_time": time.time()}


@app.post("/simulate")
async def simulate(payload: SimulateIn) -> dict:
    action = payload.action
    if action == "start":
        do_start()
    elif action == "stop":
        do_stop()
    elif action == "introduce_failure":
        if not payload.zone_id:
            raise HTTPException(400, "zone_id required")
        do_inject(payload.zone_id, "hidden_leak", payload.magnitude)
    elif action == "repair":
        if not payload.zone_id:
            raise HTTPException(400, "zone_id required")
        do_repair(payload.zone_id)
    elif action == "reset":
        reset_state()
    elif action == "tick":
        run_ticks(max(1, payload.ticks))
        request_status()
    else:
        raise HTTPException(400, f"unknown action {action}")
    await send_status()
    return {"ok": True, "state": build_status()["simulation"]}


@app.get("/current-status")
def current_status() -> dict:
    return build_status()


@app.get("/infrastructure-zones")
def infrastructure_zones() -> dict:
    out = []
    for z in ZONES:
        cur = S["current"].get(z["id"], dict(ZONE_STATE_TEMPLATE))
        latest = db.recent_readings(z["id"], 1)
        preds = db.recent_predictions(z["id"], 60)
        out.append(
            {
                **z,
                "status": cur.get("band", "NORMAL"),
                "risk_score": cur.get("risk_score", 0),
                "failure_probability": cur.get("failure_probability", 0),
                "confidence": cur.get("confidence", 0),
                "anomaly_detected": cur.get("anomaly_detected", False),
                "readings": latest[-1] if latest else {},
                "recommendation": cur.get("recommendation", {}),
                "evidence": cur.get("evidence", {}),
                "trajectory": cur.get("trajectory", {}),
                "risk_series": [{"ts": p["ts"], "risk": p["risk_score"], "band": p["band"]} for p in preds],
                "transitions": S["transitions"].get(z["id"], []),
                "active_event": db.get_open_event(z["id"]),
                "event_history": [e for e in db.list_events(30) if e["zone_id"] == z["id"]],
            }
        )
    return {"zones": out}


@app.get("/risk-score")
def risk_score(zone_id: str | None = None) -> dict:
    zones = [zone_id] if zone_id else [z["id"] for z in ZONES]
    out = {}
    for zid in zones:
        cur = S["current"].get(zid, dict(ZONE_STATE_TEMPLATE))
        out[zid] = {
            "risk_score": cur.get("risk_score", 0),
            "band": cur.get("band", "NORMAL"),
            "components": cur.get("components", {}),
            "sub_scores": cur.get("sub_scores", {}),
            "failure_probability": cur.get("failure_probability", 0),
            "history": [round(h, 1) for h in S["risk_hist"].get(zid, [])],
        }
    return {"scores": out, "weights": RISK_WEIGHTS, "bands": [list(b) for b in BANDS]}


@app.get("/anomalies")
def anomalies(limit: int = 20) -> dict:
    events = db.list_events(limit)
    return {"count": len(events), "anomalies": events}


@app.get("/prediction")
def prediction(zone_id: str | None = None) -> dict:
    zid = zone_id or ZONES[0]["id"]
    cur = S["current"].get(zid, dict(ZONE_STATE_TEMPLATE))
    hist = list(S["risk_hist"][zid])
    transitions = S["transitions"].get(zid, [])
    timeline = []
    now = time.time()
    for tr in transitions[::-1][:6]:
        timeline.append(
            {
                "label": f"T-{_fmt_delta(now - tr['ts'])}",
                "band": tr["band"],
                "risk": tr["risk"],
                "ts": tr["ts"],
            }
        )
    timeline.append({"label": "NOW", "band": cur.get("band", "NORMAL"), "risk": cur.get("risk_score", 0), "ts": now})
    return {
        "zone_id": zid,
        "trajectory": cur.get("trajectory", {}),
        "risk_history": [round(h, 1) for h in hist],
        "timeline": timeline[::-1],
        "note": "Timeline entries are observed state transitions, not forecasted failure times.",
    }


@app.post("/inspection")
def inspection(payload: InspectionIn) -> dict:
    return run_inspection(payload)


@app.post("/verification")
async def verification(payload: VerificationIn) -> dict:
    return await run_verification(payload)


@app.get("/readings")
def readings(zone_id: str | None = None, limit: int = 200) -> dict:
    return {"readings": db.recent_readings(zone_id, limit)}


@app.get("/metrics")
def metrics() -> dict:
    if not os.path.exists(METRICS_PATH):
        raise HTTPException(404, "model not trained yet")
    with open(METRICS_PATH) as f:
        return json.load(f)


@app.get("/experiments")
def experiments() -> dict:
    if not os.path.exists(EXPERIMENTS_PATH):
        return {"available": False, "note": "Run: python run_experiments.py"}
    with open(EXPERIMENTS_PATH) as f:
        return json.load(f)


@app.get("/inspections")
def inspections() -> dict:
    return {"inspections": db.list_inspections(30)}


@app.get("/verifications")
def verifications() -> dict:
    return {"verifications": db.list_verifications(30)}


# ---------------------------------------------------------------------------
# shared workflow helpers (legacy routes + spec routes)
# ---------------------------------------------------------------------------
def run_inspection(payload: InspectionIn) -> dict:
    eid = payload.event_id if payload.event_id is not None else payload.anomaly_id
    zone_id = payload.zone_id
    alert_id = payload.alert_id
    if eid is None and zone_id is None and alert_id is None:
        raise HTTPException(422, "event_id (anomaly_id) or zone_id is required")
    if alert_id is not None:
        alert = db.get_alert(alert_id)
        if not alert:
            raise HTTPException(404, "alert not found")
        zone_id = alert["zone_id"]
        eid = eid if eid is not None else alert.get("anomaly_id")
    if eid is None and zone_id:
        ev = db.get_open_event(zone_id)
        eid = ev["id"] if ev else None
    if eid is not None:
        ev = db.get_event(eid)
        if not ev:
            raise HTTPException(404, "anomaly/event not found")
        zone_id = ev["zone_id"]
        existing = db.get_inspection_for_anomaly(eid)
        if existing:
            iid = existing["id"]
            db.update_inspection(iid, payload.status, payload.notes)
        else:
            iid = db.create_inspection(eid, zone_id, payload.status, payload.notes or "",
                                       alert_id=alert_id, assigned_to=payload.assigned_to)
    else:
        if not zone_id:
            raise HTTPException(422, "zone_id required when there is no open anomaly")
        iid = db.create_inspection(None, zone_id, payload.status, payload.notes or "",
                                   alert_id=alert_id, assigned_to=payload.assigned_to)

    event_label = {"IN_PROGRESS": "INSPECTION_STARTED", "COMPLETED": "INSPECTION_COMPLETED",
                   "DISMISSED": "INSPECTION_DISMISSED"}.get(payload.status, "INSPECTION_UPDATED")
    db.log_system_event(event_label, zone_id, {"inspection_id": iid, "event_id": eid,
                                               "status": payload.status,
                                               "notes": payload.notes})
    if payload.status == "COMPLETED":
        alert = db.get_open_alert(zone_id) if zone_id else None
        if alert:
            db.update_alert(alert["id"], status="RESOLVED")
            db.log_system_event("ALERT_RESOLVED", zone_id, {"alert_id": alert["id"],
                                                            "reason": "inspection completed"})
    request_status()
    emit({"type": "inspection", "inspection_id": iid, "status": payload.status, "zone_id": zone_id})
    return {"ok": True, "inspection_id": iid, "event_id": eid, "zone_id": zone_id,
            "status": payload.status}


async def run_verification(payload: VerificationIn) -> dict:
    """Closed loop: compare risk BEFORE the repair with risk AFTER new readings arrive."""
    anomaly_id = payload.event_id if payload.event_id is not None else payload.anomaly_id
    ev = db.get_event(anomaly_id) if anomaly_id else None
    if not ev and payload.zone_id:
        ev = db.get_open_event(payload.zone_id) or db.get_latest_event(payload.zone_id)
    if not ev:
        raise HTTPException(404, "no event to verify")
    zone_id = ev["zone_id"]
    before = {"risk_score": ev["peak_risk"], "band": ev["band"]}

    if S["hub"].zones[zone_id].leak_active:
        raise HTTPException(400, "Zone still has an active leak — repair it (remove the failure) "
                                 "before running verification.")

    # collect a fresh post-repair window through the real pipeline
    run_ticks(max(1, payload.warmup_ticks))
    request_status()

    cur = S["current"].get(zone_id, dict(ZONE_STATE_TEMPLATE))
    after = {"risk_score": cur.get("risk_score", 0), "band": cur.get("band", "NORMAL")}
    ok = after["risk_score"] <= 30 and after["risk_score"] < before["risk_score"]
    result = "RESOLUTION VERIFIED" if ok else "STILL ELEVATED"

    inspection = db.get_inspection_for_anomaly(ev["id"])
    details = {
        "before": {**before, "failure_probability": round(ev.get("current_risk") or 0, 1)},
        "after": {**after, "failure_probability": cur.get("failure_probability", 0)},
        "readings_before_signature": ev.get("evidence", {}).get("sensors", [])[:5],
        "readings_after_sub_scores": cur.get("sub_scores", {}),
        "ticks_after_repair": payload.warmup_ticks,
        "risk_reduction": round(float(before["risk_score"]) - float(after["risk_score"]), 1),
    }
    vid = db.insert_verification(ev["id"], zone_id, before, after, result, details,
                                 inspection_id=inspection["id"] if inspection else None)
    db.log_system_event("VERIFICATION_COMPLETED", zone_id,
                        {"verification_id": vid, "event_id": ev["id"], "result": result,
                         "before_risk": before["risk_score"], "after_risk": after["risk_score"],
                         "risk_reduction": details["risk_reduction"]})
    if ok:
        db.close_event(ev["id"], status="VERIFIED")
        S["active_event"][zone_id] = None
        alert = db.get_open_alert(zone_id)
        if alert:
            db.update_alert(alert["id"], status="RESOLVED")
        if cur.get("sub_scores"):
            db.add_signature(f"verified resolution of event #{ev['id']}", zone_id, cur["sub_scores"])
        if inspection:
            db.update_inspection(inspection["id"], "COMPLETED", "Repair verified by SENSE-X")
        db.log_system_event("ANOMALY_RESOLVED", zone_id,
                            {"event_id": ev["id"], "reason": "verified"})
    request_status()
    emit({"type": "verification", "verification_id": vid, "zone_id": zone_id, "result": result})
    await send_status()
    return {
        "ok": True,
        "verification_id": vid,
        "event_id": ev["id"],
        "zone_id": zone_id,
        "before": before,
        "after": after,
        "result": result,
        "risk_reduction": details["risk_reduction"],
        "details": details,
    }


# ---------------------------------------------------------------------------
# simulation control helpers
# ---------------------------------------------------------------------------
def do_start() -> dict:
    S["running"] = True
    db.log_system_event("SIMULATION_STARTED", None, {"tick": S["tick"]})
    request_status()
    return build_status()["simulation"]


def do_stop() -> dict:
    S["running"] = False
    db.log_system_event("SIMULATION_STOPPED", None, {"tick": S["tick"]})
    request_status()
    return build_status()["simulation"]


def do_repair(zone_id: str) -> dict:
    if zone_id not in ZONE_META:
        raise HTTPException(422, f"unknown zone_id '{zone_id}'")
    if not S["hub"].repair(zone_id):
        raise HTTPException(422, f"unknown zone_id '{zone_id}'")
    S["hub"].zones[zone_id].ramp_ticks = LEAK_RAMP_TICKS
    db.log_system_event("REPAIR_STARTED", zone_id, {"tick": S["tick"]})
    request_status()
    return build_status()["simulation"]


def do_inject(zone_id: str, mode: str, magnitude: float = 1.0) -> dict:
    if zone_id not in ZONE_META:
        raise HTTPException(422, f"unknown zone_id '{zone_id}' - expected one of {', '.join(ZONE_META)}")
    sim = S["hub"].zones[zone_id]
    started = False
    if mode == "normal":
        S["hub"].repair(zone_id)
        sim.ramp_ticks = LEAK_RAMP_TICKS
        db.log_system_event("ZONE_RETURNED_TO_NORMAL", zone_id, {"tick": S["tick"]})
    elif mode == "escalate":
        sim.ramp_ticks = max(5, LEAK_RAMP_TICKS // 4)     # 4x faster severity ramp
        S["hub"].introduce_leak(zone_id, max(magnitude, 1.2))
        if not S["running"]:
            do_start()
            started = True
        db.log_system_event("ANOMALY_ESCALATED", zone_id,
                            {"magnitude": max(magnitude, 1.2), "ramp_ticks": sim.ramp_ticks})
    else:  # hidden_leak
        S["hub"].introduce_leak(zone_id, magnitude)
        if not S["running"]:
            do_start()
            started = True
        db.log_system_event("ANOMALY_INJECTED", zone_id,
                            {"mode": mode, "magnitude": magnitude, "visible_damage": False})
    if not S["running"]:
        run_ticks(1)
    request_status()
    return {"simulation": build_status()["simulation"], "simulation_started": started,
            "zone_id": zone_id, "mode": mode}


# ---------------------------------------------------------------------------
# spec API (section 4-5): sensors / simulation / AI
# ---------------------------------------------------------------------------
@app.post("/api/sensors/readings")
def api_post_readings(payload: SensorReadingIn | list[SensorReadingIn], request: Request) -> dict:
    """Validate + store sensor readings, then run them through the AI pipeline."""
    items = payload if isinstance(payload, list) else [payload]
    if not items:
        raise HTTPException(422, "no readings supplied")
    if len(items) > 1000:
        raise HTTPException(413, "batch too large (max 1000 readings per request)")
    client = request.client.host if request.client else "unknown"
    if not _rate_ok(f"ingest:{client}", 600):
        raise HTTPException(429, "too many readings — slow down the sensor stream")

    out = []
    for it in items:
        if it.zone_id not in ZONE_META:
            raise HTTPException(422, f"unknown zone_id '{it.zone_id}' - expected one of "
                                     f"{', '.join(ZONE_META)}")
        reading = it.reading()
        db.insert_reading(reading)
        res = process_zone(it.zone_id, reading, source=it.source)
        out.append({
            "zone_id": it.zone_id,
            "recorded_at": reading["ts"],
            "status": "scored" if res else "buffering",
            "needed": None if res else WINDOW,
            "risk_score": res["risk_score"] if res else None,
            "risk_level": res["band"] if res else None,
            "anomaly_detected": res["anomaly_detected"] if res else None,
        })
    request_status()
    return {"accepted": len(items), "stored": len(items), "results": out,
            "server_time": time.time(), "engine": db.engine()}


@app.get("/api/sensors/latest/{zone_id}")
def api_latest(zone_id: str = Path(...)) -> dict:
    if zone_id not in ZONE_META:
        raise HTTPException(422, f"unknown zone_id '{zone_id}' - expected one of {', '.join(ZONE_META)}")
    reading = db.latest_reading(zone_id)
    cur = S["current"].get(zone_id, dict(ZONE_STATE_TEMPLATE))
    return {
        "zone_id": zone_id,
        "zone": ZONE_META[zone_id],
        "reading": reading,
        "risk": {
            "risk_score": cur.get("risk_score", 0),
            "risk_level": cur.get("band", "NORMAL"),
            "failure_probability": cur.get("failure_probability", 0),
            "confidence": cur.get("confidence", 0),
            "anomaly_detected": cur.get("anomaly_detected", False),
            "window_ready": len(S["windows"][zone_id]) >= WINDOW,
        },
        "server_time": time.time(),
    }


@app.get("/api/sensors/history/{zone_id}")
def api_history(
    zone_id: str = Path(...),
    time_range: str = Query(DEFAULT_RANGE, alias="range",
                            description="5m | 1h | 24h | 7d"),
    max_points: int = Query(MAX_POINTS_PER_RANGE, ge=20, le=2000),
    since: float | None = Query(None),
    until: float | None = Query(None),
    aggregate: bool | None = Query(None),
) -> dict:
    """Time-range history, aggregated server-side for long ranges (spec section 24)."""
    if zone_id not in ZONE_META:
        raise HTTPException(422, f"unknown zone_id '{zone_id}' - expected one of {', '.join(ZONE_META)}")
    key = (time_range or "").strip().lower()
    if key not in HISTORY_RANGES:
        raise HTTPException(422, f"invalid range '{time_range}' - use one of {', '.join(HISTORY_RANGES)}")
    end = float(until) if until else time.time()
    start = float(since) if since else end - HISTORY_RANGES[key]
    if start >= end:
        raise HTTPException(422, "'since' must be older than 'until'")
    data = db.readings_range(zone_id, start, end, max_points=max_points,
                             force_aggregate=bool(aggregate) or None)
    data["range"] = key
    data["range_seconds"] = HISTORY_RANGES[key]
    data["server_time"] = time.time()
    return data


@app.post("/api/simulation/start")
def api_simulation_start(request: Request) -> dict:
    state = do_start()
    return {"ok": True, "simulation": state, "server_time": time.time()}


@app.post("/api/simulation/stop")
def api_simulation_stop() -> dict:
    state = do_stop()
    return {"ok": True, "simulation": state, "server_time": time.time()}


@app.post("/api/simulation/inject-anomaly")
def api_inject_anomaly(payload: InjectAnomalyIn) -> dict:
    result = do_inject(payload.zone_id, payload.mode, payload.magnitude)
    return {"ok": True, **result, "server_time": time.time()}


@app.post("/api/simulation/repair")
def api_simulation_repair(payload: InjectAnomalyIn) -> dict:
    """Repair = return the zone to normal operation (same pipeline as mode=normal)."""
    result = do_inject(payload.zone_id, "normal", payload.magnitude)
    return {"ok": True, **result, "server_time": time.time()}


@app.post("/api/simulation/reset")
def api_simulation_reset() -> dict:
    reset_state()
    return {"ok": True, "simulation": build_status()["simulation"], "server_time": time.time()}


@app.post("/api/ai/analyze")
async def api_ai_analyze(payload: AnalyzeIn, request: Request) -> dict:
    """Real AI analysis of the supplied sensor readings (no static values)."""
    client = request.client.host if request.client else "unknown"
    if not _rate_ok(f"ai:{client}", AI_RATE_LIMIT):
        raise HTTPException(429, f"rate limit exceeded — {AI_RATE_LIMIT} analyses per minute")

    if not payload.readings and payload.pressure is None:
        raise HTTPException(422, "provide 'readings' (a window) or a single reading "
                                 "(pressure, moisture, vibration, temperature, flow_rate)")
    if not payload.readings and payload.zone_id not in ZONE_META:
        raise HTTPException(422, "zone_id is required when no readings array is supplied")

    if payload.readings:
        supplied = [r.as_reading() for r in payload.readings]
    else:
        supplied = [{
            "pressure": payload.pressure, "moisture": payload.moisture,
            "vibration": payload.vibration, "temperature": payload.temperature,
            "flow": payload.flow_rate, "ts": _norm_ts(payload.timestamp),
        }]

    zone_id = payload.zone_id or "zone-b"
    if zone_id not in ZONE_META:
        raise HTTPException(422, f"unknown zone_id '{zone_id}'")

    # build the model window: supplied readings, backfilled with the live buffer
    live = list(S["windows"].get(zone_id, []))
    window = (live + supplied)[-WINDOW:]
    padded = False
    while len(window) < WINDOW:
        window.insert(0, window[0])
        padded = True
    if S["bundle"] is None:
        raise HTTPException(503, "AI model not loaded — sensor data is stored, analysis is temporarily "
                                 "unavailable. Train the model with: python backend/train.py")
    try:
        res = await asyncio.wait_for(
            run_in_threadpool(lambda: score_window(
                S["bundle"], window, zone_id,
                history=list(S["composite_hist"][zone_id]),
                signatures=db.list_signatures(),
                zone_meta=ZONE_META[zone_id],
            )),
            timeout=AI_ANALYSIS_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        raise HTTPException(504, f"AI analysis timed out after {AI_ANALYSIS_TIMEOUT_S}s — "
                                 "the readings were not modified.")
    except Exception as exc:
        note_error(f"ai analyze failed: {exc}")
        raise HTTPException(502, f"AI analysis temporarily unavailable ({' '.join(str(exc).split())[:160]}) "
                                 "— sensor data has been safely stored.")

    hot = [s for s in res["evidence"]["sensors"] if s["sub_score"] >= 30]
    return {
        # spec fields
        "anomalyDetected": bool(res["anomaly_detected"]),
        "anomalyType": res["recommendation"]["detected"] if res["anomaly_detected"] else "none",
        "confidence": res["confidence"],
        "riskScore": res["risk_score"],
        "failureProbability": res["failure_probability"],
        "riskLevel": res["band"],
        "evidence": res["evidence"],
        "recommendation": res["recommendation"],
        # supporting detail
        "zone_id": zone_id,
        "riskComponents": res["components"],
        "subScores": res["sub_scores"],
        "isolationScore": res.get("isolation_score"),
        "signals_flagged": [s["label"] for s in hot],
        "windowSamples": len(supplied),
        "windowPadded": padded,
        "weights": RISK_WEIGHTS,
        "bands": [list(b) for b in BANDS],
        "analyzedAt": time.time(),
        "model": "IsolationForest (healthy-only) + calibrated RandomForest + multi-signal risk engine",
    }


# ---------------------------------------------------------------------------
# alerts / audit / inspection API (section 7, 25, 26, 27)
# ---------------------------------------------------------------------------
@app.get("/api/alerts")
def api_alerts(limit: int = Query(50, ge=1, le=200),
               status: str | None = Query(None),
               active: bool = Query(False)) -> dict:
    rows = db.list_alerts(limit, status=status, active_only=active)
    out = []
    for a in rows:
        z = ZONE_META.get(a["zone_id"], {})
        out.append({**a, **alert_context(a),
                    "zone_name": z.get("name", a["zone_id"]),
                    "zone_asset": z.get("asset", ""),
                    "headline": f'{a["alert_type"]} EARLY WARNING'})
    return {"count": len(out), "alerts": out, "server_time": time.time()}


@app.post("/api/alerts/{alert_id}/acknowledge")
def api_acknowledge_alert(alert_id: int = Path(...)) -> dict:
    alert = db.get_alert(alert_id)
    if not alert:
        raise HTTPException(404, "alert not found")
    if alert["status"] == "RESOLVED":
        raise HTTPException(409, "alert already resolved — nothing to acknowledge")
    if alert["status"] != "ACKNOWLEDGED":
        db.update_alert(alert_id, status="ACKNOWLEDGED")
        db.log_system_event("ALERT_ACKNOWLEDGED", alert["zone_id"],
                            {"alert_id": alert_id, "alert_type": alert["alert_type"],
                             "acknowledged_by": "operator"})
        emit({"type": "alert", "action": "acknowledged", "alert": db.get_alert(alert_id)})
        request_status()
    return {"ok": True, "alert": db.get_alert(alert_id)}


@app.get("/api/events")
def api_events(limit: int = Query(40, ge=1, le=200),
               event_type: str | None = Query(None),
               zone_id: str | None = Query(None)) -> dict:
    """Audit / event log (spec section 25)."""
    rows = db.list_system_events(limit, event_type=event_type)
    if zone_id:
        rows = [r for r in rows if r.get("zone_id") == zone_id]
    rows.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
    return {"count": len(rows), "events": rows, "server_time": time.time()}


@app.post("/api/inspections")
def api_create_inspection(payload: InspectionIn) -> dict:
    return run_inspection(payload)


@app.get("/api/inspections")
def api_list_inspections(limit: int = Query(30, ge=1, le=200)) -> dict:
    return {"count": 0, "inspections": db.list_inspections(limit)}


@app.post("/api/verification")
async def api_verification(payload: VerificationIn) -> dict:
    return await run_verification(payload)


@app.get("/api/verification")
def api_list_verification(limit: int = Query(30, ge=1, le=200)) -> dict:
    rows = db.list_verifications(limit)
    return {"count": len(rows), "verification_results": rows, "verifications": rows,
            "server_time": time.time()}


# ---------------------------------------------------------------------------
# dashboard / health (section 8, 17)
# ---------------------------------------------------------------------------
@app.get("/api/status")
def api_status() -> dict:
    return build_status()


@app.get("/api/health")
def api_health() -> dict:
    health = system_health(force=True)
    return {
        "ok": health["overall"] == "ok",
        "service": "sense-x",
        "version": VERSION,
        "database": {
            "ok": health["database"] == "ok",
            "engine": health["database_engine"],
            "target": health["database_target"],
            "fallback_reason": health.get("database_fallback"),
            "error": health.get("database_error"),
        },
        "ai": {"loaded": health["ai_model"] == "loaded",
               "metrics_available": os.path.exists(METRICS_PATH)},
        "realtime": {"clients": health["realtime_clients"], "connected": health["realtime_clients"] > 0,
                     "seq": S["seq"]},
        "simulation": {"running": S["running"], "tick": S["tick"]},
        "uptime_s": health["uptime_s"],
        "environment": {k: bool(os.environ.get(k)) for k in (
            "DATABASE_URL", "NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_ANON_KEY",
            "SUPABASE_SERVICE_ROLE_KEY", "AI_API_KEY")},
        "recent_errors": health.get("recent_errors", []),
        "server_time": time.time(),
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _rate_ok(key: str, limit: int, window: float = 60.0) -> bool:
    now = time.time()
    hits = _ai_hits[key]
    while hits and now - hits[0] > window:
        hits.popleft()
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


def _fmt_delta(seconds: float) -> str:
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------------------
# websocket (spec section 3): typed realtime events + heartbeat + resync
# ---------------------------------------------------------------------------
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    S["clients"].append(ws)
    S["last_heartbeat"] = time.time()
    try:
        await ws.send_text(json.dumps(
            {"type": "hello", "seq": S["seq"], "server_time": time.time(), "status": build_status()},
            default=str))
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "sync":
                await send_status(ws)
            elif msg.get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong", "server_time": time.time()}))
    except WebSocketDisconnect:
        pass
    finally:
        if ws in S["clients"]:
            S["clients"].remove(ws)


# serve the built frontend from the API process (single-port demo mode)
_DIST = os.path.join(ROOT, "frontend", "dist")
if os.path.isdir(_DIST):
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str) -> FileResponse:
        """Serve the SPA shell for client-side routes.

        Makes deep links (e.g. /zones/zone-b) survive a reload instead of 404,
        while unknown API paths still get a JSON 404.
        """
        if full_path.startswith(("api/", "docs", "redoc", "openapi.json")):
            raise HTTPException(404, f"unknown endpoint /{full_path}")
        if full_path:
            candidate = os.path.join(_DIST, *full_path.split("/"))
            if os.path.isfile(candidate) and os.path.commonpath([_DIST, candidate]) == _DIST:
                return FileResponse(candidate)
        return FileResponse(os.path.join(_DIST, "index.html"))

    app.mount("/", StaticFiles(directory=_DIST, html=True), name="frontend")
