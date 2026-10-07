import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useSenseX } from '../state';
import { StatusBadge, fmtTime } from './ui';

/**
 * ACTIVE EARLY WARNINGS (spec section 7 + 8).
 * Everything shown here comes from the alerts table via the backend.
 */
export default function AlertsPanel({ compact }) {
  const { alerts, status, ackAlert } = useSenseX();
  const nav = useNavigate();
  const [busy, setBusy] = useState(null);
  const [err, setErr] = useState(null);
  const list = (alerts || []).filter((a) => a.status === 'ACTIVE' || a.status === 'ACKNOWLEDGED');

  const ack = async (id) => {
    setBusy(id); setErr(null);
    try {
      await ackAlert(id);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="card">
      <h3>
        <span className="accent">⚠</span> Active early warnings
        <span className="pill" style={{ marginLeft: 'auto' }}>{list.length} ACTIVE</span>
      </h3>

      {list.length === 0 && (
        <div className="empty">
          No active warnings — every zone is inside the learned healthy envelope.
        </div>
      )}

      <div className="stack">
        {list.map((a) => (
          <div className={`alert-card ${a.alert_type}`} key={a.id}>
            <div className="alert-head">
              <span className="alert-title">{a.headline || `${a.alert_type} EARLY WARNING`}</span>
              <StatusBadge band={a.alert_type}>{a.alert_type}</StatusBadge>
            </div>

            <div className="small muted">
              Zone: <b className="strong">{a.zone_name}</b>
              {a.zone_asset ? ` · ${a.zone_asset}` : ''}
              {a.zone_location ? ` · ${a.zone_location}` : ''}
            </div>

            <div className="alert-grid">
              <div>
                <div className="k">Risk</div>
                <div className="v">{Number(a.risk_score || 0).toFixed(0)}<span style={{ fontSize: 11 }}>/100</span></div>
              </div>
              <div>
                <div className="k">Failure probability</div>
                <div className="v">
                  {Number(
                    a.failure_probability
                    ?? status?.zones?.find((z) => z.id === a.zone_id)?.failure_probability
                    ?? 0,
                  ).toFixed(0)}%
                </div>
              </div>
              <div>
                <div className="k">Priority</div>
                <div className="v" style={{ fontSize: 14 }}>{a.priority || '—'}</div>
              </div>
              <div>
                <div className="k">Status</div>
                <div className="v" style={{ fontSize: 13 }}>{a.status}</div>
              </div>
            </div>

            <div className="small">
              <span className="dim">Evidence: </span>
              {(a.evidence_signals && a.evidence_signals.length
                ? a.evidence_signals.join(' · ')
                : 'multi-signal deviation')}
            </div>

            {a.recommendation?.action && (
              <div className="small">
                <span className="dim">Recommended action: </span>
                <b>{a.recommendation.action}</b>
              </div>
            )}

            <div className="small dim">
              Raised at {fmtTime(a.created_at)} · risk at alert {Number(a.risk_score || 0).toFixed(0)}/100
              {a.confidence != null ? ` · confidence ${Number(a.confidence).toFixed(0)}%` : ''}
            </div>

            <div className="alert-actions">
              <button
                className="btn small primary"
                onClick={() => nav(`/zones/${a.zone_id}`)}
              >
                Inspect {a.zone_name}
              </button>
              {a.status === 'ACTIVE' && (
                <button
                  className="btn small"
                  disabled={busy === a.id}
                  onClick={() => ack(a.id)}
                >
                  {busy === a.id ? 'Acknowledging…' : 'Acknowledge'}
                </button>
              )}
              <button className="btn small ghost" onClick={() => nav('/verify')}>
                Open workflow
              </button>
            </div>
          </div>
        ))}
      </div>

      {err && <div className="err" style={{ marginTop: 8 }}>{err}</div>}
      {!compact && (
        <div className="hint" style={{ marginTop: 10 }}>
          Warnings are created automatically at risk ≥ 61 and escalated to critical at risk ≥ 81.
          Acknowledging an alert records an audit event; it does not clear the underlying risk.
        </div>
      )}
    </div>
  );
}
