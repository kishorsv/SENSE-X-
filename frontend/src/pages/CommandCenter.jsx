import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { useSenseX, formatServerTime } from '../state';
import ZoneMap from '../components/ZoneMap';
import AlertsPanel from '../components/AlertsPanel';
import { EvidencePanel, DriversPanel } from '../components/Evidence';
import { Kpi, StatusBadge, bandColor, fmtAgo, RiskValue } from '../components/ui';

function ChartTooltip({ palette }) {
  return {
    contentStyle: {
      background: palette.tooltipBg,
      border: `1px solid ${palette.tooltipBorder}`,
      borderRadius: 8,
      fontSize: 12,
      color: palette.text,
    },
    labelStyle: { color: palette.muted },
  };
}

function RiskTrend({ zones, palette }) {
  const len = Math.max(...zones.map((z) => (z.risk_history || []).length), 0);
  const data = Array.from({ length: len }, (_, i) => {
    const row = { t: i };
    zones.forEach((z) => { row[z.name] = (z.risk_history || [])[i]; });
    return row;
  });
  if (!len) return <div className="empty">Waiting for risk history…</div>;
  return (
    <ResponsiveContainer width="100%" height={210}>
      <LineChart data={data} margin={{ top: 6, right: 8, left: -18, bottom: 0 }}>
        <CartesianGrid stroke={palette.grid} strokeDasharray="3 3" />
        <XAxis dataKey="t" stroke={palette.axis} tick={{ fontSize: 10 }} />
        <YAxis domain={[0, 100]} stroke={palette.axis} tick={{ fontSize: 10 }} />
        <Tooltip {...ChartTooltip({ palette })} />
        {zones.map((z) => (
          <Line key={z.id} type="monotone" dataKey={z.name} stroke={bandColor(z.status)} strokeWidth={2} dot={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

/** Five small multiples - one per physical channel, never mixed on one axis. */
function SensorSignals({ zoneId, rows, palette }) {
  if (!rows || rows.length < 2) {
    return <div className="empty">Waiting for live sensor readings…</div>;
  }
  const data = rows.map((r) => ({ t: formatServerTime(r.ts), ...r }));
  return (
    <div className="stack">
      {palette.signals.map((s) => (
        <div key={s.key} className="row" style={{ gap: 12, alignItems: 'center' }}>
          <div style={{ width: 108, flex: '0 0 108px' }}>
            <div className="k small dim" style={{ textTransform: 'uppercase', letterSpacing: 1 }}>
              {s.label}
            </div>
            <div className="mono strong">
              {rows.length ? Number(rows[rows.length - 1][s.key]).toFixed(2) : '—'}
            </div>
          </div>
          <div className="chart-block" style={{ flex: 1, minWidth: 0, height: 56 }}>
            <ResponsiveContainer width="100%" height={56}>
              <LineChart data={data} margin={{ top: 4, right: 6, left: -22, bottom: 0 }}>
                <XAxis dataKey="t" hide />
                <YAxis domain={['auto', 'auto']} stroke={palette.axis} tick={{ fontSize: 9 }} width={44} />
                <Tooltip {...ChartTooltip({ palette })} />
                <Line
                  type="monotone"
                  dataKey={s.key}
                  stroke={s.color}
                  strokeWidth={1.7}
                  strokeDasharray={s.dash}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      ))}
      <div className="hint">
        Signals stream from the backend over the WebSocket subscription — the charts update as each
        reading is stored, with no page refresh.
      </div>
    </div>
  );
}

export default function CommandCenter() {
  const { status, events, series, palette, connection } = useSenseX();
  const nav = useNavigate();
  const [signalZone, setSignalZone] = useState(null);

  if (!status) {
    return (
      <div className="empty">
        {connection === 'offline'
          ? 'Backend unreachable — retrying automatically. The last known state will reappear as soon as the connection returns.'
          : 'Connecting to the SENSE-X backend…'}
      </div>
    );
  }

  const { kpi, zones, recent_anomalies, recommended_actions, latest_signals } = status;
  const bands = kpi.bands || {};
  const hot = zones
    .filter((z) => z.status !== 'NORMAL')
    .sort((a, b) => b.risk_score - a.risk_score);
  const lead = hot[0] || zones.slice().sort((a, b) => b.risk_score - a.risk_score)[0];
  const leadZone = zones.find((z) => z.id === (kpi.highest_risk_zone || lead?.id)) || zones[0];
  const selected = signalZone || leadZone?.id || zones[0]?.id;
  const activeAlerts = (status.alerts || []).filter((a) => a.status !== 'RESOLVED');
  const health = status.system_health || {};
  const critical = zones.find((z) => z.status === 'CRITICAL');
  const warning = critical || zones.find((z) => z.status === 'WARNING');

  return (
    <>
      {warning && (
        <div className={`callout ${warning.status === 'CRITICAL' ? 'crit' : 'warn'}`} role="alert">
          <div className="row spread wrap">
            <div>
              <h4 style={{ marginBottom: 6 }}>
                {warning.status === 'CRITICAL' ? 'CRITICAL EARLY WARNING' : 'EARLY WARNING'} — {warning.name}
              </h4>
              <div className="row wrap" style={{ gap: 18 }}>
                <div>
                  <div className="small dim">ZONE</div>
                  <span className="risknum" style={{ fontSize: 18 }}>{warning.name} · {warning.asset}</span>
                </div>
                <div>
                  <div className="small dim">RISK</div>
                  <RiskValue value={warning.risk_score} band={warning.status} />
                </div>
                <div>
                  <div className="small dim">FAILURE PROBABILITY</div>
                  <span className="risknum" style={{ color: bandColor(warning.status) }}>
                    {Number(warning.failure_probability).toFixed(0)}<small>%</small>
                  </span>
                </div>
                <div>
                  <div className="small dim">CONFIDENCE</div>
                  <span className="risknum">{Number(warning.confidence).toFixed(0)}<small>%</small></span>
                </div>
              </div>
              <p style={{ marginTop: 10 }}>
                <b>Evidence:</b>{' '}
                {(warning.recommendation?.signals?.length
                  ? warning.recommendation.signals
                  : (warning.evidence?.sensors || []).filter((s) => s.sub_score >= 30).map((s) => s.label)
                ).join(' · ') || 'coherent multi-signal deviation'}
              </p>
              <p><b>Recommended action:</b> {warning.recommendation?.action}</p>
              <div className="small dim">
                STATUS: {warning.status} — NO VISIBLE DAMAGE REQUIRED · detected{' '}
                {warning.recorded_at ? formatServerTime(warning.recorded_at) : '—'}
              </div>
            </div>
            <div className="stack" style={{ minWidth: 210 }}>
              <button className="btn primary" onClick={() => nav(`/zones/${warning.id}`)}>Open zone evidence</button>
              <button className="btn" onClick={() => nav('/warnings')}>Warning details</button>
              <button className="btn ok" onClick={() => nav('/verify')}>Inspect &amp; verify</button>
            </div>
          </div>
        </div>
      )}

      {/* --- top metrics (all values come from the backend) --- */}
      <div className="grid kpi-grid">
        <Kpi label="Total zones" value={kpi.total_zones} sub="Monitored infrastructure zones" tone="c" />
        <div className="card kpi">
          <div className="label">Zone status</div>
          <div className="band-split">
            <div className="b0">{bands.NORMAL || 0}<div>NORMAL</div></div>
            <div className="b1">{bands.WATCH || 0}<div>WATCH</div></div>
            <div className="b2">{bands.WARNING || 0}<div>WARNING</div></div>
            <div className="b3">{bands.CRITICAL || 0}<div>CRITICAL</div></div>
          </div>
        </div>
        <Kpi
          label="Active alerts"
          value={kpi.active_alerts ?? activeAlerts.length}
          tone={(kpi.active_alerts || activeAlerts.length) ? 'r' : 'g'}
          sub={`${kpi.acknowledged_alerts || 0} acknowledged · threshold 61 / 81`}
        />
        <Kpi
          label="Early warnings"
          value={kpi.active_early_warnings}
          tone={kpi.active_early_warnings ? 'o' : 'g'}
          sub={kpi.active_early_warnings ? 'Zones outside the healthy envelope' : 'All zones healthy'}
        />
        <Kpi
          label="Highest risk zone"
          value={`${Number(kpi.highest_risk_score || 0).toFixed(0)}/100`}
          tone={kpi.highest_risk_score > 80 ? 'r' : kpi.highest_risk_score > 60 ? 'o' : kpi.highest_risk_score > 30 ? 'y' : 'g'}
          sub={kpi.highest_risk_location}
        />
        <Kpi
          label="Latest anomalies"
          value={kpi.latest_anomalies ?? recent_anomalies.length}
          tone="c"
          sub={`${status.alerts?.length || 0} alerts tracked in the database`}
        />
        <Kpi
          label="System health"
          value={String(kpi.system_health || health.overall || 'ok').toUpperCase()}
          tone={(kpi.system_health || health.overall) === 'ok' ? 'g' : 'o'}
          sub={`db ${health.database || '—'} · ai ${health.ai_model || '—'} · uptime ${Math.round(health.uptime_s || 0)}s`}
        />
        <Kpi
          label="Max failure probability"
          value={`${Number(kpi.max_failure_probability || 0).toFixed(0)}%`}
          tone={kpi.max_failure_probability > 80 ? 'r' : 'c'}
          sub="Calibrated model output"
        />
      </div>

      {/* --- map + active warnings --- */}
      <div className="split-main">
        <div className="card">
          <h3>
            <span className="accent">⌗</span> Live infrastructure map — click a zone to inspect
            <span className="pill" style={{ marginLeft: 'auto' }}>
              <span className="dot" /> {status.simulation.running ? 'STREAMING' : 'IDLE'}
            </span>
          </h3>
          <ZoneMap zones={zones} />
          <div className="divider" />
          <div className="row spread wrap">
            <span className="small dim">
              Last sensor update: {status.last_reading_ts ? formatServerTime(status.last_reading_ts) : '—'}
            </span>
            <span className="small dim">Server time: {formatServerTime(status.server_time)}</span>
          </div>
        </div>

        <AlertsPanel />
      </div>

      {/* --- live sensor signals --- */}
      <div className="card">
        <h3>
          <span className="accent">〜</span> Live sensor signals
          <span className="livetag" style={{ marginLeft: 10 }}>
            <i /> LIVE
          </span>
          <span className="updated" style={{ marginLeft: 'auto' }}>
            Last updated: {formatServerTime(status.last_updated)}
          </span>
        </h3>
        <div className="row wrap" style={{ marginBottom: 12 }}>
          {zones.map((z) => (
            <button
              key={z.id}
              className={`btn small ${selected === z.id ? 'primary' : ''}`}
              onClick={() => setSignalZone(z.id)}
              aria-pressed={selected === z.id}
            >
              {z.name} · {z.status}
            </button>
          ))}
        </div>
        <SensorSignals
          zoneId={selected}
          rows={series[selected] || []}
          palette={palette}
        />
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">◔</span> Risk trend — all zones (last {zones[0]?.risk_history?.length || 0} samples)</h3>
          <RiskTrend zones={zones} palette={palette} />
          <div className="legend" style={{ marginTop: 8 }}>
            {zones.map((z) => (
              <span key={z.id}><i style={{ background: bandColor(z.status) }} />{z.name} ({z.status})</span>
            ))}
          </div>
        </div>

        <div className="card">
          <h3><span className="accent">◈</span> AI evidence — {leadZone.name}</h3>
          <EvidencePanel evidence={leadZone.evidence} subScores={leadZone.sub_scores} compact />
          <div className="divider" />
          <div className="row spread">
            <span className="small muted">Full explainability, model metrics and drivers</span>
            <Link className="btn small" to="/analysis">Open AI analysis →</Link>
          </div>
        </div>
      </div>

      <div className="grid cols-3">
        <div className="card">
          <h3><span className="accent">⌁</span> Latest sensor signals</h3>
          <div className="table-scroll">
            <table className="t">
              <thead>
                <tr>
                  <th>Zone</th><th>Pressure</th><th>Moisture</th><th>Vibration</th><th>Temp</th><th>Flow</th>
                </tr>
              </thead>
              <tbody>
                {zones.map((z) => {
                  const r = latest_signals[z.id] || {};
                  return (
                    <tr key={z.id} className="click" onClick={() => nav(`/zones/${z.id}`)}
                        tabIndex={0}
                        onKeyDown={(e) => e.key === 'Enter' && nav(`/zones/${z.id}`)}>
                      <td><b>{z.name}</b> <StatusBadge band={z.status} /></td>
                      <td className="mono">{r.pressure ?? '—'}</td>
                      <td className="mono">{r.moisture ?? '—'}</td>
                      <td className="mono">{r.vibration ?? '—'}</td>
                      <td className="mono">{r.temperature ?? '—'}</td>
                      <td className="mono">{r.flow ?? '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="hint" style={{ marginTop: 8 }}>
            Source: physics-based sensor simulation · pressure bar · moisture % · vibration mm/s ·
            temperature °C · flow L/min
          </div>
        </div>

        <div className="card">
          <h3><span className="accent">◈</span> AI detections</h3>
          {recent_anomalies.length === 0 && <div className="empty">No anomalies detected yet.</div>}
          <div className="stack">
            {recent_anomalies.slice(0, 5).map((a) => (
              <div key={a.id} className="row spread" style={{ alignItems: 'flex-start' }}>
                <div style={{ flex: 1 }}>
                  <div className="small"><b>#{a.id} {a.title}</b></div>
                  <div className="small dim">
                    {zones.find((z) => z.id === a.zone_id)?.name} · {fmtAgo(a.started_at, status.server_time)} ·
                    peak {Number(a.peak_risk).toFixed(0)}/100
                  </div>
                </div>
                <StatusBadge band={a.status === 'VERIFIED' ? 'VERIFIED' : a.band} />
              </div>
            ))}
          </div>
          <div className="divider" />
          <Link className="btn small" to="/analysis">Explain every detection →</Link>
        </div>

        <div className="card">
          <h3><span className="accent">◷</span> Recent events</h3>
          {events.length === 0 && <div className="empty">No events recorded yet.</div>}
          <div className="stack" style={{ maxHeight: 260, overflowY: 'auto' }}>
            {events.map((e) => (
              <div key={e.id} className="row spread" style={{ alignItems: 'flex-start', gap: 8 }}>
                <div style={{ flex: 1 }}>
                  <div className="small strong">{e.event_type}</div>
                  <div className="small dim">
                    {e.zone_id ? zones.find((z) => z.id === e.zone_id)?.name || e.zone_id : 'system'} ·{' '}
                    {fmtAgo(e.created_at, status.server_time)}
                  </div>
                </div>
              </div>
            ))}
          </div>
          <div className="divider" />
          <span className="small dim">Full audit trail: <Link to="/warnings">Early Warning Details →</Link></span>
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">✓</span> Recommended actions</h3>
          {recommended_actions.length === 0 && (
            <div className="empty">No inspection recommended — all zones healthy.</div>
          )}
          <div className="stack">
            {recommended_actions.map((a) => (
              <div className="row spread" key={a.id} style={{ alignItems: 'flex-start' }}>
                <div style={{ flex: 1 }}>
                  <div className="small">
                    <b>{zones.find((z) => z.id === a.zone_id)?.name}</b> · {a.status}
                  </div>
                  <div className="small muted">{a.notes}</div>
                </div>
                <button
                  className="btn small"
                  onClick={async () => {
                    nav('/verify');
                  }}
                >
                  Open workflow
                </button>
              </div>
            ))}
          </div>
        </div>

        <div className="card">
          <h3><span className="accent">◈</span> Top model drivers right now — {leadZone.name}</h3>
          <DriversPanel evidence={leadZone.evidence} />
        </div>
      </div>
    </>
  );
}
