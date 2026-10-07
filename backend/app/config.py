"""SENSE-X configuration: sensor model, tolerances, risk weights.

All weights below are exposed (not hidden magic) so anyone can see exactly how
the Early Failure Risk Score is assembled from multiple independent signals.
"""
from __future__ import annotations

SENSORS = ["pressure", "moisture", "vibration", "temperature", "flow"]

SENSOR_META = {
    "pressure": {"label": "Pressure", "unit": "bar", "kind": "process"},
    "moisture": {"label": "Moisture", "unit": "%", "kind": "environment"},
    "vibration": {"label": "Vibration / Acoustic", "unit": "mm/s", "kind": "acoustic"},
    "temperature": {"label": "Temperature", "unit": "°C", "kind": "environment"},
    "flow": {"label": "Flow", "unit": "L/min", "kind": "process"},
}

# ---------------------------------------------------------------------------
# Zones
# ---------------------------------------------------------------------------
ZONES = [
    {"id": "zone-a", "name": "ZONE A", "asset": "North Trunk Main", "location": "Intake → Pump House",
     "zone_code": "ZA", "infra_type": "water_main", "latitude": 40.7128, "longitude": -74.0060},
    {"id": "zone-b", "name": "ZONE B", "asset": "Central Distribution Line", "location": "Market St. → Reservoir Rd.",
     "zone_code": "ZB", "infra_type": "water_main", "latitude": 40.7158, "longitude": -74.0020},
    {"id": "zone-c", "name": "ZONE C", "asset": "South Trunk Main", "location": "Reservoir Rd. → Tower 3",
     "zone_code": "ZC", "infra_type": "water_main", "latitude": 40.7188, "longitude": -73.9980},
    {"id": "zone-d", "name": "ZONE D", "asset": "Industrial Feeder", "location": "Tower 3 → Factory Gate",
     "zone_code": "ZD", "infra_type": "water_main", "latitude": 40.7218, "longitude": -73.9940},
]

# Nominal healthy operating point of each zone (learned baseline of the asset).
BASELINE = {
    "zone-a": {"pressure": 3.52, "moisture": 17.6, "vibration": 0.31, "temperature": 22.4, "flow": 12.1},
    "zone-b": {"pressure": 3.46, "moisture": 18.4, "vibration": 0.34, "temperature": 22.9, "flow": 11.6},
    "zone-c": {"pressure": 3.39, "moisture": 19.1, "vibration": 0.29, "temperature": 23.3, "flow": 10.8},
    "zone-d": {"pressure": 3.61, "moisture": 16.9, "vibration": 0.37, "temperature": 22.1, "flow": 13.4},
}

# Physical deviation from baseline that is *practically significant* for that
# channel. Used to convert a raw deviation into a 0-100 sub-score, so a normal
# noise wiggle stays near 0 while a real physical change climbs towards 100.
# These are engineering tolerances, not data-derived - stated openly.
TOLERANCE = {
    "pressure": 0.055,     # bar   (~1.5% of set-point; small leak signature)
    "moisture": 6.0,       # %     (soil/pipe-band moisture migration)
    "vibration": 0.11,     # mm/s  (acoustic turbulence at leak orifice)
    "temperature": 1.1,    # °C    (evaporative/ground cooling near leak)
    "flow": 2.2,           # L/min (unbilled water leaving the network)
}

# White-noise sigma of each channel in healthy operation (simulation + sensor noise)
NOISE = {
    "pressure": 0.006,
    "moisture": 0.18,
    "vibration": 0.015,
    "temperature": 0.05,
    "flow": 0.12,
}

# Relative contribution of each channel inside the "multi-signal" composite.
SIGNAL_WEIGHTS = {
    "pressure": 0.24,
    "moisture": 0.26,
    "vibration": 0.22,
    "temperature": 0.12,
    "flow": 0.16,
}

# ---------------------------------------------------------------------------
# Early Failure Risk Score = weighted blend of four independent evidence groups
# ---------------------------------------------------------------------------
RISK_WEIGHTS = {
    "model": 0.30,        # supervised failure probability (RandomForest, calibrated)
    "isolation": 0.15,    # unsupervised IsolationForest deviation-from-normal
    "signals": 0.35,      # multi-signal physical deviation composite
    "persistence": 0.20,  # how long + how consistently the deviation persists
}

BANDS = [
    (0, 30, "NORMAL"),
    (31, 60, "WATCH"),
    (61, 80, "WARNING"),
    (81, 100, "CRITICAL"),
]

# ---------------------------------------------------------------------------
# Alert policy (spec §7) - a WARNING alert at >= 61, a CRITICAL alert at >= 81
# ---------------------------------------------------------------------------
ALERT_WARNING_RISK = 61
ALERT_CRITICAL_RISK = 81
WATCH_RISK = 31            # an anomaly event opens at >= 31

# ---------------------------------------------------------------------------
# Data retention / history ranges (spec §23-24)
# ---------------------------------------------------------------------------
RETENTION_DAYS = 7
RETENTION_MAX_READINGS_PER_ZONE = 5000
HISTORY_RANGES = {
    "5m": 300,
    "1h": 3600,
    "24h": 86400,
    "7d": 604800,
}
DEFAULT_RANGE = "5m"
MAX_POINTS_PER_RANGE = 300

# Rate limit for POST /api/ai/analyze (requests per minute, per client)
AI_RATE_LIMIT_PER_MIN = 60
AI_ANALYSIS_TIMEOUT_S = 10


def band_for(score: float) -> str:
    if score <= 30:
        return "NORMAL"
    if score <= 60:
        return "WATCH"
    if score <= 80:
        return "WARNING"
    return "CRITICAL"


# Healthy-operation confounders (must NOT trigger a warning):
#   rain   -> soil moisture + evaporative cooling, but pressure/flow untouched
#   pump   -> vibration + pressure transient
#   glitch -> single-sample sensor spike
#   bias   -> slow per-sensor calibration offset
# A hidden leak is distinguished by COHERENT multi-channel deviation, not by
# any single channel moving - that is what the model has to learn.
RAIN_PROB = 0.014
RAIN_TICKS = (7, 18)
RAIN_MOISTURE_TOL = 0.70     # fraction of moisture tolerance
PUMP_PROB = 0.02
PUMP_TICKS = (3, 6)
PUMP_VIBRATION_TOL = 0.55
GLITCH_PROB = 0.004
BIAS_TOL = 0.15              # per-sensor calibration offset as fraction of tolerance
NOISE_SCALE_RANGE = (0.8, 1.6)

# Rolling feature window (number of samples used to build one feature vector)
WINDOW = 15
# A detection must hold this many consecutive samples before it is "sustained"
SUSTAINED_TICKS = 3

# Simulation timing: 1 tick = 1 simulated minute, compressed to 1 second of
# wall-clock during the live demo (explicitly labelled in the UI).
TICK_SECONDS = 1.0
SIM_MINUTES_PER_TICK = 1
LEAK_RAMP_TICKS = 45       # severity 0 -> 1 over 45 ticks (slow hidden failure)
DRY_OUT_TICKS = 18         # how fast moisture recovers after repair
