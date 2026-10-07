import React, { useState } from 'react';
import { useSenseX } from '../state';

/**
 * LIVE FAILURE SIMULATOR controls (spec section 10).
 * Every button calls a spec endpoint: /api/simulation/start|stop|inject-anomaly|reset.
 */
export default function SimControls({ compact }) {
  const { status, simulate, action, clearNotice } = useSenseX();
  const [busy, setBusy] = useState(null);
  const [zone, setZone] = useState('zone-b');
  const [err, setErr] = useState(null);
  const sim = status?.simulation || {};
  const zones = status?.zones || [];

  const run = async (name, fn) => {
    setBusy(name);
    setErr(null);
    clearNotice?.();
    try {
      await fn();
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(null);
    }
  };

  const inject = (mode, magnitude = 1.0) => run(mode, () => simulate(
    '/api/simulation/inject-anomaly',
    { zone_id: zone, mode, magnitude },
  ));

  return (
    <div className="row wrap" style={{ gap: 8 }}>
      <select
        className="btn small"
        value={zone}
        onChange={(e) => setZone(e.target.value)}
        style={{ padding: '6px 8px' }}
        aria-label="Select zone for the simulator controls"
      >
        {zones.map((z) => (
          <option key={z.id} value={z.id}>{z.name}</option>
        ))}
      </select>

      {!sim.running ? (
        <button className="btn small primary" disabled={!!busy}
                onClick={() => run('start', () => simulate('/api/simulation/start', {}))}>
          ▶ Start simulation
        </button>
      ) : (
        <button className="btn small" disabled={!!busy}
                onClick={() => run('stop', () => simulate('/api/simulation/stop', {}))}>
          ⏸ Stop
        </button>
      )}

      <button
        className="btn small ghost"
        disabled={!!busy}
        title="Return the selected zone to healthy operation"
        onClick={() => inject('normal')}
      >
        Normal mode
      </button>

      <button
        className="btn small danger"
        disabled={!!busy}
        title="Introduce a small, visually invisible leak"
        onClick={() => inject('hidden_leak', 1.0)}
      >
        ✥ Hidden leak
      </button>

      <button
        className="btn small danger"
        disabled={!!busy}
        title="Ramp the existing failure much faster"
        onClick={() => inject('escalate', 1.4)}
      >
        ⚡ Escalate
      </button>

      <button
        className="btn small ok"
        disabled={!!busy}
        title="Repair the asset and let the system collect post-repair readings"
        onClick={() => run('repair', () => simulate('/api/simulation/repair', { zone_id: zone }))}
      >
        ✓ Repair
      </button>

      <button className="btn small ghost" disabled={!!busy}
              onClick={() => run('reset', () => action({ action: 'reset' }))}>
        ↺ Reset
      </button>

      {err ? <span className="err">{err}</span> : null}
      {!compact && (
        <span className="hint" style={{ maxWidth: 320 }}>
          1 tick = 1 simulated minute, 1 s wall clock.
        </span>
      )}
    </div>
  );
}
