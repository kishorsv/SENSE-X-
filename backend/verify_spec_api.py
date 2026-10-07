"""Verify the spec API surface end-to-end against a running backend.

    python verify_spec_api.py [http://127.0.0.1:8000]

Covers: input validation, storage, AI analysis (data-dependent output),
realtime events, alert thresholds (61 / 81), acknowledgement, inspection
workflow and before/after verification - the exact pipeline the dashboard
drives.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import urllib.error
import urllib.request as u

B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILED: list[str] = []
PASSED = 0


def call(path, payload=None, method=None, timeout=60):
    data = None if payload is None else json.dumps(payload).encode()
    req = u.Request(B + path, data=data, method=method or ("POST" if payload is not None else "GET"))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with u.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"raw": body}
    except Exception as e:
        return 0, {"error": str(e)}


def check(name: str, cond: bool, detail=""):
    global PASSED
    if cond:
        PASSED += 1
        print(f"  PASS  {name}" + (f"  [{detail}]" if detail else ""))
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  [{detail}]")


def wait_for(pred, seconds, label):
    t0 = time.time()
    while time.time() - t0 < seconds:
        _, body = call("/api/status")
        if pred(body):
            return body, time.time() - t0
        time.sleep(2)
    raise SystemExit(f"TIMEOUT waiting for {label}")


async def ws_test():
    try:
        import websockets
    except ImportError:
        print("  SKIP  websocket test (websockets package missing)")
        return
    types = set()
    try:
        async with websockets.connect(B.replace("http", "ws") + "/ws", open_timeout=10) as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            types.add(hello.get("type"))
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
                except asyncio.TimeoutError:
                    break
                if msg.get("type") == "events":
                    for ev in msg.get("events", []):
                        types.add(ev.get("type"))
                else:
                    types.add(msg.get("type"))
                if {"reading", "status"} <= types:
                    break
    except Exception as exc:
        check("websocket realtime stream", False, str(exc))
        return
    check("websocket realtime stream", {"hello", "status"} <= types,
          f"message types seen: {sorted(t for t in types if t)}")


def main():
    print(f"== SENSE-X spec API verification against {B} ==")

    # --- health / environment ------------------------------------------------
    st, h = call("/api/health")
    check("GET /api/health", st == 200 and h.get("ok") is not None, f"status={st}")
    check("database engine reported", h.get("database", {}).get("engine") in ("sqlite", "postgresql"),
          str(h.get("database", {}).get("engine")))
    env = h.get("environment", {})
    check("secrets reported as flags only (never values)",
          bool(env) and all(isinstance(v, bool) for v in env.values()),
          json.dumps(env))

    # --- input validation (spec section 4) -----------------------------------
    good = {"zone_id": "zone-a", "pressure": 3.5, "moisture": 18.0, "vibration": 0.3,
            "temperature": 22.0, "flow_rate": 12.0, "timestamp": time.time()}
    cases = {
        "unknown zone rejected": {**good, "zone_id": "zone-z"},
        "non-numeric pressure rejected": {**good, "pressure": "abc"},
        "out-of-range moisture rejected": {**good, "moisture": 500},
        "missing flow_rate rejected": {k: v for k, v in good.items() if k != "flow_rate"},
        "future timestamp rejected": {**good, "timestamp": time.time() + 90000},
        "missing zone_id rejected": {k: v for k, v in good.items() if k != "zone_id"},
    }
    for name, body in cases.items():
        st, resp = call("/api/sensors/readings", body)
        check(name, st == 422, f"status={st} message={resp.get('message', '')[:90]}")

    st, resp = call("/api/sensors/readings", [good])
    check("valid reading stored", st == 200 and resp.get("stored") == 1, str(resp)[:140])

    st, resp = call("/api/sensors/latest/zone-a")
    check("GET /api/sensors/latest/:zoneId", st == 200 and resp.get("reading") is not None
          and "risk" in resp, f"recorded_at={resp.get('reading', {}).get('ts')}")

    for rng in ("5m", "1h", "24h", "7d"):
        st, resp = call(f"/api/sensors/history/zone-a?range={rng}")
        check(f"GET /api/sensors/history range={rng}",
              st == 200 and "readings" in resp and resp.get("count") is not None,
              f"count={resp.get('count')} aggregated={resp.get('aggregated')}")
    st, resp = call("/api/sensors/history/zone-a?range=99x")
    check("invalid range rejected", st == 422, f"status={st}")

    # --- AI analysis is data dependent (spec section 5) ----------------------
    healthy = {"zone_id": "zone-b", "readings": [
        {"pressure": 3.46, "moisture": 18.4, "vibration": 0.34, "temperature": 22.9, "flow": 11.6}
        for _ in range(15)]}
    leaking = {"zone_id": "zone-b", "readings": [
        {"pressure": 3.10, "moisture": 38.0, "vibration": 0.62, "temperature": 21.2, "flow": 14.6}
        for _ in range(15)]}
    st, a1 = call("/api/ai/analyze", healthy, timeout=30)
    st2, a2 = call("/api/ai/analyze", leaking, timeout=30)
    check("POST /api/ai/analyze healthy window", st == 200 and "riskScore" in a1, str(a1)[:140])
    check("POST /api/ai/analyze leak window", st2 == 200 and "riskScore" in a2, str(a2)[:140])
    required = ["anomalyDetected", "anomalyType", "confidence", "riskScore", "failureProbability",
                "riskLevel", "evidence", "recommendation"]
    if st == 200 and st2 == 200:
        check("AI response has every spec field", all(k in a1 for k in required),
              str([k for k in required if k not in a1]))
        check("AI output depends on input data",
              a2["riskScore"] > a1["riskScore"] + 20,
              f"healthy={a1['riskScore']} leak={a2['riskScore']}")
        check("AI risk bands map to spec thresholds",
              a1["riskLevel"] == "NORMAL" and a2["riskLevel"] in ("WARNING", "CRITICAL"),
              f"{a1['riskLevel']} / {a2['riskLevel']}")
        check("AI evidence is non-empty", bool(a2.get("evidence", {}).get("sensors")),
              f"signals={a2.get('signals_flagged')}")
    st, resp = call("/api/ai/analyze", {"zone_id": "zone-b"})
    check("AI analyze rejects empty input", st == 422, f"status={st}")
    st, resp = call("/api/ai/analyze", {"pressure": 1.0})
    check("AI analyze rejects missing zone", st == 422, f"status={st}")

    # --- realtime + escalation to CRITICAL -----------------------------------
    call("/api/simulation/reset", {})
    call("/api/simulation/start", {})
    status, dt = wait_for(lambda s: len(s.get("recent_events", [])) >= 0 and
                          s["simulation"]["tick"] >= 20, 60, "warm-up window")
    zone = next(z for z in status["zones"] if z["id"] == "zone-a")
    check("simulation produces stored readings", status.get("last_reading_ts") is not None,
          f"last_reading_ts={status.get('last_reading_ts')}")
    check("warm-up stays NORMAL", zone["band"] == "NORMAL" and zone["risk_score"] <= 30,
          f"risk={zone['risk_score']} band={zone['band']}")

    st, resp = call("/api/simulation/inject-anomaly",
                    {"zone_id": "zone-a", "mode": "escalate", "magnitude": 1.4})
    check("POST /api/simulation/inject-anomaly", st == 200 and resp.get("ok") is True, str(resp)[:140])
    st, resp = call("/api/simulation/inject-anomaly", {"zone_id": "zone-a", "mode": "nope"})
    check("inject-anomaly rejects unknown mode", st == 422, f"status={st}")
    st, resp = call("/api/simulation/inject-anomaly", {"zone_id": "zone-z"})
    check("inject-anomaly rejects unknown zone", st == 422, f"status={st}")

    status, dt = wait_for(lambda s: s["kpi"]["bands"]["CRITICAL"] >= 1, 180, "CRITICAL band")
    zone = next(z for z in status["zones"] if z["id"] == "zone-a")
    check("risk escalates to CRITICAL (>= 81)", zone["risk_score"] >= 81,
          f"risk={zone['risk_score']} in {dt:.0f}s")
    check("dashboard KPIs are dynamic", status["kpi"]["active_early_warnings"] >= 1,
          f"warnings={status['kpi']['active_early_warnings']} health={status['kpi']['system_health']}")

    st, alerts = call("/api/alerts?active=true")
    crit = [a for a in alerts.get("alerts", []) if a["alert_type"] == "CRITICAL"]
    check("CRITICAL alert created at >= 81", st == 200 and bool(crit),
          f"active alerts={alerts.get('count')}")
    check("alert message names zone and risk",
          crit and "EARLY WARNING" in (crit[0].get("message") or "")
          and "ZONE A" in (crit[0].get("message") or ""), (crit[0].get("message") or "")[:110])
    check("alert carries evidence signals", bool(crit and crit[0].get("evidence_signals")),
          str(crit[0].get("evidence_signals") if crit else None))

    if crit:
        aid = crit[0]["id"]
        st, resp = call(f"/api/alerts/{aid}/acknowledge", {})
        check("alert acknowledged", st == 200 and resp["alert"]["status"] == "ACKNOWLEDGED",
              f"status={st}")
        st, resp = call(f"/api/alerts/{aid}/acknowledge", {})
        check("second acknowledge is idempotent", st == 200, f"status={st}")
        st, resp = call("/api/alerts/999999/acknowledge", {})
        check("unknown alert -> 404", st == 404, f"status={st}")
    else:
        aid = None

    # --- inspection workflow (spec section 26) -------------------------------
    st, resp = call("/api/inspections", {"zone_id": "zone-a", "status": "IN_PROGRESS",
                                         "notes": "crewing to site"})
    check("POST /api/inspections (IN_PROGRESS)", st == 200 and resp.get("ok"), str(resp)[:140])
    st, resp = call("/api/inspections", {"zone_id": "zone-a", "status": "COMPLETED",
                                         "notes": "joint band replaced"})
    check("POST /api/inspections (COMPLETED)", st == 200 and resp.get("ok"), str(resp)[:140])
    st, resp = call("/api/inspections", {"zone_id": "zone-a", "status": "DANCING"})
    check("invalid inspection status rejected", st == 422, f"status={st}")

    # --- verification loop (spec section 27) ---------------------------------
    call("/api/simulation/repair", {"zone_id": "zone-a"})
    st, v = call("/api/verification", {"zone_id": "zone-a", "warmup_ticks": 45}, timeout=180)
    check("POST /api/verification", st == 200 and v.get("ok"), str(v)[:160])
    if st == 200:
        before = float(v["before"]["risk_score"])
        after = float(v["after"]["risk_score"])
        check("verification result recorded", v["result"] in ("RESOLUTION VERIFIED", "STILL ELEVATED"),
              v["result"])
        check("risk reduced after repair (before > after)", before > after,
              f"{before} -> {after} ({v.get('risk_reduction')} points)")
        check("resolution verified", v["result"] == "RESOLUTION VERIFIED",
              f"{before} -> {after}")
    st, vlist = call("/api/verification")
    check("GET /api/verification", st == 200 and vlist.get("count", 0) >= 1,
          f"count={vlist.get('count')}")

    # --- audit log (spec section 25) -----------------------------------------
    st, ev = call("/api/events?limit=200")
    types = {e["event_type"] for e in ev.get("events", [])}
    for needed in ("RISK_SCORE_CHANGED", "ANOMALY_DETECTED", "ALERT_CREATED", "ALERT_ACKNOWLEDGED",
                   "INSPECTION_STARTED", "VERIFICATION_COMPLETED"):
        check(f"audit event {needed}", needed in types, f"seen={sorted(types)}")
    check("audit event for anomaly injection",
          {"ANOMALY_INJECTED", "ANOMALY_ESCALATED"} & types,
          f"seen={sorted(types)}")
    check("audit log records only real events",
          all(e.get("event_type") for e in ev.get("events", [])),
          f"count={ev.get('count')}")

    # --- realtime ------------------------------------------------------------
    asyncio.run(ws_test())

    print(f"\n{PASSED} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("  FAILED:", f)
        raise SystemExit(1)
    print("SPEC API VERIFICATION PASSED")


if __name__ == "__main__":
    main()
