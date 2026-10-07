"""Diagnostic: is the model actually detecting, or is there leakage?"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.ml import build_matrices, load_bundle, ALARM_THRESHOLD

ds = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "dataset")
b = load_bundle()
df = pd.read_csv(os.path.join(ds, "test.csv"))
X, m = build_matrices(df, b["stats"])
p = b["iso"].transform(b["rf"].predict_proba(X)[:, 1])

m = m.copy()
m["p"] = p

print("=== probability distribution ===")
print("normal rows   :", np.percentile(p[m.label == 0], [50, 90, 99, 100]).round(4))
print("failure rows  :", np.percentile(p[m.label == 1], [0, 10, 50, 90]).round(4))
early = m[(m.severity >= 0.10) & (m.severity < 0.25)]
print("early (0.10-0.25):", np.percentile(early.p, [10, 50, 90]).round(4), "n=", len(early))

print("\n=== first 8 rows of 3 failure sequences (p by tick) ===")
fail_seqs = [s for s, g in m.groupby("seq_id") if (g.label == 1).any()][:3]
for s in fail_seqs:
    g = m[m.seq_id == s].sort_values("tick")
    print(s)
    print("  tick :", g.tick.head(8).tolist())
    print("  sev  :", g.severity.head(8).tolist())
    print("  p    :", g.p.head(8).round(3).tolist())

print("\n=== first 8 rows of 3 normal sequences ===")
norm_seqs = [s for s, g in m.groupby("seq_id") if (g.label == 1).sum() == 0][:3]
for s in norm_seqs:
    g = m[m.seq_id == s].sort_values("tick")
    print(s, "p:", g.p.head(8).round(3).tolist())

print("\n=== top features by importance ===")
for k, v in sorted(b["feature_importance"].items(), key=lambda kv: -kv[1])[:10]:
    print(f"  {k:28s} {v:.4f}")
