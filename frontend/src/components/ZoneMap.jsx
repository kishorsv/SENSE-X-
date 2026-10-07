import React from 'react';
import { useNavigate } from 'react-router-dom';
import { StatusBadge, bandColor, RiskBar } from './ui';

/**
 * Functional infrastructure map: four monitored zones on one transmission line.
 * Clicking a zone opens the zone view (status, readings, risk, recommendation).
 */
export default function ZoneMap({ zones = [], selected, onSelect }) {
  const nav = useNavigate();
  const click = (z) => {
    if (onSelect) onSelect(z);
    nav(`/zones/${z.id}`);
  };
  return (
    <div>
      <div className="zonemap">
        {zones.map((z) => (
          <div
            key={z.id}
            className={`zone-tile ${z.status} ${selected === z.id ? 'selected' : ''}`}
            onClick={() => click(z)}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => e.key === 'Enter' && click(z)}
          >
            <div className="row spread">
              <div>
                <div className="zt-name">{z.name}</div>
                <div className="zt-asset">{z.asset}</div>
              </div>
              <StatusBadge band={z.status} />
            </div>
            <div className="zt-risk" style={{ color: bandColor(z.status) }}>
              {Number(z.risk_score || 0).toFixed(0)}
              <span style={{ fontSize: 12, color: 'var(--dim)', fontWeight: 600 }}> /100</span>
            </div>
            <div className="zt-foot small muted">
              <span>Failure prob. <b style={{ color: bandColor(z.status) }}>{Number(z.failure_probability || 0).toFixed(0)}%</b></span>
              <span>{z.location}</span>
            </div>
            <div style={{ marginTop: 9 }}>
              <RiskBar value={z.risk_score} band={z.status} height={6} />
            </div>
            <div className={`pipe-line ${z.status !== 'NORMAL' ? 'flow' : ''}`} />
          </div>
        ))}
      </div>
      <div className="hint" style={{ marginTop: 10 }}>
        Click a zone for sensor readings, risk score, failure probability, detected anomaly, recommended inspection and timeline.
      </div>
    </div>
  );
}
