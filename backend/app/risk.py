"""Risk engine: Early Failure Risk Score, evidence, recommendation, prediction.

The score is a transparent blend of four independent evidence groups
(config.RISK_WEIGHTS) - nothing is hard-coded to a scenario result:

    risk = 0.30 * model probability (calibrated RandomForest)
         + 0.15 * isolation deviation (IsolationForest vs healthy history)
         + 0.35 * multi-signal physical deviation composite
         + 0.20 * persistence / progression of the deviation
"""
from __future__ import annotations

import math
from collections import deque

from .config import (
    BANDS,
    RISK_WEIGHTS,
    SENSOR_META,
    SIGNAL_WEIGHTS,
    TOLERANCE,
    band_for,
)
from .features import FEATURE_NAMES


def _smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def sub_scores(window: list[dict], stats: dict) -> dict:
    """0-100 deviation sub-score per sensor, from the rolling window mean vs baseline."""
    out = {}
    for s, w in SIGNAL_WEIGHTS.items():
        vals = [float(r[s]) for r in window]
        mu = sum(vals) / len(vals)
        med = stats.get(s, {}).get("median", mu)
        dev = abs(mu - med) / TOLERANCE[s]
        out[s] = 100.0 * _smoothstep(dev)
    return out


def composite_signal_score(subs: dict) -> float:
    return sum(subs[s] * SIGNAL_WEIGHTS[s] for s in subs)


def persistence_score(history: list[float], current: float) -> float:
    """Rewards a deviation that persists and keeps growing (progressive failure),
    not a single-sample spike (which healthy demand transients also cause)."""
    if not history:
        return 0.0
    above = sum(1 for h in history if h > 25.0) / len(history)
    trend = 0.0
    if len(history) >= 4:
        first = sum(history[: len(history) // 2]) / max(1, len(history) // 2)
        last = sum(history[len(history) // 2:]) / max(1, len(history) - len(history) // 2)
        trend = max(0.0, min(1.0, (last - first) / 25.0))
    level = min(1.0, current / 70.0)
    return 100.0 * (0.55 * above + 0.30 * trend + 0.15 * level)


def compute_risk(ml: dict, subs: dict, composite: float, persistence: float) -> dict:
    parts = {
        "model": RISK_WEIGHTS["model"] * ml["failure_probability"] * 100.0,
        "isolation": RISK_WEIGHTS["isolation"] * ml["isolation_score"],
        "signals": RISK_WEIGHTS["signals"] * composite,
        "persistence": RISK_WEIGHTS["persistence"] * persistence,
    }
    score = max(0.0, min(100.0, sum(parts.values())))
    return {"risk_score": round(score, 1), "band": band_for(score), "components": {k: round(v, 1) for k, v in parts.items()}}


# ---------------------------------------------------------------------------
# evidence / explanation
# ---------------------------------------------------------------------------
def sensor_state(sub: float, z: float) -> str:
    if sub >= 65:
        return "Strong anomaly"
    if sub >= 30:
        return "Moderate anomaly"
    return "Normal"


def build_evidence(window: list[dict], stats: dict, subs: dict, ml: dict, risk: dict, bundle: dict) -> dict:
    latest = window[-1]
    entries = []
    for s in SIGNAL_WEIGHTS:
        vals = [float(r[s]) for r in window]
        mu = sum(vals) / len(vals)
        med = stats.get(s, {}).get("median", mu)
        sigma = stats.get(s, {}).get("sigma", 1e-6)
        z = (mu - med) / sigma
        delta_pct = (latest[s] - med) / abs(med) * 100.0 if med else 0.0
        entries.append(
            {
                "sensor": s,
                "label": SENSOR_META[s]["label"],
                "unit": SENSOR_META[s]["unit"],
                "current": round(float(latest[s]), 3),
                "baseline": round(med, 3),
                "delta_pct": round(delta_pct, 2),
                "z_score": round(z, 2),
                "deviation_pct_of_tolerance": round(abs(mu - med) / TOLERANCE[s] * 100.0, 1),
                "sub_score": round(subs[s], 1),
                "contribution": round(subs[s] * SIGNAL_WEIGHTS[s], 1),
                "state": sensor_state(subs[s], z),
            }
        )
    entries.sort(key=lambda e: e["contribution"], reverse=True)

    # top ML features driving this sample (importance x distance from learned norm)
    fv_key = _current_feature_key(window, stats)
    drivers = []
    imp = bundle.get("feature_importance", {})
    for name, value in fv_key.items():
        med = bundle.get("feature_median", {}).get(name, 0.0)
        drivers.append({"feature": name, "impact": float(imp.get(name, 0.0) * abs(value - med))})
    drivers.sort(key=lambda d: d["impact"], reverse=True)

    return {
        "sensors": entries,
        "ml_drivers": drivers[:5],
        "failure_probability": round(ml["failure_probability"] * 100.0, 1),
        "isolation_score": round(ml["isolation_score"], 1),
        "anomaly_detected": bool(
            risk["risk_score"] >= 31 or ml["failure_probability"] >= 0.5 or ml["isolation_flag"]
        ),
        "confidence": round(_confidence(ml, risk), 1),
        "components": risk["components"],
    }


def _confidence(ml: dict, risk: dict) -> float:
    """0-100 confidence in the current classification: agreement of the three views."""
    agree = 0.0
    p = ml["failure_probability"]
    iso = ml["isolation_score"] / 100.0
    sig = risk["components"]["signals"] / max(RISK_WEIGHTS["signals"] * 100.0, 1e-6)
    if risk["risk_score"] >= 61:
        agree = (p + iso + sig) / 3.0
    elif risk["risk_score"] >= 31:
        agree = 1.0 - abs((p + iso + sig) / 3.0 - 0.55)
    else:
        agree = 1.0 - (p + iso + sig) / 3.0
    return max(0.0, min(100.0, 100.0 * agree))


def _current_feature_key(window: list[dict], stats: dict) -> dict:
    import numpy as np

    from .features import extract_features

    fv = extract_features(window, stats)
    return dict(zip(FEATURE_NAMES, [float(v) for v in fv]))


# ---------------------------------------------------------------------------
# historical pattern matching (nearest previous failure signature)
# ---------------------------------------------------------------------------
def match_signature(subs: dict, signatures: list[dict], threshold: float = 55.0) -> dict | None:
    if not signatures:
        return None
    vec = [subs[s] for s in SIGNAL_WEIGHTS]
    best, best_d = None, 1e9
    for sig in signatures:
        raw = sig.get("vector", [])
        # stored signatures are {sensor: sub_score} dicts (also accept plain lists)
        sv = ([float(raw.get(k, 0.0)) for k in SIGNAL_WEIGHTS]
              if isinstance(raw, dict)
              else [float(x) for x in raw])
        if len(sv) != len(vec):
            continue
        d = math.sqrt(sum((a - b) ** 2 for a, b in zip(vec, sv)) / len(vec))
        if d < best_d:
            best, best_d = sig, d
    if best is None or best_d > threshold:
        return None
    return {
        "match": True,
        "distance": round(best_d, 1),
        "source": best.get("source", "previous event"),
        "zone": best.get("zone_id", "-"),
        "similarity": round(max(0.0, 100.0 - best_d), 1),
    }


# ---------------------------------------------------------------------------
# recommendation engine (condition-specific, not generic)
# ---------------------------------------------------------------------------
PRIORITY_BY_BAND = {"NORMAL": "NONE", "WATCH": "LOW", "WARNING": "MEDIUM", "CRITICAL": "HIGH"}


def recommend(band: str, zone: dict, entries: list[dict], ml: dict) -> dict:
    hot = [e for e in entries if e["sub_score"] >= 30]
    names = [e["sensor"] for e in hot]
    top = names[0] if names else "none"
    zone_label = zone["name"]
    asset = zone["asset"]

    if band == "NORMAL" and not hot:
        return {
            "detected": "No abnormality detected",
            "action": "Continue routine monitoring. No inspection required.",
            "priority": "NONE",
            "reason": "All signals remain inside the learned healthy envelope.",
            "signals": [],
        }

    if not hot:
        # risk is elevated by the model / isolation score although no single
        # channel has crossed its practical tolerance yet - say that plainly
        # instead of claiming "no abnormality".
        return {
            "detected": "Coherent multi-signal drift outside the learned healthy envelope",
            "action": (
                f"Keep {zone_label} ({asset}) under close watch and re-check the sensor calibration: "
                "the model sees a sustained multi-channel shift, but no single signal has crossed its "
                "physical tolerance yet."
            ),
            "priority": PRIORITY_BY_BAND[band],
            "reason": (
                "The supervised model and the deviation-from-history score are elevated together "
                f"(failure probability {round(ml['failure_probability'] * 100)}%), while every channel "
                "is still inside its individual tolerance."
            ),
            "signals": [],
        }

    has = set(names)
    if {"moisture", "pressure"} <= has or ({"moisture", "flow"} <= has):
        action = (
            f"Inspect underground pipe section in {zone_label} ({asset}): excavate/test "
            "the joint band and soil around the flow-meter chainage where moisture and "
            "pressure signatures overlap."
        )
        detected = "Potential hidden pipe leakage"
    elif "vibration" in has and "moisture" not in has:
        action = (
            f"Run an acoustic survey along the {zone_label} pressure line ({asset}); "
            "localise the turbulence source at joints/valves before moisture reaches the surface."
        )
        detected = "Acoustic anomaly consistent with a subsurface leak"
    elif {"pressure", "flow"} <= has:
        action = (
            f"Verify the bulk meter balance for {zone_label} ({asset}) and pressure-log "
            "the segment overnight; a pressure/flow imbalance suggests loss before visible seepage."
        )
        detected = "Process imbalance (pressure/flow) indicating possible water loss"
    elif "temperature" in has:
        action = (
            f"Thermal-check the {zone_label} line ({asset}); a local cooling trend with "
            "moisture rise indicates wet ground around the pipe."
        )
        detected = "Thermal signature of wet ground"
    else:
        only = SENSOR_META[top]["label"]
        action = (
            f"Spot-check the {only.lower()} sensor cluster in {zone_label} ({asset}) and keep the zone under "
            f"close watch: a single-channel deviation is not yet proof of a leak, but it is the earliest "
            f"stage of the signature this system looks for."
        )
        detected = f"Early single-channel anomaly led by {only} (corroboration pending)"

    if len(hot) >= 3:
        action += " Multiple independent signals agree - prioritise this inspection today."

    return {
        "detected": detected,
        "action": action,
        "priority": PRIORITY_BY_BAND[band],
        "reason": (
            f"{len(hot)} of 5 signals crossed their practical tolerance "
            f"({', '.join(e['label'] for e in hot)}); failure probability is "
            f"{round(ml['failure_probability'] * 100)}%."
        ),
        "signals": [e["label"] for e in hot],
    }


# ---------------------------------------------------------------------------
# prediction / trajectory
# ---------------------------------------------------------------------------
def trajectory(history: list[float]) -> dict:
    """Trend-based projection from the observed risk history.

    Deliberately labelled as a trend extrapolation - this prototype has no
    trained time-to-failure model and does not claim one.
    """
    if len(history) < 4:
        return {"direction": "insufficient history", "note": "Collecting evidence", "minutes_to_critical": None}
    recent = history[-12:]
    first = sum(recent[: len(recent) // 2]) / max(1, len(recent) // 2)
    last = sum(recent[len(recent) // 2:]) / max(1, len(recent) - len(recent) // 2)
    delta = last - first
    if delta > 6:
        direction = "ESCALATING"
    elif delta < -6:
        direction = "IMPROVING"
    else:
        direction = "STABLE"
    minutes = None
    if direction == "ESCALATING" and delta > 0:
        projected = int(math.ceil((81.0 - history[-1]) / (delta / max(1, len(recent) // 2))))
        minutes = max(0, projected) if history[-1] < 81 else 0
    return {
        "direction": direction,
        "delta_points": round(delta, 1),
        "minutes_to_critical": minutes,
        "note": "Linear trend extrapolation of observed risk - not a trained time-to-failure forecast.",
    }
