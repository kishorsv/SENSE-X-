"""Train the SENSE-X anomaly/failure models on the prototype simulation dataset.

Usage:  python train.py
Outputs: data/model/sensex_model.pkl, data/model/metrics.json
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.ml import train


def main() -> None:
    m = train()
    s = m["sample_level"]
    e = m["event_level"]
    v = m["verification"]
    print("\n=== SENSE-X model evaluation (held-out TEST split) ===")
    print(f"dataset           : {m['dataset']['label']}")
    print(f"accuracy          : {s['accuracy']:.4f}")
    print(f"precision         : {s['precision']:.4f}")
    print(f"recall            : {s['recall']:.4f}")
    print(f"f1                : {s['f1']:.4f}")
    print(f"false-positive rt : {s['false_positive_rate']:.4f}")
    print(f"roc_auc           : {s['roc_auc']:.4f}")
    print(f"pr_auc            : {s['pr_auc']:.4f}")
    print(f"detection rate    : {e['detection_rate']:.4f} "
          f"({e['detected_failure_sequences']}/{e['failure_sequences']} failure sequences)")
    print(f"false-alarm seqs  : {e['false_alarm_sequence_rate']:.4f} "
          f"({e['false_alarm_sequences']}/{e['normal_sequences']})")
    print(f"detection latency : mean={e['mean_detection_latency_sim_min']} "
          f"median={e['median_detection_latency_sim_min']} sim-min after measurable deviation")
    print(f"                  : mean={e['mean_latency_from_leak_introduction_sim_min']} sim-min after leak introduction")
    print(f"verification      : {v.get('resolution_verification_rate')} verified in "
          f"mean {v.get('mean_ticks_to_normal_band')} sim-min after repair")
    print(f"train time        : {m['train_seconds']}s")
    print("\nwritten:", "data/model/metrics.json")


if __name__ == "__main__":
    main()
