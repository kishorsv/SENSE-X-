"""Smoke test: run the real live pipeline (same code as the dashboard) through
NORMAL -> hidden leak -> progression -> repair -> verification and print the trace.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db
from app.config import ZONES
from app.main import S, ensure_state, process_zone, run_ticks
from app.simulator import SensorHub


def snapshot(label: str) -> None:
    row = []
    for z in ZONES:
        c = S["current"][z["id"]]
        r = c.get("readings", c.get("latest", {}))
        row.append(
            f'{z["name"]}: risk={c.get("risk_score", 0):5.1f} {c.get("band", "NORMAL"):8s} '
            f'p={c.get("failure_probability", 0):5.1f}% '
            f'P={r.get("pressure", 0):.3f} M={r.get("moisture", 0):.1f} V={r.get("vibration", 0):.3f}'
        )
    print(f"{label:28s} | " + " | ".join(row))


def main() -> None:
    # use a scratch database so the smoke test never fights the running API for the file lock
    db.DB_PATH = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "smoke_scratch.db"
    )
    if os.path.exists(db.DB_PATH):
        os.remove(db.DB_PATH)
    db.init_db(ZONES)
    S["bundle"] = __import__("app.ml", fromlist=["load_bundle"]).load_bundle()
    ensure_state()

    print("--- phase 1: healthy infrastructure (60 ticks) ---")
    run_ticks(60)
    snapshot("after 60 healthy ticks")

    print("--- phase 2: introduce hidden leak in ZONE B ---")
    S["hub"].introduce_leak("zone-b")
    bands_seen = []
    for i in range(1, 71):
        run_ticks(1)
        b = S["current"]["zone-b"]["band"]
        if not bands_seen or bands_seen[-1][1] != b:
            bands_seen.append((i, b, S["current"]["zone-b"]["risk_score"]))
        if i % 15 == 0:
            snapshot(f"leak t+{i}")
    print("ZONE B band progression:", bands_seen)
    zb = S["current"]["zone-b"]
    print("evidence:", [(s["label"], s["state"], s["sub_score"]) for s in zb["evidence"]["sensors"]])
    print("recommendation:", zb["recommendation"])

    print("--- phase 3: repair + verify ---")
    S["hub"].repair("zone-b")
    for i in range(1, 41):
        run_ticks(1)
        if S["current"]["zone-b"]["risk_score"] <= 30:
            print(f"risk returned to NORMAL band after {i} ticks "
                  f"(risk={S['current']['zone-b']['risk_score']})")
            break
    else:
        print("WARNING: risk did not return to NORMAL within 40 ticks")
    snapshot("after repair")

    ev = db.list_events(5)
    print("events:", [(e["id"], e["zone_id"], e["band"], e["peak_risk"], e["status"]) for e in ev])
    ok = (
        S["current"]["zone-b"]["risk_score"] <= 30
        and any(b[1] in ("WARNING", "CRITICAL") for b in bands_seen)
        and all(S["current"][z["id"]]["band"] == "NORMAL" for z in ZONES if z["id"] != "zone-b")
    )
    print("\nSMOKE TEST:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
