"""Drive the exact judge-demonstration sequence through the live HTTP API
and assert the system behaves as claimed. Prints an auditable trace."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request as u

B = "http://127.0.0.1:8000"


def call(path, payload=None, timeout=180):
    if payload is None:
        req = u.Request(B + path)
    else:
        req = u.Request(B + path, data=json.dumps(payload).encode(),
                        headers={"Content-Type": "application/json"}, method="POST")
    with u.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def status():
    return call("/current-status")


def zone(s, zid="zone-b"):
    return next(z for z in s["zones"] if z["id"] == zid)


def wait(pred, seconds, label):
    t0 = time.time()
    while time.time() - t0 < seconds:
        s = status()
        if pred(s):
            return s, time.time() - t0
        time.sleep(2)
    raise SystemExit(f"TIMEOUT waiting for: {label}")


def main():
    log = []

    def note(msg):
        print(msg, flush=True)
        log.append(msg)

    # STEP 1-2: normal infrastructure, start live simulation
    call("/simulate", {"action": "reset"})
    call("/simulate", {"action": "start"})
    s, dt = wait(lambda s: zone(s)["risk_score"] > 0, 40, "window fill")
    z = zone(s)
    note(f"STEP 1-2  normal after {dt:.0f}s: risk={z['risk_score']} band={z['band']} "
         f"prob={z['failure_probability']}% | all bands={s['kpi']['bands']}")

    assert z["band"] == "NORMAL", f"expected NORMAL, got {z['band']}"
    assert not s["kpi"]["active_early_warnings"], "no warning expected while healthy"

    # STEP 3-7: introduce hidden failure, watch it escalate
    call("/simulate", {"action": "introduce_failure", "zone_id": "zone-b", "magnitude": 1.0})
    t0 = time.time()
    seq = []
    seen = []
    final = None
    while time.time() - t0 < 150:
        s = status()
        z = zone(s)
        if not seen or seen[-1] != z["band"]:
            seen.append(z["band"])
            note(f"STEP 4-6  t+{int(time.time()-t0):3d}s  {z['band']:8s} risk={z['risk_score']:5.1f} "
                 f"prob={z['failure_probability']:5.1f}%")
        if z["band"] == "CRITICAL":
            final = z
            break
        time.sleep(2)

    assert final, f"never reached CRITICAL (saw {seen})"
    assert "CRITICAL" in seen and "NORMAL" in seen, seen
    ev = call("/anomalies")["anomalies"]
    assert ev, "expected an anomaly event"
    top = ev[0]
    note(f"STEP 7      EARLY FAILURE DETECTED: event #{top['id']} peak={top['peak_risk']} "
         f"band={top['band']} title={top['title']!r}")

    # STEP 8: evidence
    evd = zone(status())["evidence"]
    states = {s0["label"]: s0["state"] for s0 in evd["sensors"]}
    note(f"STEP 8      evidence: {states}")
    note(f"            confidence={evd['confidence']}% isolation={evd['isolation_score']} "
         f"model_prob={evd['failure_probability']}% hist={evd.get('historical_pattern', {}).get('source')}")
    assert sum(1 for v in states.values() if v != "Normal") >= 3, "expected >=3 abnormal signals"

    # STEP 9: recommendation
    rec = zone(status())["recommendation"]
    note(f"STEP 9      recommended: [{rec['priority']}] {rec['action'][:110]}")
    assert rec["priority"] in ("HIGH", "MEDIUM") and "Inspect" in rec["action"]

    # prediction + risk + zones endpoints
    pred = call("/prediction?zone_id=zone-b")
    note(f"            prediction trajectory={pred['trajectory']['direction']} timeline={len(pred['timeline'])} entries")
    rs = call("/risk-score")["scores"]["zone-b"]
    note(f"            risk-score endpoint: {rs['risk_score']} components={rs['components']}")
    iz = call("/infrastructure-zones")["zones"]
    note(f"            infrastructure-zones: {len(iz)} zones, risk_series pts={[len(z['risk_series']) for z in iz]}")

    # STEP 10-11: repair then verify
    call("/simulate", {"action": "repair", "zone_id": "zone-b"})
    time.sleep(3)
    ver = call("/verification", {"event_id": top["id"], "zone_id": "zone-b", "warmup_ticks": 45})
    note(f"STEP 11     verification: {ver['result']}  before={ver['before']} after={ver['after']}")

    # STEP 12: risk dropped
    s = status()
    z = zone(s)
    note(f"STEP 12     after verification: risk={z['risk_score']} band={z['band']} "
         f"bands={s['kpi']['bands']} warnings={s['kpi']['active_early_warnings']}")
    assert ver["result"] == "RESOLUTION VERIFIED", ver
    assert z["band"] == "NORMAL", z["band"]
    assert z["risk_score"] < ver["before"]["risk_score"], "risk must decrease"

    # other endpoints used by the UI
    for path in ("/metrics", "/experiments", "/readings?zone_id=zone-b&limit=5",
                 "/inspections", "/verifications", "/infrastructure-zones", "/anomalies"):
        r = call(path)
        note(f"GET {path:45s} -> ok ({str(type(r).__name__)})")

    note("\nFAILURE IDENTIFIED BEFORE VISIBLE EMERGENCY. — ALL API DEMO STEPS PASSED")
    with open("api_demo_log.txt", "w") as f:
        f.write("\n".join(log))


if __name__ == "__main__":
    main()
