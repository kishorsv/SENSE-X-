import React from 'react';
import { RiskBar, bandColor, StatusBadge, stateClass, fmtTime } from './ui';

const SENSOR_ORDER = ['pressure', 'moisture', 'vibration', 'temperature', 'flow'];

/** "WHY WAS THIS FLAGGED?" panel — per-signal anomalies and their contribution. */
export function EvidencePanel({ evidence, subScores, components, compact }) {
  if (!evidence) return <div className="empty">No analysis yet — waiting for a full sensor window.</div>;
  const sensors = [...(evidence.sensors || [])].sort(
    (a, b) => SENSOR_ORDER.indexOf(a.sensor) - SENSOR_ORDER.indexOf(b.sensor)
  );
  return (
    <div>
      <div className="row spread" style={{ marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>Why was this flagged?</h3>
        <span className="small muted">Confidence <b className="strong">{evidence.confidence}%</b></span>
      </div>
      {sensors.map((s) => (
        <div className="ev-row" key={s.sensor}>
          <div className="ev-name">
            {s.label}
            <span className="s">
              {s.current} {s.unit} · baseline {s.baseline} · {s.delta_pct > 0 ? '+' : ''}{s.delta_pct}%
            </span>
          </div>
          <div>
            <div className="ev-bar">
              <i
                style={{
                  width: `${s.sub_score}%`,
                  background:
                    s.sub_score >= 65
                      ? 'var(--critical)'
                      : s.sub_score >= 30
                      ? 'var(--warning)'
                      : 'var(--normal)',
                }}
              />
            </div>
            <div className="small dim" style={{ marginTop: 3 }}>
              deviation {s.deviation_pct_of_tolerance}% of practical tolerance · z = {s.z_score}
            </div>
          </div>
          <div className={`ev-state ${stateClass(s.sub_score)}`}>{s.state}</div>
        </div>
      ))}

      {!compact && (
        <>
          <div className="divider" />
          <div className="row spread small">
            <span className="muted">Multi-signal composite</span>
            <b>{evidence.components?.signals ?? components?.signals ?? 0} pts</b>
          </div>
          <div className="row spread small">
            <span className="muted">Isolation-forest deviation (vs healthy history)</span>
            <b>{evidence.isolation_score}/100</b>
          </div>
          <div className="row spread small">
            <span className="muted">Supervised model failure probability</span>
            <b style={{ color: bandColor(evidence.failure_probability >= 60 ? 'CRITICAL' : 'WATCH') }}>
              {evidence.failure_probability}%
            </b>
          </div>
          {evidence.historical_pattern && (
            <div className="row spread small">
              <span className="muted">Historical pattern</span>
              <b className="strong">
                {Math.round(evidence.historical_pattern.similarity)}% match — {evidence.historical_pattern.source}
              </b>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** Top ML drivers behind the current sample (importance x distance from learned norm). */
export function DriversPanel({ evidence }) {
  const drivers = evidence?.ml_drivers || [];
  if (!drivers.length) return <div className="empty">Not enough history yet.</div>;
  const max = Math.max(...drivers.map((d) => d.impact), 1e-6);
  return (
    <div>
      {drivers.map((d) => (
        <div className="ev-row" key={d.feature} style={{ gridTemplateColumns: '190px 1fr 60px' }}>
          <div className="ev-name mono">{d.feature}</div>
          <div className="ev-bar">
            <i style={{ width: `${(d.impact / max) * 100}%`, background: 'var(--text)' }} />
          </div>
          <div className="small dim" style={{ textAlign: 'right' }}>{(d.impact * 1000).toFixed(1)}</div>
        </div>
      ))}
      <div className="hint" style={{ marginTop: 8 }}>
        Contribution = model feature importance × distance of the current window from the learned healthy norm.
      </div>
    </div>
  );
}

export function RecommendationCard({ rec, zone }) {
  if (!rec) return null;
  const tone = rec.priority === 'HIGH' ? 'crit' : rec.priority === 'MEDIUM' ? 'warn' : rec.priority === 'NONE' ? 'ok' : '';
  return (
    <div className={`callout ${tone}`}>
      <h4>RECOMMENDED ACTION {rec.priority && rec.priority !== 'NONE' ? `· PRIORITY ${rec.priority}` : ''}</h4>
      <p style={{ fontWeight: 600 }}>{rec.action}</p>
      <div className="kv">Detected: <b>{rec.detected}</b>{zone ? ` · ${zone}` : ''}</div>
      <div className="kv">Reason: {rec.reason}</div>
    </div>
  );
}

export function Timeline({ items = [], riskHistory = [] }) {
  if (!items.length && !riskHistory.length) {
    return <div className="empty">No state transitions recorded yet.</div>;
  }
  return (
    <div className="timeline">
      {items.map((t, i) => (
        <div className={`tl-item ${t.band}`} key={`${t.ts}-${i}`}>
          <div className="tl-t">{t.label || fmtTime(t.ts)}</div>
          <div className="tl-b" style={{ color: bandColor(t.band) }}>
            {t.band} {t.risk != null ? `· risk ${t.risk}` : ''}
          </div>
        </div>
      ))}
      {!items.length && riskHistory.length > 0 && (
        <div className="tl-item">
          <div className="tl-t">history</div>
          <div className="tl-b muted">{riskHistory.length} samples of risk history collected</div>
        </div>
      )}
    </div>
  );
}
