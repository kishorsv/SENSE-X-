import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useSenseX } from '../state';
import { get } from '../api';
import { EvidencePanel, RecommendationCard, Timeline, DriversPanel } from '../components/Evidence';
import { StatusBadge, bandColor, fmtTime, RiskBar, RiskValue, Kpi } from '../components/ui';

/** Early Warning Details: answers the four questions judges care about. */
export default function Warnings() {
  const { status, inspect, refreshKey } = useSenseX();
  const nav = useNavigate();
  const [events, setEvents] = useState([]);
  const [selected, setSelected] = useState(null);

  const load = async () => {
    try {
      const a = await get('/anomalies?limit=20');
      setEvents(a.anomalies || []);
      setSelected((cur) => cur || (a.anomalies || [])[0] || null);
    } catch { /* backend restarting */ }
  };

  // reload only when the backend reports a structural change (realtime event),
  // never on a fixed poll timer
  useEffect(() => { load(); }, [refreshKey]);

  if (!status) return <div className="empty">Connecting…</div>;
  const zones = status.zones;
  const ev = selected ? events.find((x) => x.id === selected.id) || selected : null;
  const zone = ev ? zones.find((z) => z.id === ev.zone_id) : null;
  const live = zone && zone.status !== 'NORMAL' ? zone : null;

  const timelineItems = zone
    ? [...(zone.transitions || [])].reverse().map((t) => ({
        band: t.band, risk: Number(t.risk).toFixed(0), ts: t.ts, label: fmtTime(t.ts),
      }))
    : [];

  return (
    <>
      <div className="row spread wrap">
        <div>
          <div className="title-lg">Early Warning Details</div>
          <div className="subtitle">What is changing · why · how likely · what to inspect</div>
        </div>
        <div className="row wrap">
          <span className="pill"><span className="dot" />{events.length} recorded events</span>
          <Link className="btn small" to="/verify">Inspection & verification →</Link>
        </div>
      </div>

      {events.length === 0 && (
        <div className="callout ok">
          <h4>NO ACTIVE EARLY WARNING</h4>
          <p>All zones are inside the learned healthy envelope. Start the simulation and introduce a hidden failure to
          generate a warning.</p>
        </div>
      )}

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">⚠</span> Anomaly events</h3>
          {events.length === 0 && <div className="empty">No anomalies detected yet.</div>}
          <table className="t">
            <thead><tr><th>Event</th><th>Zone</th><th>Status</th><th>Peak risk</th></tr></thead>
            <tbody>
              {events.map((a) => (
                <tr key={a.id} className="click" onClick={() => setSelected(a)}>
                  <td>
                    <b>#{a.id} {a.title}</b>
                    <div className="small dim">{fmtTime(a.started_at)} {a.closed_at ? '→ ' + fmtTime(a.closed_at) : '(open)'}</div>
                  </td>
                  <td>{zones.find((z) => z.id === a.zone_id)?.name}</td>
                  <td><StatusBadge band={a.status === 'VERIFIED' ? 'VERIFIED' : a.band} /></td>
                  <td className="mono" style={{ textAlign: 'right' }}>{Number(a.peak_risk).toFixed(0)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="divider" />
          <h3><span className="accent">◷</span> Predictive timeline — {zone?.name || '—'}</h3>
          <Timeline items={timelineItems} />
          <div className="hint" style={{ marginTop: 8 }}>
            Timeline entries are observed state transitions from live sensor data. SENSE-X does not claim an exact
            future failure time — the projection is a trend extrapolation of the current risk trajectory.
          </div>
        </div>

        {ev && (
          <div className="stack">
            <div className={`callout ${ev.band === 'CRITICAL' ? 'crit' : 'warn'}`}>
              <div className="row spread">
                <h4 style={{ margin: 0 }}>EARLY WARNING — {zone?.name}</h4>
                <StatusBadge band={ev.status === 'VERIFIED' ? 'VERIFIED' : ev.band} />
              </div>
              <p style={{ fontWeight: 700, fontSize: 15 }}>{ev.title}</p>
              <div className="row wrap" style={{ gap: 20 }}>
                <div>
                  <div className="small dim">RISK SCORE</div>
                  <RiskValue value={ev.peak_risk} band={ev.band} />
                </div>
                <div>
                  <div className="small dim">FAILURE PROBABILITY</div>
                  <span className="risknum">{Number(zone?.failure_probability || 0).toFixed(0)}<small>%</small></span>
                </div>
                <div>
                  <div className="small dim">CONFIDENCE</div>
                  <span className="risknum">{Number(zone?.confidence || 0).toFixed(0)}<small>%</small></span>
                </div>
              </div>
              <div style={{ marginTop: 10 }}><RiskBar value={ev.peak_risk} band={ev.band} /></div>
              <p className="small dim">
                STATUS: {ev.status === 'VERIFIED' ? 'RESOLUTION VERIFIED' : `${ev.band} — NO VISIBLE DAMAGE REQUIRED`}
              </p>
            </div>

            <div className="card">
              <h3><span className="accent">1</span> What is changing?</h3>
              <div className="pill-row">
                {(ev.evidence?.sensors || [])
                  .filter((s) => s.sub_score >= 30)
                  .map((s) => (
                    <span key={s.sensor} className={`chip ${s.sub_score > 65 ? 'crit' : 'warn'}`}>
                      {s.label}: {s.state} ({s.delta_pct > 0 ? '+' : ''}{s.delta_pct}%)
                    </span>
                  ))}
                {!(ev.evidence?.sensors || []).some((s) => s.sub_score >= 30) && (
                  <span className="hint">Signals have returned inside the healthy envelope.</span>
                )}
              </div>
            </div>

            <div className="card">
              <h3><span className="accent">2</span> Why does the system believe it is abnormal?</h3>
              <EvidencePanel evidence={ev.evidence || zone?.evidence} subScores={zone?.sub_scores} compact />
            </div>

            <div className="card">
              <h3><span className="accent">3 + 4</span> How likely · what should be inspected</h3>
              <RecommendationCard rec={ev.recommendation} zone={zone ? `${zone.name} · ${zone.location}` : ''} />
              <div className="row spread" style={{ marginTop: 12 }}>
                <span className="small muted">
                  Evidence group scores: {Object.entries(ev.evidence?.components || {}).map(([k, v]) => `${k} ${v}`).join(' · ')}
                </span>
                <button
                  className="btn small"
                  onClick={async () => {
                    await inspect({ event_id: ev.id, zone_id: ev.zone_id, status: 'IN_PROGRESS' });
                    nav('/verify');
                  }}
                >
                  Start inspection →
                </button>
              </div>
            </div>

            <div className="card">
              <h3><span className="accent">◈</span> Top model drivers for this alert</h3>
              <DriversPanel evidence={ev.evidence || zone?.evidence} />
            </div>
          </div>
        )}
      </div>
    </>
  );
}
