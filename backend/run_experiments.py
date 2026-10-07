"""SENSE-X controlled experiments (3 scenarios), run through the REAL live pipeline.

Every number written to data/experiments.json is produced by executing the same
code that serves the dashboard - nothing is hard-coded.

    TEST 1  normal infrastructure        -> expect no warning
    TEST 2  small hidden failure         -> expect early anomaly detected
    TEST 3  increasing failure signal    -> expect WARNING / CRITICAL

Usage: python run_experiments.py
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "experiments.json")


def prepare_scratch_db() -> None:
    from app import db

    scratch = os.path.join(ROOT, "data", "experiments_scratch.db")
    if os.path.exists(scratch):
        os.remove(scratch)
    db.DB_PATH = scratch


def detect_timing(zone_id: str, needed: int = 3) -> tuple[int | None, dict]:
    """Run ticks until the zone reports an anomaly `needed` times in a row."""
    from app.main import S, run_ticks

    streak = 0
    for i in range(1, 181):
        run_ticks(1)
        cur = S["current"][zone_id]
        if cur.get("anomaly_detected"):
            streak += 1
            if streak >= needed:
                return i, cur
        else:
            streak = 0
    return None, S["current"][zone_id]


def main() -> None:
    from app import db
    from app.config import ZONES
    from app.main import S, ensure_state, reset_state, run_ticks
    from app.ml import load_bundle

    prepare_scratch_db()
    db.init_db(ZONES)
    S["bundle"] = load_bundle()
    ensure_state()

    results = []

    # ---------------- TEST 1 ----------------
    reset_state()
    run_ticks(120)
    zones1 = {z["id"]: dict(S["current"][z["id"]]) for z in ZONES}
    max_risk1 = max(c["risk_score"] for c in zones1.values())
    anomalies1 = db.list_events(50)
    ai_result1 = "NO WARNING" if max_risk1 <= 30 and not anomalies1 else "FALSE WARNING"
    results.append(
        {
            "test": "TEST 1 - Normal infrastructure",
            "condition": "120 simulated minutes, healthy operation (incl. rain, pump cycles, demand transients, sensor bias)",
            "expected": "No warning",
            "ai_result": ai_result1,
            "risk_score": round(max_risk1, 1),
            "bands": {z["id"]: zones1[z["id"]]["band"] for z in ZONES},
            "max_failure_probability_pct": max(c["failure_probability"] for c in zones1.values()),
            "events_created": len(anomalies1),
            "detection_time": "n/a (no anomaly expected)",
            "evidence": {z["id"]: zones1[z["id"]]["evidence"]["sensors"] for z in ZONES},
            "pass": ai_result1 == "NO WARNING",
        }
    )

    # ---------------- TEST 2 ----------------
    reset_state()
    run_ticks(60)  # stable baseline before the failure
    pre = dict(S["current"]["zone-b"])
    S["hub"].introduce_leak("zone-b", magnitude=0.55)  # small, hidden
    t2, cur2 = detect_timing("zone-b")
    results.append(
        {
            "test": "TEST 2 - Small hidden failure",
            "condition": "Small leak (severity ramp 0.55x) introduced in ZONE B; no visible damage anywhere",
            "expected": "Early anomaly detected",
            "ai_result": "ANOMALY DETECTED" if t2 else "NOT DETECTED",
            "risk_score_before": round(pre["risk_score"], 1),
            "risk_score": round(cur2["risk_score"], 1),
            "band": cur2["band"],
            "failure_probability_pct": cur2["failure_probability"],
            "confidence_pct": cur2["confidence"],
            "leak_severity_at_detection": round(S["hub"].zones["zone-b"].severity, 3),
            "detection_time": f"{t2} simulated minutes after leak introduction" if t2 else "not detected in 180 sim min",
            "detection_time_sim_min": t2,
            "primary_evidence": [
                f'{s["label"]}: {s["state"]} (sub-score {s["sub_score"]})'
                for s in cur2["evidence"]["sensors"]
                if s["sub_score"] >= 30
            ],
            "recommendation": cur2["recommendation"],
            "pass": bool(t2),
        }
    )

    # ---------------- TEST 3 ----------------
    # continuing, increasing failure signal in the same zone (no repair yet)
    t3_band = None
    t3 = None
    for i in range(1, 121):
        run_ticks(1)
        cur = S["current"]["zone-b"]
        if cur["band"] in ("WARNING", "CRITICAL") and t3 is None:
            t3 = i
            t3_band = cur["band"]
        if cur["band"] == "CRITICAL":
            t3_band = "CRITICAL"
            t3 = t3 if t3 else i
            break
    cur3 = S["current"]["zone-b"]
    results.append(
        {
            "test": "TEST 3 - Increasing failure signal",
            "condition": "Same hidden leak continues to develop in ZONE B (severity ramps toward 1.0)",
            "expected": "Warning / Critical status",
            "ai_result": f'BAND = {cur3["band"]}',
            "risk_score": round(cur3["risk_score"], 1),
            "first_warning_time": f"{t3} simulated minutes after TEST 2 detection" if t3 else "not reached",
            "failure_probability_pct": cur3["failure_probability"],
            "confidence_pct": cur3["confidence"],
            "leak_severity_now": round(S["hub"].zones["zone-b"].severity, 3),
            "band_progression": S["transitions"]["zone-b"],
            "primary_evidence": [
                f'{s["label"]}: {s["state"]} (sub-score {s["sub_score"]})'
                for s in cur3["evidence"]["sensors"]
                if s["sub_score"] >= 30
            ],
            "recommendation": cur3["recommendation"],
            "pass": cur3["band"] in ("WARNING", "CRITICAL"),
        }
    )

    # ---------------- closed loop: repair + verification ----------------
    peak = cur3["risk_score"]
    S["hub"].repair("zone-b")
    run_ticks(45)
    after = S["current"]["zone-b"]
    ev = db.get_latest_event("zone-b") or {}
    ver_result = "RESOLUTION VERIFIED" if after["risk_score"] <= 30 else "STILL ELEVATED"
    if ev:
        db.insert_verification(
            ev["id"], "zone-b",
            {"risk_score": ev["peak_risk"], "band": ev["band"]},
            {"risk_score": after["risk_score"], "band": after["band"]},
            ver_result, {"source": "run_experiments.py"},
        )
    results.append(
        {
            "test": "TEST 3b - Repair + verification (closed loop)",
            "condition": "Leak repaired, 45 simulated minutes of new readings collected",
            "expected": "Risk falls back to NORMAL and resolution is verified",
            "ai_result": ver_result,
            "risk_score_before": round(peak, 1),
            "risk_score": round(after["risk_score"], 1),
            "band": after["band"],
            "verification_time": "45 simulated minutes of post-repair readings",
            "pass": ver_result == "RESOLUTION VERIFIED",
        }
    )

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset_label": "Prototype simulation dataset",
        "engine": "Same live pipeline as the dashboard (app/main.py run_ticks)",
        "results": results,
        "all_passed": all(r["pass"] for r in results),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(payload, f, indent=2, default=str)

    # markdown results table
    print("\n| Scenario | Expected | AI Result | Risk Score | Detection Time |")
    print("|---|---|---|---|---|")
    for r in results:
        print(f"| {r['test']} | {r['expected']} | {r['ai_result']} | {r['risk_score']} | {r.get('detection_time', r.get('verification_time', '-'))} |")
    print("\nALL SCENARIOS:", "PASS" if payload["all_passed"] else "FAIL")
    print("written:", OUT)


if __name__ == "__main__":
    main()
