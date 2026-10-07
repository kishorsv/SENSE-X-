"""Physics-informed sensor simulator for the SENSE-X prototype.

This is NOT random-number generation. Each channel follows a simple physical
model of a buried water pipe:

  * healthy operation -> stable set-points + white noise + occasional
                         consumer-demand transients + slow diurnal drift
  * hidden leak       -> gradual pressure loss, rising upstream flow,
                         delayed moisture migration, subtle acoustic
                         (vibration) change, small evaporative cooling
  * repair            -> signals relax back towards the learned baseline

The leak is deliberately subtle: at low severity nothing is visually obvious,
which is exactly the "hidden signal" the project is about.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

from .config import (
    BASELINE,
    BIAS_TOL,
    DRY_OUT_TICKS,
    GLITCH_PROB,
    LEAK_RAMP_TICKS,
    NOISE,
    NOISE_SCALE_RANGE,
    PUMP_PROB,
    PUMP_TICKS,
    PUMP_VIBRATION_TOL,
    RAIN_MOISTURE_TOL,
    RAIN_PROB,
    RAIN_TICKS,
    TOLERANCE,
    ZONES,
)


@dataclass
class ZoneSim:
    zone_id: str
    seed: int = 0
    t: int = 0
    leak_active: bool = False
    severity: float = 0.0          # 0..1 hidden leak severity
    moisture: float = 0.0
    temperature: float = 0.0
    demand_ticks: int = 0          # active consumer-demand transient
    demand_amp: float = 0.0
    repair_flag: bool = False
    ramp_ticks: int = LEAK_RAMP_TICKS   # how fast severity ramps (scenario control)
    demand_prob: float = 0.04           # chance of a healthy demand transient / tick
    rain_prob: float = RAIN_PROB        # chance of a healthy rain event / tick
    pump_prob: float = PUMP_PROB        # chance of a healthy pump cycle / tick

    def __post_init__(self) -> None:
        base = BASELINE[self.zone_id]
        self.moisture = base["moisture"]
        self.temperature = base["temperature"]
        self.rng = random.Random(self.seed)
        # per-sensor calibration offset (healthy, sequence/asset specific)
        self.bias = {s: self.rng.uniform(-1, 1) * BIAS_TOL * TOLERANCE[s] for s in TOLERANCE}
        lo, hi = NOISE_SCALE_RANGE
        self.noise_scale = self.rng.uniform(lo, hi)
        self.rain_ticks = 0
        self.rain_amp = 0.0
        self.pump_ticks = 0
        self._leak_magnitude = 1.0
        self._warmup(self.rng.randint(20, 60))

    def _warmup(self, n: int) -> None:
        """Let drift/bias/rain settle so a sequence does not start at t=0 artefacts."""
        for _ in range(n):
            self.tick()

    # ------------------------------------------------------------------
    def introduce_leak(self, magnitude: float = 1.0) -> None:
        self.leak_active = True
        self._leak_magnitude = magnitude

    def repair(self) -> None:
        self.leak_active = False
        self.repair_flag = True

    # ------------------------------------------------------------------
    def tick(self) -> dict:
        self.t += 1
        rng = self.rng
        base = BASELINE[self.zone_id]

        # ---- leak severity ramps slowly (hidden, progressive failure) ----
        if self.leak_active:
            self.severity = min(1.0, self.severity + 1.0 / max(1, self.ramp_ticks))
        else:
            # after repair severity collapses quickly but moisture dries out slower
            self.severity = max(0.0, self.severity - 1.0 / 6.0)
        sev = self.severity
        mag = getattr(self, "_leak_magnitude", 1.0)

        # ---- consumer demand transient (healthy, must NOT be flagged) ----
        if self.demand_ticks > 0:
            self.demand_ticks -= 1
        elif rng.random() < self.demand_prob:         # ~1 event / 25 ticks
            self.demand_ticks = rng.randint(3, 7)
            self.demand_amp = rng.uniform(1.6, 3.0)
        demand = (self.demand_amp * self.demand_ticks / 7.0) if self.demand_ticks else 0.0

        # ---- rain event (healthy): moisture up + cooling, pressure/flow intact ----
        if self.rain_ticks > 0:
            self.rain_ticks -= 1
            shape = math.sin(math.pi * (1 - self.rain_ticks / max(1, self._rain_total)))
            rain_m = self.rain_amp * TOLERANCE["moisture"] * shape
            rain_t = -0.35 * TOLERANCE["temperature"] * shape
        elif rng.random() < self.rain_prob:
            self._rain_total = rng.randint(*RAIN_TICKS)
            self.rain_ticks = self._rain_total
            self.rain_amp = rng.uniform(0.35, RAIN_MOISTURE_TOL)
            rain_m = rain_t = 0.0
        else:
            rain_m = rain_t = 0.0

        # ---- pump cycle (healthy): vibration + pressure transient ----
        if self.pump_ticks > 0:
            self.pump_ticks -= 1
            pshape = math.sin(math.pi * (1 - self.pump_ticks / max(1, self._pump_total)))
            pump_v = PUMP_VIBRATION_TOL * TOLERANCE["vibration"] * pshape
            pump_p = 0.20 * TOLERANCE["pressure"] * pshape
        elif rng.random() < self.pump_prob:
            self._pump_total = rng.randint(*PUMP_TICKS)
            self.pump_ticks = self._pump_total
            pump_v = pump_p = 0.0
        else:
            pump_v = pump_p = 0.0

        # ---- slow diurnal / operational drift (healthy) ----
        drift = math.sin(self.t / 90.0 + self.seed)

        # ---- pressure: fast small loss with the leak, pump holds it partly ----
        pressure = (
            base["pressure"]
            - 0.052 * mag * (min(1.0, sev * 1.25))      # immediate, small drop
            - 0.004 * drift                              # slow operational drift
            - 0.022 * demand                             # demand pulls pressure down
            + pump_p                                     # healthy pump transient
            + self.bias["pressure"]                      # calibration offset
            + rng.gauss(0, NOISE["pressure"] * self.noise_scale)
        )

        # ---- flow: upstream flow rises as water escapes the network ----
        flow = (
            base["flow"]
            + 2.6 * mag * sev
            + 0.15 * drift
            + demand * 0.9
            + self.bias["flow"]
            + rng.gauss(0, NOISE["flow"] * self.noise_scale)
        )

        # ---- moisture: delayed, progressive migration around the pipe ----
        m_target = base["moisture"] + 22.0 * mag * max(0.0, (sev - 0.10) / 0.90)
        if not self.leak_active:
            m_target = base["moisture"]                    # drying out after repair
            self.moisture += (m_target - self.moisture) * (1.0 / DRY_OUT_TICKS)
        else:
            self.moisture += (m_target - self.moisture) * 0.10
        moisture = (
            self.moisture
            + rain_m                                     # healthy rain raises soil moisture
            + self.bias["moisture"]
            + rng.gauss(0, NOISE["moisture"] * self.noise_scale)
        )

        # ---- vibration/acoustic: turbulence at the leak orifice ----
        v_sev = max(0.0, (sev - 0.05) / 0.95)
        vibration = (
            base["vibration"]
            + 0.30 * mag * v_sev
            + pump_v                                     # healthy pump transient
            + self.bias["vibration"]
            + rng.gauss(0, NOISE["vibration"] * self.noise_scale * (1.0 + 2.2 * v_sev))
        )

        # ---- temperature: evaporative / ground cooling near the leak ----
        t_target = base["temperature"] - 1.5 * mag * max(0.0, (sev - 0.20) / 0.80)
        self.temperature += (t_target - self.temperature) * 0.06
        temperature = (
            self.temperature
            + 0.10 * drift
            + rain_t                                     # rain cools the ground slightly
            + self.bias["temperature"]
            + rng.gauss(0, NOISE["temperature"] * self.noise_scale)
        )

        sample = {
            "pressure": pressure,
            "moisture": moisture,
            "vibration": vibration,
            "temperature": temperature,
            "flow": flow,
        }
        # occasional single-sample sensor glitch (healthy instrument artefact)
        if rng.random() < GLITCH_PROB:
            ch = rng.choice(list(sample))
            sample[ch] += rng.choice([-1, 1]) * 1.5 * TOLERANCE[ch]

        return {
            "zone_id": self.zone_id,
            "ts": time.time(),
            "sim_tick": self.t,
            "pressure": round(sample["pressure"], 4),
            "moisture": round(sample["moisture"], 3),
            "vibration": round(sample["vibration"], 4),
            "temperature": round(sample["temperature"], 3),
            "flow": round(sample["flow"], 3),
            "leak_severity": round(sev, 4),
        }


class SensorHub:
    """Owns one ZoneSim per zone and drives the tick loop."""

    def __init__(self, seed: int = 7) -> None:
        self.seed = seed
        self.zones: dict[str, ZoneSim] = {
            z["id"]: ZoneSim(zone_id=z["id"], seed=seed + i * 13)
            for i, z in enumerate(ZONES)
        }

    def tick(self) -> list[dict]:
        return [zs.tick() for zs in self.zones.values()]

    def introduce_leak(self, zone_id: str, magnitude: float = 1.0) -> bool:
        zs = self.zones.get(zone_id)
        if not zs:
            return False
        zs.introduce_leak(magnitude)
        return True

    def repair(self, zone_id: str) -> bool:
        zs = self.zones.get(zone_id)
        if not zs:
            return False
        zs.repair()
        return True

    def reset(self) -> None:
        self.__init__(seed=self.seed)
