"""Generate the SENSE-X prototype simulation dataset.

Produces clearly-labelled SIMULATED data from the same physics model that runs
in the live dashboard (app/simulator.py):

  data/dataset/train.csv          normal + early-failure sequences
  data/dataset/val.csv            (held out, used only for probability calibration)
  data/dataset/test.csv           (held out, used only for reported metrics)
  data/dataset/verification.csv   leak -> repair sequences (closed-loop test)

Split is by SEQUENCE (not by row) so no sequence leaks across splits.
"""
from __future__ import annotations

import os
import sys
import random

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import ZONES, WINDOW
from app.simulator import ZoneSim

SEQ_LEN = 140
N_NORMAL_PER_ZONE = 60
N_FAIL_PER_ZONE = 40
N_VERIFY_PER_ZONE = 12
SEVERITY_LABEL_THRESHOLD = 0.10   # below this a leak is statistically indistinguishable


def _rows(zone_id: str, seq_id: str, sim: ZoneSim, n: int) -> list[dict]:
    out = []
    for _ in range(n):
        r = sim.tick()
        sev = r["leak_severity"]
        leak = sim.leak_active
        # label 1 only once the leak produces measurable deviation; the short
        # onset ramp (leak started, deviation not yet measurable) is excluded
        # from scoring rather than being forced into either class.
        label = 1 if sev >= SEVERITY_LABEL_THRESHOLD else 0
        eval_include = not (leak and sev < SEVERITY_LABEL_THRESHOLD)
        out.append(
            {
                "seq_id": seq_id,
                "zone_id": zone_id,
                "tick": r["sim_tick"],
                "pressure": r["pressure"],
                "moisture": r["moisture"],
                "vibration": r["vibration"],
                "temperature": r["temperature"],
                "flow": r["flow"],
                "severity": sev,
                "leak_active": int(leak),
                "label": label,
                "eval_include": int(eval_include),
            }
        )
    return out


def build_split(rng: random.Random, kind: str) -> pd.DataFrame:
    rows: list[dict] = []
    for zi, z in enumerate(ZONES):
        zone_id = z["id"]
        if kind == "normal":
            seqs = [(f"{kind}-{zone_id}-{i:03d}", None) for i in range(N_NORMAL_PER_ZONE)]
        elif kind == "failure":
            seqs = [(f"{kind}-{zone_id}-{i:03d}", "leak") for i in range(N_FAIL_PER_ZONE)]
        elif kind == "verification":
            seqs = [(f"{kind}-{zone_id}-{i:03d}", "repair") for i in range(N_VERIFY_PER_ZONE)]
        else:
            raise ValueError(kind)

        for seq_id, mode in seqs:
            sim = ZoneSim(zone_id=zone_id, seed=rng.randrange(10**6), ramp_ticks=rng.randint(30, 70))
            if mode == "leak":
                rows.extend(_rows(zone_id, seq_id, sim, 40))     # recorded HEALTHY lead-in
                sim.introduce_leak(magnitude=rng.uniform(0.75, 1.25))
                rows.extend(_rows(zone_id, seq_id, sim, SEQ_LEN - 40))
            elif mode == "repair":
                rows.extend(_rows(zone_id, seq_id, sim, 30))     # healthy
                sim.introduce_leak(magnitude=rng.uniform(0.9, 1.2))
                rows.extend(_rows(zone_id, seq_id, sim, 45))     # failure develops (recorded)
                sim.repair()
                rows.extend(_rows(zone_id, seq_id, sim, SEQ_LEN - 75))  # recovery (recorded)
            else:
                rows.extend(_rows(zone_id, seq_id, sim, SEQ_LEN))
    return pd.DataFrame(rows)


def main() -> None:
    rng = random.Random(20261006)
    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "dataset")
    os.makedirs(out_dir, exist_ok=True)

    # one pool per class, then shuffle sequences and split 60/20/20 by sequence
    normal = build_split(rng, "normal")
    failure = build_split(rng, "failure")
    verification = build_split(rng, "verification")

    def split(df: pd.DataFrame, name: str) -> None:
        seqs = sorted(df["seq_id"].unique())
        rng.shuffle(seqs)
        n = len(seqs)
        groups = {
            "train": seqs[: int(0.6 * n)],
            "val": seqs[int(0.6 * n): int(0.8 * n)],
            "test": seqs[int(0.8 * n):],
        }
        part = df[df["seq_id"].isin(groups[name])].reset_index(drop=True)
        part.to_csv(os.path.join(out_dir, f"{name}.csv"), index=False)
        print(f"{name:9s} rows={len(part):6d} seqs={part['seq_id'].nunique():3d} "
              f"pos={int(part['label'].sum()):5d} ({part['label'].mean()*100:.1f}%)")

    pool = pd.concat([normal, failure], ignore_index=True)
    for name in ("train", "val", "test"):
        split(pool, name)
    verification.to_csv(os.path.join(out_dir, "verification.csv"), index=False)
    print(f"verify    rows={len(verification):6d} seqs={verification['seq_id'].nunique():3d}")
    print(f"window={WINDOW}  ->  written to {out_dir}")


if __name__ == "__main__":
    main()
