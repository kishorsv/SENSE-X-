import React, { useEffect, useState } from 'react';
import { useSenseX } from '../state';
import { get } from '../api';
import { StatusBadge, bandColor, fmtTime, RiskBar, RiskValue, Kpi } from '../components/ui';

const LOOP = ['DETECT', 'PREDICT', 'ACT', 'VERIFY'];

/** Inspection & Verification — closes the loop with a before/after comparison. */
export default function Verification() {
  const { status, verify, inspect, refresh, refreshKey } = useSenseX();
  const [events, setEvents] = useState([]);
  const [inspections, setInspections] = useState([]);
  const [verifications, setVerifications] = useState([]);
  const [selected, setSelected] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [err, setErr] = useState(null);

  const load = async () => {
    try {
      const [a, i, v] = await Promise.all([get('/anomalies?limit=20'), get('/inspections'), get('/verifications')]);
      setEvents(a.anomalies || []);
      setInspections(i.inspections || []);
      setVerifications(v.verifications || []);
      setSelected((cur) => cur || (a.anomalies || []).find((e) => e.status !== 'VERIFIED') || (a.anomalies || [])[0] || null);
    } catch { /* backend may be restarting */ }
  };

  // reload on realtime events (alert / inspection / verification) instead of polling
  useEffect(() => { load(); }, [refreshKey]);

  if (!status) return <div className="empty">Connecting…</div>;
  const zones = status.zones;
  const ev = selected ? events.find((x) => x.id === selected.id) || selected : null;
  const zone = ev ? zones.find((z) => z.id === ev.zone_id) : null;
  const leakActive = zone ? (status.simulation.leak_zones || []).includes(zone.id) : false;

  const runVerify = async () => {
    if (!ev) return;
    setBusy(true); setErr(null); setResult(null);
    try {
      const r = await verify({ event_id: ev.id, zone_id: ev.zone_id, warmup_ticks: 45 });
      setResult(r);
      await load();
      await refresh();
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const runInspect = async (st) => {
    if (!ev) return;
    setBusy(true);
    try {
      await inspect({ event_id: ev.id, zone_id: ev.zone_id, status: st });
      await load();
    } catch (e) { setErr(String(e.message || e)); } finally { setBusy(false); }
  };

  const latestVer = verifications[0];
  const before = result?.before || (latestVer && latestVer.event_id === ev?.id ? latestVer : null);
  const after = result?.after || (latestVer && latestVer.event_id === ev?.id ? latestVer : null);

  return (
    <>
      <div className="row spread wrap">
        <div>
          <div className="title-lg">Inspection & Verification</div>
          <div className="subtitle">DETECT → PREDICT → ACT → VERIFY — prove the fix with new sensor data</div>
        </div>
        <div className="row wrap">
          {LOOP.map((s, i) => (
            <React.Fragment key={s}>
              <span className="chip">{i + 1}. {s}</span>
              {i < LOOP.length - 1 && <span className="dim">→</span>}
            </React.Fragment>
          ))}
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">⚠</span> Events awaiting inspection</h3>
          {events.length === 0 && <div className="empty">No events — run the simulation and introduce a hidden failure.</div>}
          <table className="t">
            <thead><tr><th>Event</th><th>Zone</th><th>Status</th><th>Peak</th></tr></thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id} className="click" onClick={() => { setSelected(e); setResult(null); setErr(null); }}>
                  <td><b>#{e.id}</b> {e.title}<div className="small dim">{fmtTime(e.started_at)}</div></td>
                  <td>{zones.find((z) => z.id === e.zone_id)?.name}</td>
                  <td><StatusBadge band={e.status === 'VERIFIED' ? 'VERIFIED' : e.band} /></td>
                  <td className="mono">{Number(e.peak_risk).toFixed(0)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="divider" />
          <h3><span className="accent">✓</span> Inspection log</h3>
          {inspections.length === 0 && <div className="empty">No inspections recorded.</div>}
          <table className="t">
            <thead><tr><th>Zone</th><th>Status</th><th>Created</th></tr></thead>
            <tbody>
              {inspections.slice(0, 8).map((i) => (
                <tr key={i.id}>
                  <td>{zones.find((z) => z.id === i.zone_id)?.name}<div className="small dim">{i.notes}</div></td>
                  <td><span className="chip">{i.status}</span></td>
                  <td className="mono muted">{fmtTime(i.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="stack">
          {ev ? (
            <>
              <div className={`callout ${ev.band === 'CRITICAL' ? 'crit' : ev.band === 'WARNING' ? 'warn' : ''}`}>
                <div className="row spread">
                  <h4 style={{ margin: 0 }}>EVENT #{ev.id} — {zone?.name}</h4>
                  <StatusBadge band={ev.status === 'VERIFIED' ? 'VERIFIED' : ev.band} />
                </div>
                <p style={{ fontWeight: 600 }}>{ev.title}</p>
                <div className="kv">Recommended action: <b>{ev.recommendation?.action}</b></div>
                <div className="kv">Priority: <b>{ev.recommendation?.priority}</b></div>
                <div className="kv">Leak currently active in simulator: <b>{leakActive ? 'YES' : 'NO'}</b></div>
                <div className="row wrap" style={{ marginTop: 10 }}>
                  <button className="btn small" disabled={busy} onClick={() => runInspect('IN_PROGRESS')}>Inspection started</button>
                  <button className="btn small ok" disabled={busy} onClick={() => runInspect('COMPLETED')}>Repair complete</button>
                </div>
                {leakActive && (
                  <div className="small" style={{ color: 'var(--watch)', marginTop: 8 }}>
                    Remove the failure first (✓ Repair in the top bar) before verifying.
                  </div>
                )}
              </div>

              <div className="card">
                <h3><span className="accent">⇄</span> Verify infrastructure — before vs after</h3>
                <div className="grid cols-2" style={{ gap: 12 }}>
                  <div className="callout" style={{ padding: 12 }}>
                    <div className="small dim" style={{ fontWeight: 700 }}>BEFORE (peak at detection)</div>
                    <RiskValue value={before?.risk_score ?? before?.peak_risk ?? ev.peak_risk} band={ev.band} />
                    <RiskBar value={before?.risk_score ?? before?.peak_risk ?? ev.peak_risk} band={ev.band} />
                    <div className="small muted" style={{ marginTop: 6 }}>Band: {ev.band}</div>
                  </div>
                  <div className="callout ok" style={{ padding: 12 }}>
                    <div className="small dim" style={{ fontWeight: 700 }}>AFTER (new readings)</div>
                    <RiskValue
                      value={after?.risk_score ?? zone?.risk_score ?? 0}
                      band={after?.band ?? zone?.status ?? 'NORMAL'}
                    />
                    <RiskBar value={after?.risk_score ?? zone?.risk_score ?? 0} band={after?.band ?? zone?.status ?? 'NORMAL'} />
                    <div className="small muted" style={{ marginTop: 6 }}>Band: {after?.band ?? zone?.status}</div>
                  </div>
                </div>

                <div className="row wrap" style={{ marginTop: 12 }}>
                  <button className="btn primary" disabled={busy || !ev} onClick={runVerify}>
                    {busy ? 'Collecting post-repair readings…' : 'Run verification'}
                  </button>
                  <span className="hint">Verification runs 45 fresh simulated minutes through the full AI pipeline.</span>
                </div>
                {err && <div className="err" style={{ marginTop: 8 }}>{err}</div>}

                {result && (
                  <div className={`callout ${result.result === 'RESOLUTION VERIFIED' ? 'ok' : 'warn'}`} style={{ marginTop: 12 }}>
                    <h4>{result.result}</h4>
                    <p style={{ margin: '4px 0' }}>
                      {zone?.name}: risk{' '}
                      <b style={{ color: bandColor(ev.band) }}>{Number(result.before.risk_score).toFixed(0)}</b> →{' '}
                      <b style={{ color: bandColor(result.after.band) }}>{Number(result.after.risk_score).toFixed(0)}</b>
                      {' '}({result.before.band} → {result.after.band})
                    </p>
                    <div className="small muted">
                      Post-repair sub-scores:{' '}
                      {Object.entries(result.details?.readings_after_sub_scores || {})
                        .map(([k, v]) => `${k} ${v}`)
                        .join(' · ')}
                    </div>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="callout ok">
              <h4>READY FOR VERIFICATION</h4>
              <p>Select an event on the left, or create one by introducing a hidden failure.</p>
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <h3><span className="accent">✓</span> Verification history</h3>
        {verifications.length === 0 && <div className="empty">No verifications run yet.</div>}
        {verifications.length > 0 && (
          <table className="t">
            <thead><tr><th>#</th><th>Zone</th><th>Before</th><th>After</th><th>Result</th><th>When</th></tr></thead>
            <tbody>
              {verifications.map((v) => (
                <tr key={v.id}>
                  <td className="mono">{v.id}</td>
                  <td>{zones.find((z) => z.id === v.zone_id)?.name}</td>
                  <td className="mono" style={{ color: bandColor(v.before_band) }}>{Number(v.before_risk).toFixed(0)} ({v.before_band})</td>
                  <td className="mono" style={{ color: bandColor(v.after_band) }}>{Number(v.after_risk).toFixed(0)} ({v.after_band})</td>
                  <td><StatusBadge band={v.result === 'RESOLUTION VERIFIED' ? 'VERIFIED' : 'WATCH'}>{v.result}</StatusBadge></td>
                  <td className="mono muted">{fmtTime(v.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="hint" style={{ marginTop: 10 }}>
          Verification compares the recorded peak risk at detection against the risk computed from fresh post-repair
          readings — both produced by the same live pipeline.
        </div>
      </div>
    </>
  );
}
