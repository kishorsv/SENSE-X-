import React, { useEffect, useState } from 'react';
import {
  CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { useSenseX, formatServerTime } from '../state';
import { get } from '../api';
import { StatusBadge, bandColor, Kpi, Spark } from '../components/ui';

const RANGES = [
  { key: '5m', label: 'LAST 5 MINUTES' },
  { key: '1h', label: 'LAST 1 HOUR' },
  { key: '24h', label: 'LAST 24 HOURS' },
  { key: '7d', label: 'LAST 7 DAYS' },
];

/**
 * LIVE SENSOR MONITORING (spec section 9).
 * Charts are fed by the realtime subscription; the range selector asks the
 * backend for a server-side aggregated window (spec section 24).
 */
export default function Monitor() {
  const { status, series, palette, connection, lastServerTime, refreshKey } = useSenseX();
  const [zone, setZone] = useState('zone-b');
  const [range, setRange] = useState('5m');
  const [history, setHistory] = useState(null);
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      setLoading(true);
      setMsg(null);
      try {
        const r = await get(`/api/sensors/history/${zone}?range=${range}&max_points=300`);
        if (alive) setHistory(r);
      } catch (e) {
        if (alive) setMsg(String(e.message || e));
      } finally {
        if (alive) setLoading(false);
      }
    };
    load();
    return () => { alive = false; };
  }, [zone, range, refreshKey]);

  if (!status) return <div className="empty">Connecting to the SENSE-X backend…</div>;

  const live = status.zones.find((z) => z.id === zone) || status.zones[0];
  // live buffer while the 5m range is selected, server history for longer ranges
  const rows = range === '5m' && (series[zone] || []).length
    ? series[zone]
    : (history?.readings || series[zone] || []);
  const data = rows.map((r) => ({ t: formatServerTime(r.ts), ...r }));
  const riskData = (live.risk_history || []).map((v, i) => ({ t: i, risk: v }));
  const aggregated = range === '5m' ? false : !!history?.aggregated;

  return (
    <>
      <div className="row spread wrap">
        <div>
          <div className="title-lg">Live Sensor Monitoring</div>
          <div className="subtitle">
            Real-time stream from the sensor layer · {status.simulation.mode}
          </div>
        </div>
        <div className="row wrap">
          <span className={`pill ${connection === 'online' ? 'live' : 'reconnecting'}`}>
            <span className="dot" />{connection === 'online' ? 'LIVE' : 'RECONNECTING'}
          </span>
          <span className="updated">Last updated: {formatServerTime(lastServerTime)}</span>
        </div>
      </div>

      <div className="row wrap">
        {status.zones.map((z) => (
          <button
            key={z.id}
            className={`btn small ${zone === z.id ? 'primary' : ''}`}
            onClick={() => setZone(z.id)}
            aria-pressed={zone === z.id}
          >
            {z.name} · {z.status}
          </button>
        ))}
      </div>

      <div className="row spread wrap">
        <div className="range-tabs" role="tablist" aria-label="History time range">
          {RANGES.map((r) => (
            <button
              key={r.key}
              className={`range-tab ${range === r.key ? 'active' : ''}`}
              onClick={() => setRange(r.key)}
              role="tab"
              aria-selected={range === r.key}
            >
              {r.label}
            </button>
          ))}
        </div>
        <div className="hint">
          {loading && 'Loading aggregated history…'}
          {!loading && aggregated && history
            ? `${history.count} readings aggregated server-side into ${history.readings.length} points (bucket ≈ ${history.bucket_seconds} samples)`
            : `${rows.length} readings · requested range ${range}`}
        </div>
      </div>

      {msg && <div className="err">{msg}</div>}

      <div className="grid kpi-grid">
        <Kpi label="Selected zone" value={live.name} sub={live.asset} tone="c" />
        <Kpi
          label="Risk score"
          value={`${Number(live.risk_score).toFixed(0)}/100`}
          sub={live.status}
          tone={live.status === 'NORMAL' ? 'g' : live.status === 'WATCH' ? 'y' : live.status === 'WARNING' ? 'o' : 'r'}
        />
        <Kpi
          label="Failure probability"
          value={`${Number(live.failure_probability).toFixed(0)}%`}
          sub={`confidence ${Number(live.confidence).toFixed(0)}%`}
          tone="c"
        />
        <Kpi
          label="Window"
          value={Math.min(200, rows.length)}
          sub="feature window = 15 samples"
          tone="c"
        />
      </div>

      <div className="card">
        <h3>
          <span className="accent">⌁</span> Sensor time series — {live.name}
          <span className="livetag" style={{ marginLeft: 10 }}><i /> LIVE</span>
          <span className="updated" style={{ marginLeft: 'auto' }}>
            Last updated: {formatServerTime(live.recorded_at || lastServerTime)}
          </span>
        </h3>
        <div className="chart-block" style={{ height: 280 }}>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={data} margin={{ top: 6, right: 10, left: -14, bottom: 0 }}>
              <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" />
              <XAxis
                dataKey="t"
                stroke={palette.axis}
                tick={{ fontSize: 9 }}
                interval={Math.max(1, Math.ceil(data.length / 8))}
              />
              <YAxis stroke={palette.axis} tick={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{
                  background: palette.tooltipBg,
                  border: `1px solid ${palette.tooltipBorder}`,
                  borderRadius: 8,
                  fontSize: 12,
                  color: palette.text,
                }}
                labelStyle={{ color: palette.muted }}
              />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              {palette.signals.map((s) => (
                <Line
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  name={s.label}
                  stroke={s.color}
                  strokeWidth={1.8}
                  strokeDasharray={s.dash}
                  dot={false}
                  isAnimationActive={false}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
        <div className="hint">
          Healthy signals stay flat inside the learned envelope; a hidden leak makes several
          channels drift together. Each channel keeps its own scale in the small multiples on the
          command center to avoid mixing units.
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">◔</span> AI risk score over time — {live.name}</h3>
          <div style={{ height: 210 }}>
            <ResponsiveContainer width="100%" height={210}>
              <LineChart data={riskData} margin={{ top: 6, right: 10, left: -18, bottom: 0 }}>
                <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" />
                <XAxis dataKey="t" stroke={palette.axis} tick={{ fontSize: 9 }} />
                <YAxis domain={[0, 100]} stroke={palette.axis} tick={{ fontSize: 10 }} />
                <Tooltip
                  contentStyle={{
                    background: palette.tooltipBg,
                    border: `1px solid ${palette.tooltipBorder}`,
                    borderRadius: 8,
                    fontSize: 12,
                    color: palette.text,
                  }}
                />
                <Line type="monotone" dataKey="risk" stroke={bandColor(live.status)} strokeWidth={2.2} dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <div className="legend">
            <span><i style={{ background: bandColor('NORMAL') }} />0–30 NORMAL</span>
            <span><i style={{ background: bandColor('WATCH') }} />31–60 WATCH</span>
            <span><i style={{ background: bandColor('WARNING') }} />61–80 WARNING</span>
            <span><i style={{ background: bandColor('CRITICAL') }} />81–100 CRITICAL</span>
          </div>
        </div>

        <div className="card">
          <h3><span className="accent">☰</span> Latest raw readings</h3>
          <div className="table-scroll">
            <table className="t">
              <thead><tr><th>Time</th><th>P</th><th>M</th><th>V</th><th>T</th><th>F</th></tr></thead>
              <tbody>
                {rows.slice(-12).reverse().map((r, i) => (
                  <tr key={`${r.ts}-${i}`}>
                    <td className="mono muted">{formatServerTime(r.ts)}</td>
                    <td className="mono">{Number(r.pressure).toFixed(3)}</td>
                    <td className="mono">{Number(r.moisture).toFixed(2)}</td>
                    <td className="mono">{Number(r.vibration).toFixed(3)}</td>
                    <td className="mono">{Number(r.temperature).toFixed(2)}</td>
                    <td className="mono">{Number(r.flow).toFixed(2)}</td>
                  </tr>
                ))}
                {!rows.length && (
                  <tr><td colSpan={6} className="empty">No readings yet — start the simulation.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="card">
        <h3><span className="accent">⌗</span> All zones at a glance</h3>
        <div className="table-scroll">
          <table className="t">
            <thead><tr><th>Zone</th><th>Status</th><th>Risk trend</th><th>Risk</th><th>Failure prob.</th></tr></thead>
            <tbody>
              {status.zones.map((z) => (
                <tr key={z.id} className="click" onClick={() => setZone(z.id)} tabIndex={0}
                    onKeyDown={(e) => e.key === 'Enter' && setZone(z.id)}>
                  <td><b>{z.name}</b></td>
                  <td><StatusBadge band={z.status} /></td>
                  <td style={{ width: 160 }}><Spark data={z.risk_history || []} color={bandColor(z.status)} /></td>
                  <td className="mono">{Number(z.risk_score).toFixed(0)}/100</td>
                  <td className="mono">{Number(z.failure_probability).toFixed(0)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
