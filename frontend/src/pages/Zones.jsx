import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useSenseX } from '../state';
import ZoneMap from '../components/ZoneMap';
import { Kpi, StatusBadge, Spark, bandColor } from '../components/ui';

export default function Zones() {
  const { status } = useSenseX();
  const nav = useNavigate();
  if (!status) return <div className="empty">Connecting…</div>;
  const { zones, kpi } = status;

  return (
    <>
      <div className="grid kpi-grid">
        <Kpi label="Zones monitored" value={kpi.total_zones} tone="c" sub="Buried water distribution network" />
        <Kpi label="Outside healthy envelope" value={kpi.active_early_warnings} tone={kpi.active_early_warnings ? 'r' : 'g'} sub="Zones with elevated risk" />
        <Kpi label="Highest risk" value={`${Number(kpi.highest_risk_score || 0).toFixed(0)}/100`} sub={kpi.highest_risk_location} tone={kpi.highest_risk_score > 60 ? 'r' : 'g'} />
        <Kpi label="System mode" value="SIM" tone="y" sub="Physics-based sensor simulation" />
      </div>

      <div className="card">
        <h3><span className="accent">⌗</span> Infrastructure zones</h3>
        <ZoneMap zones={zones} />
      </div>

      <div className="card">
        <h3><span className="accent">☰</span> Zone comparison</h3>
        <table className="t">
          <thead>
            <tr>
              <th>Zone</th><th>Status</th><th>Risk</th><th>Failure prob.</th><th>Trend</th>
              <th>Pressure</th><th>Moisture</th><th>Vibration</th><th>Anomaly</th><th></th>
            </tr>
          </thead>
          <tbody>
            {zones.map((z) => (
              <tr key={z.id} className="click" onClick={() => nav(`/zones/${z.id}`)}>
                <td>
                  <b>{z.name}</b>
                  <div className="small dim">{z.asset} · {z.location}</div>
                </td>
                <td><StatusBadge band={z.status} /></td>
                <td className="mono" style={{ color: bandColor(z.status) }}>{Number(z.risk_score).toFixed(0)}/100</td>
                <td className="mono">{Number(z.failure_probability).toFixed(0)}%</td>
                <td style={{ width: 110 }}>
                  <Spark data={z.risk_history || []} color={bandColor(z.status)} />
                </td>
                <td className="mono">{z.readings?.pressure ?? '—'}</td>
                <td className="mono">{z.readings?.moisture ?? '—'}</td>
                <td className="mono">{z.readings?.vibration ?? '—'}</td>
                <td>{z.anomaly_detected ? <span className="badge WARNING">DETECTED</span> : <span className="badge NORMAL">NONE</span>}</td>
                <td><Link className="btn small" to={`/zones/${z.id}`} onClick={(e) => e.stopPropagation()}>Open</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
