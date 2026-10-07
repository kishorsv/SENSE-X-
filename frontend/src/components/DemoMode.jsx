import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useSenseX } from '../state';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * DEMO MODE (spec section 30).
 * Runs NORMAL -> HIDDEN LEAK -> AI DETECTION -> RISK INCREASE -> CRITICAL ALERT
 * -> INSPECTION -> REPAIR -> VERIFICATION -> NORMAL through the *same* API and
 * pipeline the dashboard uses. There is no fake presentation screen.
 */
const STEPS = [
  'NORMAL',
  'HIDDEN LEAK',
  'AI DETECTION',
  'RISK INCREASE',
  'CRITICAL ALERT',
  'INSPECTION',
  'REPAIR',
  'VERIFICATION',
  'BACK TO NORMAL',
];

export default function DemoMode() {
  const { simulate, refresh, ackAlert, inspect, verify, status, alerts } = useSenseX();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [running, setRunning] = useState(false);
  const [step, setStep] = useState(-1);
  const [log, setLog] = useState([]);
  const [err, setErr] = useState(null);
  const [zone, setZone] = useState('zone-b');
  const abortRef = useRef(false);

  const say = (m) => setLog((l) => [...l, `${new Date().toLocaleTimeString()} · ${m}`]);

  const waitFor = async (label, pred, timeoutS = 90) => {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutS * 1000) {
      if (abortRef.current) throw new Error('aborted');
      const s = await refresh();
      if (s && pred(s)) return s;
      await sleep(1500);
    }
    throw new Error(`Timed out waiting for: ${label}`);
  };

  const run = async () => {
    if (running) return;
    setRunning(true); setErr(null); setLog([]); setStep(0); setOpen(true);
    abortRef.current = false;
    try {
      // 1 — healthy infrastructure
      await simulate('/api/simulation/reset', {});
      await simulate('/api/simulation/start', {});
      say('Simulation started — all zones inside the healthy envelope');
      await waitFor('sensor window', (s) => s.simulation.tick >= 16, 60);
      const normal = await waitFor('NORMAL baseline', (s) => s.kpi.bands.NORMAL === s.kpi.total_zones, 30);
      say(`Baseline risk ${Math.max(...normal.zones.map((z) => z.risk_score)).toFixed(0)}/100 — NORMAL`);

      // 2 — hidden leak, nothing visible on the surface
      setStep(1);
      await simulate('/api/simulation/inject-anomaly',
        { zone_id: zone, mode: 'hidden_leak', magnitude: 1.0 });
      say(`Hidden leak introduced in ${zone} — no visible damage anywhere`);

      // 3 — the AI flags the coherent multi-channel deviation
      setStep(2);
      await waitFor('AI detection', (s) => {
        const z = s.zones.find((x) => x.id === zone);
        return z && (z.status === 'WATCH' || z.status === 'WARNING' || z.status === 'CRITICAL');
      }, 90);
      const det = status?.zones?.find((z) => z.id === zone);
      say(`AI detected an anomaly — risk ${det?.risk_score?.toFixed(0) ?? '—'}/100 (WATCH+), evidence recorded`);

      // 4 — risk keeps climbing
      setStep(3);
      await waitFor('WARNING band', (s) => {
        const z = s.zones.find((x) => x.id === zone);
        return z && z.risk_score >= 61;
      }, 90);
      say('Risk crossed 61 — WARNING alert created automatically');

      // 5 — critical early warning
      setStep(4);
      const crit = await waitFor('CRITICAL band', (s) => {
        const z = s.zones.find((x) => x.id === zone);
        return z && z.risk_score >= 81;
      }, 120);
      const cz = crit.zones.find((z) => z.id === zone);
      say(`CRITICAL EARLY WARNING — ${zone} risk ${cz.risk_score.toFixed(0)}/100, `
        + `failure probability ${cz.failure_probability.toFixed(0)}%`);
      const openAlert = (alerts || []).find((a) => a.zone_id === zone && a.status === 'ACTIVE')
        || (crit.alerts || []).find((a) => a.zone_id === zone && a.status === 'ACTIVE');
      if (openAlert) {
        await ackAlert(openAlert.id);
        say(`Alert #${openAlert.id} acknowledged — audit event recorded`);
      }

      // 6 — inspection dispatched
      setStep(5);
      await inspect({ zone_id: zone, status: 'IN_PROGRESS', notes: 'Demo crew dispatched to the flagged segment' });
      say('Inspection started on the flagged pipe segment');

      // 7 — repair
      setStep(6);
      await simulate('/api/simulation/repair', { zone_id: zone });
      await inspect({ zone_id: zone, status: 'COMPLETED', notes: 'Joint band replaced during the demo' });
      say('Failure removed (repair) and inspection marked complete');

      // 8 — verification on fresh readings
      setStep(7);
      say('Running verification — collecting fresh post-repair readings…');
      const v = await verify({ zone_id: zone, warmup_ticks: 45 });
      say(`Before ${Number(v.before.risk_score).toFixed(0)} → after ${Number(v.after.risk_score).toFixed(0)} `
        + `(${Number(v.risk_reduction).toFixed(0)} points down) — ${v.result}`);

      // 9 — back to normal
      setStep(8);
      const final = await waitFor('NORMAL', (s) => s.kpi.bands.CRITICAL === 0 && s.kpi.bands.WARNING === 0, 60);
      say(`All zones ${final.kpi.bands.NORMAL}/${final.kpi.total_zones} NORMAL — failure identified before visible emergency`);
      setStep(STEPS.length);
    } catch (e) {
      if (String(e.message) === 'aborted') {
        say('Demo stopped by operator');
      } else {
        setErr(String(e.message || e));
        say(`Demo halted: ${e.message}`);
      }
    } finally {
      setRunning(false);
    }
  };

  const stop = () => { abortRef.current = true; };

  return (
    <div style={{ position: 'relative' }}>
      <button
        className={`btn small ${running ? 'danger' : 'primary'}`}
        onClick={() => (running ? stop() : setOpen((o) => !o))}
        aria-expanded={open}
        aria-label={running ? 'Stop the demo sequence' : 'Open demo mode controls'}
        title="Scripted end-to-end demo through the real pipeline"
      >
        {running ? '■ STOP DEMO' : '▶ DEMO MODE'}
      </button>

      {open && (
        <div className="demo-panel" style={{
          position: 'absolute', top: 'calc(100% + 8px)', right: 0,
          width: 'min(94vw, 460px)', zIndex: 60, background: 'var(--panel)',
        }} role="region" aria-label="Demo mode">
          <div className="row spread">
            <div>
              <div className="small strong" style={{ letterSpacing: 1.2 }}>DEMO SEQUENCE</div>
              <div className="hint">Same real pipeline: sensor → database → AI → risk → alert → inspection → verification</div>
            </div>
            <button className="btn small ghost" onClick={() => setOpen(false)} aria-label="Close demo panel">✕</button>
          </div>

          <div className="row wrap" style={{ marginTop: 10, gap: 8 }}>
            <select
              className="btn small"
              value={zone}
              onChange={(e) => setZone(e.target.value)}
              aria-label="Target zone for the demo"
              disabled={running}
            >
              {(status?.zones || []).map((z) => (
                <option key={z.id} value={z.id}>{z.name}</option>
              ))}
            </select>
            {!running ? (
              <button className="btn small primary" onClick={run}>▶ Run demo</button>
            ) : (
              <button className="btn small danger" onClick={stop}>■ Stop</button>
            )}
          </div>

          <div className="demo-steps" aria-live="polite">
            {STEPS.map((s, i) => (
              <span
                key={s}
                className={`demo-step ${step > i ? 'done' : ''} ${step === i ? 'active' : ''}`}
              >
                {i + 1}. {s}
              </span>
            ))}
          </div>

          {err && <div className="err" style={{ marginTop: 8 }}>{err}</div>}

          <div style={{
            marginTop: 10, maxHeight: 170, overflowY: 'auto',
            fontFamily: 'var(--mono)', fontSize: 11, color: 'var(--muted)',
          }}>
            {log.length === 0 && <div className="hint">Run the demo to see each stage reported live.</div>}
            {log.map((l, i) => <div key={i}>{l}</div>)}
          </div>

          {step >= STEPS.length && (
            <div className="row" style={{ marginTop: 10, gap: 8 }}>
              <button className="btn small" onClick={() => nav('/verify')}>View before / after</button>
              <button className="btn small ghost" onClick={() => nav('/analysis')}>Open AI evidence</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
