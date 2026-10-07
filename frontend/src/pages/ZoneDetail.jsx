import React, { useEffect, useState } from 'react';
import { useParams, Link, useNavigate } from 'react-router-dom';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, ReferenceLine } from 'recharts';
import { useSenseX } from '../state';
import { get } from '../api';
import { EvidencePanel, RecommendationCard, Timeline } from '../components/Evidence';
import { StatusBadge, Kpi, bandColor, fmtTime, RiskBar, RiskValue, Spark } from '../components/ui';

const SENSOR_META = [
  { key: 'pressure', label: 'Pressure', unit: 'bar' },
  { key: 'moisture', label: 'Moisture', unit: '%' },
  { key: 'vibration', label: 'Vibration / Acoustic', unit: 'mm/s' },
  { key: 'temperature', label: 'Temperature', unit: '°C' },
  { key: 'flow', label: 'Flow', unit: 'L/min' },
];

export default function ZoneDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const { status, action, palette, refreshKey } = useSenseX();
  const SENSORS = SENSOR_META.map((s) => ({
    ...s,
    color: palette.signals.find((x) => x.key === s.key)?.color || palette.text,
    dash: palette.signals.find((x) => x.key === s.key)?.dash,
  }));
  const [detail, setDetail] = useState(null);
  const [prediction, setPrediction] = useState(null);
  const [readings, setReadings] = useState([]);
  const [msg, setMsg] = useState(null);

  const load = async () => {
    try {
      const [z, p, r] = await Promise.all([
        get('/infrastructure-zones'),
        get(`/prediction?zone_id=${id}`),
        get(`/readings?zone_id=${id}&limit=160`),
      ]);
      setDetail(z.zones.find((x) => x.id === id));
      setPrediction(p);
      setReadings(r.readings || []);
    } catch (e) {
      setMsg(String(e.message || e));
    }
  };

  useEffect(() => { load(); }, [id, refreshKey]);

  const live = status?.zones?.find((z) => z.id === id);
  const z = { ...(detail || {}), ...(live || {}) };
  if (!z.id) return <div className="empty">{msg || 'Loading zone…'}</div>;

  const chart = readings.map((r) => ({
    t: fmtTime(r.ts),
    ...Object.fromEntries(SENSORS.map((s) => [s.key, r[s.key]])),
  }));
  const riskChart = (detail?.risk_series || []).map((p) => ({ t: fmtTime(p.ts), risk: p.risk }));
  const events = detail?.event_history || [];
  const timelineItems = (detail?.transitions || [])
    .slice()
    .reverse()
    .map((t) => ({ band: t.band, risk: Number(t.risk).toFixed(0), ts: t.ts, label: fmtTime(t.ts) }));

  return (
    <>
      <div className="row spread wrap">
        <div>
          <div className="title-lg">{z.name} — {z.asset}</div>
          <div className="subtitle">{z.location} · buried water main · 5-channel sensor cluster</div>
        </div>
        <div className="row wrap">
          <StatusBadge band={z.status} />
          <button className="btn small" onClick={() => action({ action: 'introduce_failure', zone_id: id, magnitude: 1 })}>
            ✥ Introduce hidden failure
          </button>
          <button className="btn small ok" onClick={() => action({ action: 'repair', zone_id: id })}>✓ Repair</button>
          <Link className="btn small" to="/">← Command Center</Link>
        </div>
      </div>

      <div className="grid kpi-grid">
        <div className="card kpi">
          <div className="label">Early Failure Risk Score</div>
          <RiskValue value={z.risk_score} band={z.status} />
          <RiskBar value={z.risk_score} band={z.status} />
          <div className="sub">{z.status} band · 0–30 normal, 31–60 watch, 61–80 warning, 81–100 critical</div>
        </div>
        <Kpi label="Failure probability" value={`${Number(z.failure_probability || 0).toFixed(0)}%`} tone={z.failure_probability > 60 ? 'r' : 'c'} sub="Calibrated RandomForest (isotonic)" />
        <Kpi label="Anomaly detected" value={z.anomaly_detected ? 'YES' : 'NO'} tone={z.anomaly_detected ? 'o' : 'g'} sub={`Confidence ${Number(z.confidence || 0).toFixed(0)}%`} />
        <Kpi label="Trajectory" value={(z.trend || z.trajectory)?.direction || '—'} tone={(z.trend || z.trajectory)?.direction === 'ESCALATING' ? 'r' : 'g'} sub={(z.trend || z.trajectory)?.note} />
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">⌁</span> Current sensor readings</h3>
          <table className="t">
            <thead><tr><th>Sensor</th><th>Value</th><th>Baseline</th><th>Deviation</th></tr></thead>
            <tbody>
              {(z.evidence?.sensors || []).map((s) => (
                <tr key={s.sensor}>
                  <td>{s.label}</td>
                  <td className="mono" style={{ color: bandColor(s.sub_score > 65 ? 'CRITICAL' : s.sub_score > 30 ? 'WATCH' : 'NORMAL') }}>
                    {s.current} {s.unit}
                  </td>
                  <td className="mono muted">{s.baseline} {s.unit}</td>
                  <td className="mono">{s.delta_pct > 0 ? '+' : ''}{s.delta_pct}%</td>
                </tr>
              ))}
              {!z.evidence?.sensors?.length && <tr><td colSpan={4} className="empty">Waiting for sensor window…</td></tr>}
            </tbody>
          </table>
          <div className="divider" />
          <div className="stat-inline">
            {SENSORS.map((s) => (
              <div className="s" key={s.key}>
                <div className="k">{s.label}</div>
                <div className="v mono" style={{ color: s.color }}>{z.readings?.[s.key] ?? '—'}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="card">
          <h3><span className="accent">◈</span> AI evidence for {z.name}</h3>
          <EvidencePanel evidence={z.evidence || detail?.evidence} subScores={z.sub_scores} />
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">〜</span> Risk score history</h3>
          {riskChart.length ? (
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={riskChart} margin={{ top: 6, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" />
                <XAxis dataKey="t" stroke={palette.axis} tick={{ fontSize: 9 }} interval={Math.ceil(riskChart.length / 6)} />
                <YAxis domain={[0, 100]} stroke={palette.axis} tick={{ fontSize: 10 }} />
                <ReferenceLine y={30} stroke={palette.normal} strokeDasharray="4 4" />
                <ReferenceLine y={60} stroke={palette.warning} strokeDasharray="4 4" />
                <ReferenceLine y={80} stroke={palette.critical} strokeDasharray="4 4" />
                <Tooltip contentStyle={{ background: palette.tooltipBg, border: `1px solid ${palette.tooltipBorder}`, borderRadius: 8, fontSize: 12, color: palette.text }} />
                <Line type="monotone" dataKey="risk" stroke={bandColor(z.status)} strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          ) : (
            <div className="empty">No history yet.</div>
          )}
        </div>

        <div className="card">
          <h3><span className="accent">◷</span> Timeline & prediction</h3>
          <Timeline items={timelineItems.length ? timelineItems : (prediction?.timeline || []).slice().reverse()} />
          <div className="divider" />
          <div className="small muted">
            <b>Projection:</b> {(z.trend || z.trajectory)?.direction} — {(z.trend || z.trajectory)?.note}
            {(z.trend || z.trajectory)?.minutes_to_critical != null && (
              <> Time to critical band if the current trend continues: <b>{(z.trend || z.trajectory).minutes_to_critical} simulated min</b> (trend extrapolation, not a trained failure-time forecast).</>
            )}
          </div>
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">⚠</span> Detected anomaly & recommended inspection</h3>
          <RecommendationCard rec={z.recommendation || detail?.recommendation} zone={`${z.name} (${z.location})`} />
          {detail?.active_event && (
            <div className="row spread" style={{ marginTop: 12 }}>
              <span className="small muted">Active event #{detail.active_event.id} · peak risk {Number(detail.active_event.peak_risk).toFixed(0)}/100</span>
              <Link className="btn small" to="/verify">Inspect & verify →</Link>
            </div>
          )}
        </div>

        <div className="card">
          <h3><span className="accent">☰</span> Event history</h3>
          {events.length === 0 && <div className="empty">No events recorded for this zone.</div>}
          <table className="t">
            <thead><tr><th>Event</th><th>Status</th><th>Peak</th><th>Started</th></tr></thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id}>
                  <td>#{e.id} {e.title}</td>
                  <td><StatusBadge band={e.status === 'VERIFIED' ? 'VERIFIED' : e.band} /></td>
                  <td className="mono">{Number(e.peak_risk).toFixed(0)}</td>
                  <td className="mono muted">{fmtTime(e.started_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
