import React from 'react';

/* Semantic band colours - adjusted per theme so both remain readable. */
export const BAND_COLOR = {
  dark: { NORMAL: '#22c55e', WATCH: '#eab308', WARNING: '#f97316', CRITICAL: '#ef4444', NEUTRAL: '#ffffff' },
  light: { NORMAL: '#15803d', WATCH: '#a16207', WARNING: '#c2410c', CRITICAL: '#dc2626', NEUTRAL: '#101216' },
};

function currentTheme() {
  if (typeof document === 'undefined') return 'dark';
  return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

export function bandColor(band) {
  const set = BAND_COLOR[currentTheme()];
  return set[band] || set.NEUTRAL;
}

export function neutralColor() {
  return BAND_COLOR[currentTheme()].NEUTRAL;
}

export function StatusBadge({ band, children }) {
  return <span className={`badge ${band}`}>{children || band}</span>;
}

export function RiskBar({ value = 0, band = 'NORMAL', height }) {
  const color = bandColor(band);
  return (
    <div className="riskbar" style={height ? { height } : undefined}>
      <i style={{ width: `${Math.max(0, Math.min(100, value))}%`, background: `linear-gradient(90deg, ${color}99, ${color})` }} />
    </div>
  );
}

export function RiskValue({ value, band }) {
  return (
    <span className="risknum" style={{ color: bandColor(band) }}>
      {Number(value || 0).toFixed(0)}
      <small>/100</small>
    </span>
  );
}

/** tiny inline sparkline, no chart library needed */
export function Spark({ data = [], color, className = 'spark' }) {
  const stroke = color || neutralColor();
  if (!data.length) return <svg className={className} />;
  const w = 100;
  const h = 30;
  const min = Math.min(...data, 0);
  const max = Math.max(...data, 1);
  const span = max - min || 1;
  const pts = data
    .map((d, i) => `${(i / Math.max(1, data.length - 1)) * w},${h - ((d - min) / span) * h}`)
    .join(' ');
  return (
    <svg className={className} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <polyline points={pts} fill="none" stroke={stroke} strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Kpi({ label, value, sub, tone }) {
  return (
    <div className="card kpi">
      <div className="label">{label}</div>
      <div className={`value ${tone || ''}`}>{value}</div>
      {sub ? <div className="sub">{sub}</div> : null}
    </div>
  );
}

export function stateClass(sub) {
  if (sub >= 65) return 'max';
  if (sub >= 30) return 'hi';
  if (sub >= 15) return 'mid';
  return 'ok';
}

export function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function fmtAgo(ts, now) {
  if (!ts) return '—';
  const s = Math.max(0, (now || Date.now() / 1000) - ts);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}
