"""SENSE-X ML engine.

Two complementary models over one shared feature vector:

  1. IsolationForest  (unsupervised, trained on HEALTHY data only)
        -> "is this stream unlike anything the asset has ever done?"
  2. RandomForest     (supervised, trained on labelled normal vs early-failure)
        -> P(failure), isotonic-calibrated on a held-out validation split

Both are intentionally explainable: feature importances + per-sample
contributions feed the Evidence panel.
"""
from __future__ import annotations

import json
import os
import pickle
import time
from collections import deque

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.preprocessing import StandardScaler

from .config import SENSORS, SIGNAL_WEIGHTS, SUSTAINED_TICKS, TOLERANCE, WINDOW, ZONES
from .features import FEATURE_NAMES, extract_features, robust_stats

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data"
)
ARTIFACT_PATH = os.path.join(DATA_DIR, "model", "sensex_model.pkl")
METRICS_PATH = os.path.join(DATA_DIR, "model", "metrics.json")
ALARM_THRESHOLD = 0.50
SEVERITY_LABEL_THRESHOLD = 0.10


# ---------------------------------------------------------------------------
# feature matrix building (same code path offline and live)
# ---------------------------------------------------------------------------
def build_matrices(df: pd.DataFrame, stats: dict) -> tuple[np.ndarray, pd.DataFrame]:
    """Stream each sequence through a rolling window -> feature rows + kept meta rows."""
    feats: list[np.ndarray] = []
    kept: list[dict] = []
    for seq_id, g in df.groupby("seq_id", sort=False):
        g = g.sort_values("tick")
        buf: deque[dict] = deque(maxlen=WINDOW)
        rows = g.to_dict("records")
        for i, row in enumerate(rows):
            buf.append(row)
            if len(buf) < WINDOW:
                continue
            feats.append(extract_features(list(buf), stats.get(row["zone_id"], {})))
            kept.append(
                {
                    "seq_id": seq_id,
                    "zone_id": row["zone_id"],
                    "tick": row["tick"],
                    "label": row["label"],
                    "eval_include": row["eval_include"],
                    "severity": row["severity"],
                    "leak_active": row["leak_active"],
                }
            )
    return np.vstack(feats), pd.DataFrame(kept)


# ---------------------------------------------------------------------------
# training
# ---------------------------------------------------------------------------
def train() -> dict:
    t0 = time.time()
    ds = os.path.join(DATA_DIR, "dataset")
    train_df = pd.read_csv(os.path.join(ds, "train.csv"))
    val_df = pd.read_csv(os.path.join(ds, "val.csv"))
    test_df = pd.read_csv(os.path.join(ds, "test.csv"))

    # 1) robust healthy baseline per zone (Phase-1 baseline learning)
    healthy = train_df[train_df["leak_active"] == 0]
    stats = {z["id"]: robust_stats(healthy[healthy["zone_id"] == z["id"]].to_dict("records")) for z in ZONES}

    Xtr, mtr = build_matrices(train_df, stats)
    Xva, mva = build_matrices(val_df, stats)
    Xte, mte = build_matrices(test_df, stats)

    # 2) unsupervised: healthy-only IsolationForest
    normal_mask = (mtr["leak_active"] == 0).to_numpy()
    scaler = StandardScaler().fit(Xtr[normal_mask])
    Xn = scaler.transform(Xtr[normal_mask])
    iforest = IsolationForest(
        n_estimators=300, contamination=0.01, random_state=11, n_jobs=-1
    ).fit(Xn)
    dec_mean = float(iforest.decision_function(Xn).mean())
    dec_std = float(iforest.decision_function(Xn).std())

    # 3) supervised: labelled RandomForest
    rf = RandomForestClassifier(
        n_estimators=400, max_depth=14, min_samples_leaf=4,
        class_weight="balanced", random_state=11, n_jobs=-1,
    ).fit(Xtr, mtr["label"].to_numpy())

    # 4) isotonic calibration on the held-out validation split
    raw_va = rf.predict_proba(Xva)[:, 1]
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(raw_va, mva["label"].to_numpy())

    bundle = {
        "feature_names": FEATURE_NAMES,
        "stats": stats,
        "scaler": scaler,
        "iforest": iforest,
        "if_dec_mean": dec_mean,
        "if_dec_std": dec_std,
        "rf": rf,
        "iso": iso,
        "feature_median": {k: float(np.median(Xtr[:, i])) for i, k in enumerate(FEATURE_NAMES)},
        "feature_importance": dict(zip(FEATURE_NAMES, [float(v) for v in rf.feature_importances_])),
        "trained_at": time.time(),
        "dataset": {
            "label": "Prototype simulation dataset",
            "train_rows": int(len(train_df)), "val_rows": int(len(val_df)), "test_rows": int(len(test_df)),
            "train_pos": int(train_df["label"].sum()), "val_pos": int(val_df["label"].sum()),
            "test_pos": int(test_df["label"].sum()),
        },
        "train_time_s": None,
    }

    metrics = evaluate(bundle, test_df, Xte, mte)
    metrics["verification"] = evaluate_verification(bundle)
    metrics["dataset"] = bundle["dataset"]
    metrics["model"] = {
        "baseline": "robust median/MAD per zone (healthy training data)",
        "anomaly_detector": "IsolationForest (healthy-only)",
        "classifier": "RandomForest + isotonic calibration",
        "window": WINDOW,
        "alarm_threshold": ALARM_THRESHOLD,
        "sustained_ticks": SUSTAINED_TICKS,
    }
    metrics["train_seconds"] = round(time.time() - t0, 2)

    os.makedirs(os.path.dirname(ARTIFACT_PATH), exist_ok=True)
    with open(ARTIFACT_PATH, "wb") as f:
        pickle.dump(bundle, f)
    with open(METRICS_PATH, "w") as f:
        json.dump(metrics, f, indent=2)
    return metrics


# ---------------------------------------------------------------------------
# scoring
# ---------------------------------------------------------------------------
def load_bundle() -> dict:
    with open(ARTIFACT_PATH, "rb") as f:
        return pickle.load(f)


def score_vector(bundle: dict, fv: np.ndarray) -> dict:
    fv = fv.reshape(1, -1)
    raw = float(bundle["rf"].predict_proba(fv)[0, 1])
    p_fail = float(bundle["iso"].predict([raw])[0])
    dec = float(bundle["iforest"].decision_function(bundle["scaler"].transform(fv))[0])
    dev = (bundle["if_dec_mean"] - dec) / max(bundle["if_dec_std"], 1e-9)
    iso_score = float(np.clip(100.0 * _smoothstep(np.clip(dev / 4.0, 0.0, 1.0)), 0, 100))
    return {
        "raw_probability": raw,
        "failure_probability": p_fail,
        "isolation_deviation": dev,
        "isolation_score": iso_score,
        "isolation_flag": bool(dev > 2.0),
    }


def _smoothstep(x: float) -> float:
    x = float(np.clip(x, 0.0, 1.0))
    return x * x * (3 - 2 * x)


# ---------------------------------------------------------------------------
# evaluation on the held-out TEST split
# ---------------------------------------------------------------------------
def evaluate(bundle: dict, test_df: pd.DataFrame, Xte: np.ndarray, mte: pd.DataFrame) -> dict:
    raw = bundle["rf"].predict_proba(Xte)[:, 1]
    p = bundle["iso"].transform(raw)
    dec = bundle["iforest"].decision_function(bundle["scaler"].transform(Xte))
    dev = (bundle["if_dec_mean"] - dec) / max(bundle["if_dec_std"], 1e-9)

    mask = mte["eval_include"].to_numpy().astype(bool)
    y = mte["label"].to_numpy()[mask]
    ph = (p[mask] >= ALARM_THRESHOLD).astype(int)

    sample = {
        "accuracy": float(accuracy_score(y, ph)),
        "precision": float(precision_score(y, ph, zero_division=0)),
        "recall": float(recall_score(y, ph, zero_division=0)),
        "f1": float(f1_score(y, ph, zero_division=0)),
        "false_positive_rate": float(((ph == 1) & (y == 0)).sum() / max((y == 0).sum(), 1)),
        "roc_auc": float(roc_auc_score(y, p[mask])),
        "pr_auc": float(average_precision_score(y, p[mask])),
        "support_normal": int((y == 0).sum()),
        "support_failure": int((y == 1).sum()),
        "threshold": ALARM_THRESHOLD,
    }

    # ---- recall stratified by how developed the leak is (honest early-warning view)
    strata = {}
    for name, lo, hi in (
        ("early_severity_0.10_0.25", 0.10, 0.25),
        ("mid_severity_0.25_0.50", 0.25, 0.50),
        ("late_severity_0.50_1.00", 0.50, 1.00),
    ):
        sel = mask & (mte["severity"].to_numpy() >= lo) & (mte["severity"].to_numpy() < hi)
        if sel.sum():
            ysel = mte["label"].to_numpy()[sel]
            psel = p[sel]
            strata[name] = {
                "support": int(sel.sum()),
                "recall_at_threshold": float(((psel >= ALARM_THRESHOLD) & (ysel == 1)).sum() / max((ysel == 1).sum(), 1)),
                "mean_failure_probability": float(psel.mean()),
            }
    sample["by_leak_severity"] = strata

    # ---- event level: sustained alarm, per sequence ----
    det_lat, det_lat_from_intro, alarms, premature = [], [], 0, 0
    fail_seqs = 0
    for seq_id, idx in mte.groupby("seq_id").groups.items():
        sub = mte.loc[idx].sort_values("tick")
        pv = pd.Series(p, index=mte.index).loc[sub.index].to_numpy()
        alarm_at = _first_sustained(pv)
        is_fail = bool((sub["label"] == 1).any())
        if is_fail:
            fail_seqs += 1
            ticks = sub["tick"].to_numpy()
            sevs = sub["severity"].to_numpy()
            leak = sub["leak_active"].to_numpy()
            meas_pos = np.flatnonzero(sevs >= SEVERITY_LABEL_THRESHOLD)
            intro_pos = np.flatnonzero(leak == 1)
            min_idx = int(meas_pos[0]) if len(meas_pos) else 0
            first_meas = int(ticks[min_idx])
            first_intro = int(ticks[intro_pos[0]]) if len(intro_pos) else first_meas
            # an alarm only counts as a detection if it starts at/after the first
            # measurable deviation; alarms confined to the healthy lead-in are
            # recorded as premature (false) alarms instead.
            alarm_at_eff = _first_sustained_from(pv, min_idx)
            if alarm_at_eff is not None:
                alarms += 1
                det_lat.append(int(ticks[alarm_at_eff] - first_meas))
                det_lat_from_intro.append(int(ticks[alarm_at_eff] - first_intro))
            elif alarm_at is not None:
                premature += 1

    normal_seqs = [s for s, g in mte.groupby("seq_id") if (g["label"] == 1).sum() == 0]
    fa = 0
    for seq_id in normal_seqs:
        sub = mte[mte["seq_id"] == seq_id].sort_values("tick")
        pv = pd.Series(p, index=mte.index).loc[sub.index].to_numpy()
        if _first_sustained(pv) is not None:
            fa += 1

    event = {
        "test_sequences": int(mte["seq_id"].nunique()),
        "failure_sequences": fail_seqs,
        "detected_failure_sequences": alarms,
        "detection_rate": float(alarms / max(fail_seqs, 1)),
        "normal_sequences": len(normal_seqs),
        "false_alarm_sequences": fa,
        "false_alarm_sequence_rate": float(fa / max(len(normal_seqs), 1)),
        "mean_detection_latency_sim_min": float(np.mean(det_lat)) if det_lat else None,
        "median_detection_latency_sim_min": float(np.median(det_lat)) if det_lat else None,
        "mean_latency_from_leak_introduction_sim_min": float(np.mean(det_lat_from_intro)) if det_lat_from_intro else None,
        "median_latency_from_leak_introduction_sim_min": float(np.median(det_lat_from_intro)) if det_lat_from_intro else None,
        "premature_alarm_sequences": premature,
        "latency_unit": "simulated minutes (1 tick = 1 simulated minute)",
        "isolation_forest_flagged_failure_rate": float((dev[(mte['label'] == 1).to_numpy()] > 2.0).mean()),
    }
    return {"sample_level": sample, "event_level": event}


def _first_sustained(p: np.ndarray, k: int = SUSTAINED_TICKS) -> int | None:
    return _first_sustained_from(p, 0, k)


def _first_sustained_from(p: np.ndarray, start: int, k: int = SUSTAINED_TICKS) -> int | None:
    run = 0
    for i in range(start, len(p)):
        run = run + 1 if p[i] >= ALARM_THRESHOLD else 0
        if run >= k:
            return i - k + 1
    return None


# ---------------------------------------------------------------------------
# closed-loop verification experiment (leak -> repair -> recovery)
# ---------------------------------------------------------------------------
def evaluate_verification(bundle: dict) -> dict:
    from .pipeline import score_window   # late import: pipeline depends on ml

    path = os.path.join(DATA_DIR, "dataset", "verification.csv")
    if not os.path.exists(path):
        return {}
    df = pd.read_csv(path)
    to_normal, verified = [], 0
    for seq_id, g in df.groupby("seq_id", sort=False):
        g = g.sort_values("tick")
        rows = g.to_dict("records")
        repair_tick = int(g.loc[g["severity"].idxmax(), "tick"])
        buf: deque[dict] = deque(maxlen=WINDOW)
        recovered_at = None
        for row in rows:
            buf.append(row)
            if len(buf) < WINDOW:
                continue
            res = score_window(bundle, list(buf), row["zone_id"])
            if row["tick"] > repair_tick and res["risk_score"] <= 30:
                recovered_at = row["tick"]
                break
        if recovered_at is not None:
            verified += 1
            to_normal.append(recovered_at - repair_tick)
    return {
        "verification_sequences": int(df["seq_id"].nunique()),
        "verified_sequences": verified,
        "resolution_verification_rate": float(verified / max(df["seq_id"].nunique(), 1)),
        "mean_ticks_to_normal_band": float(np.mean(to_normal)) if to_normal else None,
        "median_ticks_to_normal_band": float(np.median(to_normal)) if to_normal else None,
        "unit": "simulated minutes after repair",
    }
