"""Inference pipeline: readings window -> features -> ML -> risk -> decision.

One function is used everywhere (live dashboard, offline evaluation, experiments),
so what you see on screen is produced by exactly the code that produced the
published metrics.
"""
from __future__ import annotations

from .config import SENSORS, band_for
from .features import extract_features
from .ml import score_vector
from .risk import (
    build_evidence,
    composite_signal_score,
    compute_risk,
    match_signature,
    persistence_score,
    recommend,
    sub_scores,
    trajectory,
)


def score_window(
    bundle: dict,
    window: list[dict],
    zone_id: str,
    history: list[float] | None = None,
    signatures: list[dict] | None = None,
    zone_meta: dict | None = None,
) -> dict:
    stats = bundle["stats"].get(zone_id) or next(iter(bundle["stats"].values()))
    fv = extract_features(window, stats)
    ml = score_vector(bundle, fv)

    subs = sub_scores(window, stats)
    composite = composite_signal_score(subs)
    hist = list(history or [])
    persistence = persistence_score(hist, composite)
    risk = compute_risk(ml, subs, composite, persistence)
    anomaly = risk["risk_score"] >= 31 or ml["failure_probability"] >= 0.5 or ml["isolation_flag"]
    evidence = build_evidence(window, stats, subs, ml, risk, bundle)
    zone_meta = zone_meta or {"id": zone_id, "name": zone_id.upper(), "asset": "", "location": ""}
    rec = recommend(risk["band"], zone_meta, evidence["sensors"], ml)
    sig = match_signature(subs, signatures or [])
    if sig:
        evidence["historical_pattern"] = sig

    return {
        "zone_id": zone_id,
        "anomaly_detected": bool(anomaly),
        "confidence": evidence["confidence"],
        "failure_probability": round(ml["failure_probability"] * 100.0, 1),
        "raw_probability": round(ml["raw_probability"], 4),
        "isolation_score": round(ml["isolation_score"], 1),
        "risk_score": risk["risk_score"],
        "band": risk["band"],
        "components": risk["components"],
        "sub_scores": {k: round(v, 1) for k, v in subs.items()},
        "composite": round(composite, 1),
        "persistence": round(persistence, 1),
        "evidence": evidence,
        "recommendation": rec,
        "trajectory": trajectory([]),
        "latest": {s: round(float(window[-1][s]), 3) for s in SENSORS},
    }


def with_trajectory(result: dict, risk_history: list[float]) -> dict:
    result["trajectory"] = trajectory(risk_history)
    return result
