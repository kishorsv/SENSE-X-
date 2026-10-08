# SENSE-X — AI for Detecting Invisible Infrastructure Failures Before They Become Visible Emergencies

**Vertical prototype: hidden water-pipe leak → sensor signals → AI anomaly detection → early failure risk →
explainable warning → inspection recommendation → verification.**

> Most systems tell us when infrastructure has **failed**.
> SENSE-X identifies the **hidden signature that appears BEFORE the failure becomes visible.**

```
VISIBLE FAILURE  →  TOO LATE

HIDDEN SIGNAL  →  AI DETECTION  →  EARLY WARNING  →  PREVENTIVE ACTION  →  FAILURE AVOIDED
```

---
## 🚀 Live Demo

🔗 **[SENSE-X — Early Command Center](https://sense-x-t4ok.onrender.com/)**


## 1. What this prototype actually does

A buried water main develops a small leak. Nothing is visible on the surface: no puddle, no burst, no
wet wall. But five independent sensors start moving **together** in a way that healthy networks never do —
pressure sags, upstream flow rises, acoustic vibration changes, soil moisture climbs, ground temperature
dips slightly.

SENSE-X learns what *healthy* looks like from normal-condition data only, then flags the coherent
multi-channel deviation, converts it into a 0–100 **Early Failure Risk Score**, explains *why*, recommends
*where to inspect*, and after repair **verifies** that the risk really came down using fresh readings.

Closed loop: **DETECT → PREDICT → ACT → VERIFY.**

---

## 2. Quick start

```bash
# 1) backend virtualenv + deps
python -m venv .venv
.venv/Scripts/pip install numpy pandas scikit-learn fastapi "uvicorn[standard]"   # (bash: .venv/bin/pip ...)

# 2) generate the prototype simulation dataset + train + evaluate (writes data/model/metrics.json)
cd backend
../.venv/Scripts/python generate_dataset.py
../.venv/Scripts/python train.py

# 3) controlled experiments (writes data/experiments.json)
../.venv/Scripts/python run_experiments.py

# 4) API  (http://localhost:8000  — also serves frontend/dist if built)
../.venv/Scripts/python -m uvicorn app.main:app --port 8000

# 5) UI (separate terminal)
cd ../frontend && npm install && npm run dev     # http://localhost:5173
```

Single-port demo mode: `cd frontend && npm run build`, restart uvicorn, open `http://localhost:8000`.

Helper scripts (all use the same pipeline as the dashboard):

| script | purpose |
|---|---|
| `backend/generate_dataset.py` | build the simulated normal / early-failure / verification sequences |
| `backend/train.py` | train + evaluate, write `data/model/metrics.json` |
| `backend/run_experiments.py` | 3 controlled scenarios → `data/experiments.json` |
| `backend/smoke_test.py` | in-process NORMAL → leak → repair trace |
| `backend/verify_api_demo.py` | drives the full judge sequence over HTTP and asserts results |

---

## 3. System flow

```
SENSOR / SIMULATED DATA → DATA COLLECTION → DATA CLEANING → FEATURE EXTRACTION
   → AI ANOMALY DETECTION → FAILURE PROBABILITY → RISK CLASSIFICATION
   → EARLY WARNING → RECOMMENDED ACTION → INSPECTION / RESOLUTION → VERIFICATION
```

**Architecture**

```
Sensors / Simulation ──► Collection API (POST /sensor-data) ──► Processing & Feature Extraction
        │                                                            │
        │                                            ┌───────────────┴───────────────┐
        │                                            ▼                               ▼
        │                              IsolationForest (healthy-only)     RandomForest + isotonic calib.
        │                                            └───────────────┬───────────────┘
        │                                                            ▼
        │                                        Risk Engine ──► Prediction Engine ──► Recommendation Engine
        │                                                            │
        ▼                                                            ▼
   SQLite (zones, readings, predictions, events, inspections, verifications, signatures)
                                    │
                                    ▼
                Real-Time Dashboard (WebSocket + REST) ──► Inspection ──► Verification ──► Updated state
```

The simulator is **one interchangeable sensor source**. `POST /sensor-data` accepts real readings
(ESP32, OPC-UA, MQTT bridge…) and runs them through the identical pipeline — no rebuild required.

---

## 4. Sensor simulation (not random numbers)

`backend/app/simulator.py` models a buried pipe per zone:

| condition | modelled behaviour |
|---|---|
| **Healthy** | stable set-points, white noise, slow diurnal drift, per-sensor calibration bias, **consumer-demand transients**, **rain events** (moisture ↑ + cooling, pressure/flow untouched), **pump cycles** (vibration/pressure transient), occasional single-sample sensor glitch |
| **Hidden leak** | gradual pressure loss (fast, small), upstream flow ↑, **delayed** moisture migration, subtle acoustic/vibration rise, small evaporative cooling — ramped over ~45 simulated minutes |
| **Repair** | severity collapses fast, moisture dries out slowly over ~18 minutes |

Healthy confounders are deliberately included so the model **cannot** win by latching onto a single
channel: rain moves moisture alone, pump cycles move vibration alone. Only a real leak produces
**coherent multi-channel deviation** — which is exactly what the model learns.

1 tick = 1 simulated minute, compressed to 1 second of wall clock in the live demo (labelled in the UI as
**TIME-COMPRESSED SIMULATION**).

---

## 5. AI / ML engine

* **Phase 1 — baseline**: robust median / MAD per zone learned from healthy training data.
* **Phase 2 — compare**: rolling window of 15 samples → 33 features (per sensor: last, mean, std, slope,
  delta, deviation-from-baseline, plus three physical interactions: `pressure_down_flow_up`,
  `moisture_pressure_gap`, `acoustic_moisture`).
* **Phase 3 — detect**:
  * `IsolationForest` trained **only on healthy data** → deviation-from-history score (unsupervised).
  * `RandomForest` trained on labelled normal vs early-failure → failure probability,
    **isotonic-calibrated on a held-out validation split**.
* An alarm requires the probability to stay above threshold for 3 consecutive samples (sustained), so a
  single noisy spike cannot raise a warning.

### Measured performance — held-out TEST split

*Dataset: **Prototype simulation dataset** (physics-based simulation), split by sequence
(60/20/20) so no sequence leaks across train/val/test. train 33,600 rows · val 11,200 · test 11,200
(7,080 healthy / 2,865 failure windows).*

| metric | value |
|---|---|
| Accuracy | **99.42 %** |
| Precision | **99.68 %** |
| Recall | **98.29 %** |
| F1 | 98.98 % |
| False-positive rate | **0.127 %** (9 of 7,080 healthy windows) |
| ROC-AUC / PR-AUC | 0.9989 / 0.9979 |
| Anomaly detection rate (event level) | **30 / 30 failure sequences (100 %)** |
| False-alarm sequences | **0 / 50 healthy sequences** |
| Avg. detection time | **6.1 simulated min** after leak introduction (median 5) |
|  | 1.63 sim-min after the deviation became measurable |
| Verification time | **48 / 48 repairs verified**, mean **23.4 simulated min** after repair |

**Recall by how developed the leak is** (honest early-warning view — early detection is harder):

| leak severity | windows | recall | mean predicted failure probability |
|---|---|---|---|
| 0.10 – 0.25 (just becoming measurable) | 223 | **78.5 %** | 80.1 % |
| 0.25 – 0.50 | 374 | **99.7 %** | 99.7 % |
| 0.50 – 1.00 (fully developed) | 739 | **100 %** | 100 % |

Live UI copy of these numbers: **AI Analysis / Evidence** page (`GET /metrics`).

---

## 6. Early Failure Risk Score (0–100)

```
risk = 0.30 · calibrated failure probability
     + 0.15 · IsolationForest deviation from healthy history
     + 0.35 · multi-signal physical deviation composite   (pressure·moisture·vibration·temperature·flow)
     + 0.20 · persistence / progression of the deviation
```

Bands: **0–30 NORMAL · 31–60 WATCH · 61–80 WARNING · 81–100 CRITICAL.**
Weights live in `backend/app/config.py` — fixed configuration, never per-scenario. The score moves only
because signals, model output and persistence move.

**Every displayed result comes from live sensor data or the labelled simulation dataset. No metric in
this README is hand-written — all are produced by `train.py` and `run_experiments.py`.**

---

## 7. Controlled experiments (§18)

Run: `cd backend && ../.venv/Scripts/python run_experiments.py` → `data/experiments.json`.

| Scenario | Expected | AI Result | Risk Score | Detection Time |
|---|---|---|---|---|
| TEST 1 — Normal infrastructure (120 sim-min incl. rain, pump, demand, bias) | No warning | **NO WARNING** | 4.0 | n/a |
| TEST 2 — Small hidden failure (0.55× leak, no visible damage) | Early anomaly detected | **ANOMALY DETECTED** | 49.4 | **17 simulated minutes** after leak introduction |
| TEST 3 — Increasing failure signal | Warning / Critical status | **BAND = CRITICAL** | 80.7 | escalation recorded band-by-band |
| TEST 3b — Repair + verification | Risk back to NORMAL | **RESOLUTION VERIFIED** | 2.1 (from 80.7) | 45 sim-min of post-repair readings |

Live HTTP run of the full judge sequence (`verify_api_demo.py`, most recent):

```
normal: risk 0.9 NORMAL → t+12s WATCH 45.5 → t+24s WARNING 60.6 → t+39s CRITICAL 82.1
evidence: Vibration Strong · Moisture Strong · Pressure Moderate · Flow Moderate · Temperature Normal
confidence 87 % · isolation 100 · historical pattern = "developing leak signature" (84 % similarity)
recommendation: [HIGH] Inspect underground pipe section in ZONE B …
verification: 85.4 CRITICAL → 8.9 NORMAL → RESOLUTION VERIFIED
```

---

## 8. API

| method | endpoint | purpose |
|---|---|---|
| POST | `/sensor-data` | ingest real or simulated readings (single or batch) → scored immediately |
| POST | `/simulate` | `start` · `stop` · `introduce_failure` · `repair` · `reset` · `tick` |
| GET | `/current-status` | full dashboard state (KPIs, zones, evidence, anomalies, actions) |
| GET | `/infrastructure-zones` | zone detail incl. risk series, evidence, event history |
| GET | `/risk-score` | score, component breakdown, history (weights exposed) |
| GET | `/anomalies` | anomaly events with evidence + recommendation |
| GET | `/prediction` | trajectory + observed timeline + projection note |
| POST | `/inspection` | start / complete / dismiss an inspection |
| POST | `/verification` | collect fresh post-repair readings → before/after verdict |
| GET | `/metrics` · `/experiments` · `/readings` · `/inspections` · `/verifications` | reporting |
| WS | `/ws` | real-time state push (REST polling is the fallback) |

---

## 9. Frontend pages (6, no auth/profile/settings filler)

1. **Command Center** — zones monitored, status split, active warnings, highest-risk location, max
   failure probability, live map, risk trend, AI evidence, latest signals, recent anomalies, actions.
2. **Infrastructure Zone View** — functional clickable map + per-zone readings, risk, failure
   probability, anomaly, recommended inspection, timeline, event history.
3. **Live Sensor Monitoring** — streaming sensor time series, risk-over-time, raw readings, all zones.
4. **AI Analysis / Evidence** — pipeline, live evidence, risk-score breakdown, historical pattern,
   model drivers, measured metrics.
5. **Early Warning Details** — answers *what is changing / why / how likely / what to inspect*, with the
   predictive timeline of observed state transitions.
6. **Inspection & Verification** — inspection log and **BEFORE (94) → AFTER (0.8) RESOLUTION VERIFIED**.

Demo controls live in the header: `Start Simulation` · `Introduce Hidden Failure` · `Repair` · `Reset`.

---

## 10. Judge demonstration script (§23)

| step | action | expected on screen |
|---|---|---|
| 1 | Show normal infrastructure | all zones **NORMAL**, risk 0–5, "no zone outside healthy envelope" |
| 2 | **▶ Start Simulation** | live charts streaming, `SIMULATION RUNNING` |
| 3 | **✥ Introduce Hidden Failure** (ZONE B) | *no visible damage anywhere* |
| 4 | watch signals | pressure/flow/vibration/moisture drift together |
| 5–7 | AI reacts | `NORMAL → WATCH (~8 ticks) → WARNING (~19) → CRITICAL (~25)` |
| 8 | open **AI Analysis / Evidence** | per-signal anomaly bars, drivers, historical match |
| 9 | read recommendation | `[HIGH] Inspect underground pipe section in ZONE B …` |
| 10 | **✓ Repair** | leak removed |
| 11 | **Run verification** | collects 45 fresh readings through the full pipeline |
| 12 | result | `94 → 0.8  RESOLUTION VERIFIED`, all zones NORMAL |

Final message: **FAILURE IDENTIFIED BEFORE VISIBLE EMERGENCY.**

---

## 11. Database

SQLite (`data/sensex.db`), schema portable to PostgreSQL/Supabase:

`zones` · `readings` · `predictions` (features, risk, evidence, recommendation per tick) · `events`
(detect → recommend → inspect → verify, with peak risk and signature) · `inspections` · `verifications`
(before/after) · `signatures` (historical failure signatures for pattern matching).

---

## 12. Honest limitations (§26)

* All data is **prototype simulation data** — clearly labelled everywhere in the UI and metrics.
  The numbers demonstrate that the pipeline behaves as claimed on unseen simulated data; they are **not**
  a claim of production accuracy.
* SENSE-X does **not** claim "fails in exactly 3 days". The projection shown is an explicitly labelled
  *linear trend extrapolation of observed risk*, not a trained time-to-failure model.
* No image/video model is used — detection comes from time-series signals, not visible damage.
* Hardware (ESP32 + pressure/moisture/vibration sensors) is **optional**: the software sensor layer is
  designed to be replaced by real hardware through `POST /sensor-data` without rebuilding anything.

---

## 13. Future expansion (not built — architecture is reusable)

| phase | domain | shared building blocks |
|---|---|---|
| 1 ✔ | hidden water leakage | baseline → anomaly → risk → explain → act → verify |
| 2 | structural health monitoring | vibration/strain channels |
| 3 | electrical infrastructure anomaly detection | current/thermal signatures |
| 4 | industrial machine failure prediction | motor/acoustic signatures |
| 5 | multi-infrastructure early-warning network | same API, zones become cross-domain assets |

---

## 14. Project structure

```
backend/
  app/
    config.py      # sensor tolerances, risk weights, bands — all exposed
    simulator.py   # physics-based normal / leak / repair sensor model
    features.py    # shared window feature extraction (live + offline identical)
    ml.py          # baseline, IsolationForest, RandomForest, isotonic calibration, evaluation
    risk.py        # risk score, evidence, historical pattern, recommendation, trajectory
    pipeline.py    # readings → features → ML → risk → decision
    db.py          # schema + persistence
    main.py        # FastAPI: REST, WebSocket, live tick loop
  generate_dataset.py · train.py · run_experiments.py
  smoke_test.py · verify_api_demo.py
frontend/
  src/pages/       # Command Center, Zones, ZoneDetail, Monitor, Analysis, Warnings, Verification
  src/components/  # ZoneMap, Evidence, SimControls, ui
data/
  dataset/  model/  experiments.json  sensex.db
```
