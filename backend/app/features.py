"""Feature extraction: window of raw readings -> one flat feature vector.

Identical code path is used offline (training/evaluation) and live (dashboard),
so what the model was trained on is exactly what it sees in production.
"""
from __future__ import annotations

import numpy as np

from .config import SENSORS, TOLERANCE

EPS = 1e-9

FEATURE_NAMES: list[str] = [f"{s}_{k}" for s in SENSORS for k in ("last", "mean", "std", "slope", "delta", "dev")]
CROSS_FEATURES = ["pressure_down_flow_up", "moisture_pressure_gap", "acoustic_moisture"]
FEATURE_NAMES = FEATURE_NAMES + CROSS_FEATURES


def extract_features(window: list[dict], stats: dict) -> np.ndarray:
    """window: oldest->newest readings of ONE zone; stats: robust baseline for that zone."""
    xs = np.arange(len(window), dtype=float)
    out: dict[str, float] = {}
    for s in SENSORS:
        vals = np.array([float(r[s]) for r in window], dtype=float)
        mu = float(vals.mean())
        sd = float(vals.std(ddof=0))
        slope = float(np.polyfit(xs, vals, 1)[0]) if len(vals) > 1 else 0.0
        delta = float(vals[-1] - vals[0])
        med = stats.get(s, {}).get("median", mu)
        dev = (mu - med) / TOLERANCE[s]
        out[f"{s}_last"] = vals[-1]
        out[f"{s}_mean"] = mu
        out[f"{s}_std"] = sd
        out[f"{s}_slope"] = slope
        out[f"{s}_delta"] = delta
        out[f"{s}_dev"] = dev

    # physically meaningful interactions (the classic leak signatures)
    out["pressure_down_flow_up"] = max(0.0, -out["pressure_dev"]) * max(0.0, out["flow_dev"])
    out["moisture_pressure_gap"] = max(0.0, out["moisture_dev"]) * max(0.0, -out["pressure_dev"])
    out["acoustic_moisture"] = max(0.0, out["vibration_dev"]) * max(0.0, out["moisture_dev"])
    return np.array([out[k] for k in FEATURE_NAMES], dtype=float)


def robust_stats(rows: list[dict]) -> dict:
    """Median / MAD-scaled sigma per sensor from healthy-operation readings."""
    stats: dict[str, dict] = {}
    for s in SENSORS:
        vals = np.array([float(r[s]) for r in rows], dtype=float)
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med)))
        sigma = 1.4826 * mad if mad > 1e-9 else float(vals.std(ddof=0)) or 1e-6
        stats[s] = {"median": med, "sigma": max(sigma, 1e-6)}
    return stats
