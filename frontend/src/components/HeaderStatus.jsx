import React from 'react';
import { useSenseX, formatServerTime } from '../state';

/**
 * Header status cluster (spec section 14 + 17):
 *   LIVE indicator · last-updated timestamp · real connection state · theme switch
 */
export function ConnectionStatus() {
  const { connection, lastServerTime, status, notice, clearNotice } = useSenseX();
  const health = status?.kpi?.system_health || status?.system_health?.overall;
  const label = {
    online: 'SYSTEM ONLINE',
    connecting: 'CONNECTING',
    reconnecting: 'RECONNECTING',
    offline: 'OFFLINE',
  }[connection] || 'CONNECTING';

  return (
    <>
      <span
        className={`pill ${connection === 'online' ? 'live' : connection === 'offline' ? 'offline' : 'reconnecting'}`}
        role="status"
        aria-live="polite"
        aria-label={`Connection status: ${label}`}
        title={`Realtime WebSocket status — ${label}`}
      >
        <span className="dot" />
        {label}
      </span>

      <span className="livetag" aria-live="polite">
        <i />
        {connection === 'online' ? 'LIVE' : 'WAITING'}
      </span>

      <span className="updated" title="Server timestamp of the last realtime frame">
        Last updated: {formatServerTime(lastServerTime)}
      </span>

      {health ? (
        <span className={`pill ${health === 'ok' ? 'ok' : 'warn'}`} title="Database, AI model and realtime health">
          <span className="dot" style={{ background: health === 'ok' ? 'var(--normal)' : 'var(--watch)' }} />
          SYSTEM HEALTH: {String(health).toUpperCase()}
        </span>
      ) : null}

      <ThemeToggle />

      {notice ? (
        <button className="pill warn" onClick={clearNotice} title="Dismiss">
          {notice} ✕
        </button>
      ) : null}
    </>
  );
}

export function ThemeToggle() {
  const { theme, toggleTheme } = useSenseX();
  const dark = theme !== 'light';
  return (
    <button
      className="theme-toggle"
      onClick={toggleTheme}
      aria-label={dark ? 'Switch to light mode' : 'Switch to dark mode'}
      aria-pressed={dark}
      title="Toggle dark / light mode — preference is stored locally"
    >
      <span aria-hidden="true">{dark ? '☾ DARK' : '☀ LIGHT'}</span>
    </button>
  );
}

/** Non-blocking banner shown while the realtime link is down. */
export function ConnectionBanner() {
  const { connection, error, status, notice } = useSenseX();
  if (connection === 'online') return null;
  const message = connection === 'offline'
    ? (error || 'Backend unreachable — showing the last known state. Reconnecting…')
    : (notice || 'Realtime connection interrupted. Reconnecting…');
  return (
    <div className={`banner ${connection === 'offline' ? 'err' : 'warn'}`} role="alert">
      <span aria-hidden="true">{connection === 'offline' ? '●' : '◐'}</span>
      <span>{message}</span>
      <span className="dim">
        {status ? `last server update ${formatServerTime(status.last_updated)}` : ''}
      </span>
    </div>
  );
}
