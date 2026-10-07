import React, {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from 'react';
import { get, post, wsUrl } from './api';

const Ctx = createContext(null);

const MAX_SERIES = 600;               // per-zone chart buffer in the browser
const RECONNECT_STEPS = [800, 1500, 2500, 4000, 6000, 10000];
const STALE_AFTER_MS = 25000;         // no frame for 25s -> connection is stale

const BANDS = ['NORMAL', 'WATCH', 'WARNING', 'CRITICAL'];

/** Chart palette that follows the active theme (monochrome + semantic only). */
export function paletteFor(theme) {
  const dark = theme !== 'light';
  return {
    grid: dark ? '#232329' : '#e6e9ed',
    axis: dark ? '#767b83' : '#7d838b',
    tooltipBg: dark ? '#141417' : '#ffffff',
    tooltipBorder: dark ? '#35353c' : '#cbd0d6',
    text: dark ? '#f1f2f4' : '#1b1d21',
    muted: dark ? '#a7acb4' : '#565b62',
    // 5 distinguishable monochrome signal strokes (dash patterns carry the diff)
    signals: [
      { key: 'pressure', label: 'Pressure', color: dark ? '#ffffff' : '#101216', dash: undefined },
      { key: 'moisture', label: 'Moisture', color: dark ? '#c9cdd3' : '#3d4147', dash: '5 3' },
      { key: 'vibration', label: 'Vibration', color: dark ? '#9aa0a8' : '#5f646b', dash: '2 3' },
      { key: 'temperature', label: 'Temperature', color: dark ? '#e2e4e7' : '#24272c', dash: '8 3 2 3' },
      { key: 'flow', label: 'Flow', color: dark ? '#767b83' : '#868c94', dash: '12 4' },
    ],
    normal: dark ? '#22c55e' : '#15803d',
    watch: dark ? '#eab308' : '#a16207',
    warning: dark ? '#f97316' : '#c2410c',
    critical: dark ? '#ef4444' : '#dc2626',
  };
}

function recomputeKpi(zones) {
  const bands = { NORMAL: 0, WATCH: 0, WARNING: 0, CRITICAL: 0 };
  zones.forEach((z) => { bands[z.status] = (bands[z.status] || 0) + 1; });
  const highest = zones.reduce((a, b) => (b.risk_score > a.risk_score ? b : a), zones[0]);
  return {
    total_zones: zones.length,
    bands,
    active_early_warnings: zones.filter((z) => z.status !== 'NORMAL').length,
    highest_risk_zone: highest?.id,
    highest_risk_location: highest ? `${highest.name} — ${highest.location}` : '—',
    highest_risk_score: highest?.risk_score || 0,
    max_failure_probability: Math.max(...zones.map((z) => Number(z.failure_probability) || 0)),
  };
}

export function SenseXProvider({ children }) {
  const [status, setStatus] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [events, setEvents] = useState([]);
  const [series, setSeries] = useState({});
  const [connection, setConnection] = useState('connecting'); // connecting|online|reconnecting|offline
  const [lastServerTime, setLastServerTime] = useState(0);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [theme, setThemeState] = useState(
    () => document.documentElement.getAttribute('data-theme') || 'dark',
  );

  const statusRef = useRef(null);
  const connRef = useRef('connecting');
  const historyLoadedRef = useRef(false);
  statusRef.current = status;
  connRef.current = connection;

  const applyTheme = useCallback((t) => {
    document.documentElement.setAttribute('data-theme', t);
    try { localStorage.setItem('sensex-theme', t); } catch { /* private mode */ }
    setThemeState(t);
  }, []);
  const toggleTheme = useCallback(
    () => applyTheme(theme === 'dark' ? 'light' : 'dark'),
    [theme, applyTheme],
  );

  const applyStatus = useCallback((s) => {
    if (!s) return;
    setStatus(s);
    setAlerts(s.alerts || []);
    setEvents(s.recent_events || []);
    if (s.last_updated) setLastServerTime(s.last_updated);
    setError(null);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const s = await get('/api/status');
      applyStatus(s);
      return s;
    } catch (e) {
      setError(e.message);
      setConnection('offline');
      return null;
    }
  }, [applyStatus]);

  /** Load buffered chart history once per session (server aggregates long ranges). */
  const loadHistory = useCallback(async (force = false) => {
    if (historyLoadedRef.current && !force) return;
    const zones = statusRef.current?.zones?.map((z) => z.id) || ['zone-a', 'zone-b', 'zone-c', 'zone-d'];
    try {
      const results = await Promise.all(
        zones.map((id) => get(`/api/sensors/history/${id}?range=5m&max_points=200`)
          .then((r) => [id, r.readings || []])
          .catch(() => [id, []])),
      );
      setSeries((prev) => {
        const next = { ...prev };
        results.forEach(([id, rows]) => {
          if (force || !next[id]?.length) next[id] = rows.slice(-MAX_SERIES);
        });
        return next;
      });
      historyLoadedRef.current = true;
    } catch { /* charts simply start empty */ }
  }, []);

  // ------------------------------------------------------------------ socket
  useEffect(() => {
    let disposed = false;
    let ws = null;
    let retryTimer = null;
    let attempt = 0;
    let lastFrameAt = 0;

    const handleEvent = (ev) => {
      if (!ev || !ev.type) return;
      if (ev.server_time) setLastServerTime(ev.server_time);
      switch (ev.type) {
        case 'hello':
        case 'status':
          applyStatus(ev.status);
          setConnection('online');
          loadHistory();
          break;
        case 'reading': {
          const { zone_id: zid, ts, readings } = ev;
          setSeries((prev) => {
            const cur = prev[zid] || [];
            const next = cur.concat([{ ts, ...readings }]);
            return { ...prev, [zid]: next.length > MAX_SERIES ? next.slice(-MAX_SERIES) : next };
          });
          break;
        }
        case 'risk':
          setStatus((prev) => {
            if (!prev?.zones) return prev;
            const zones = prev.zones.map((z) => (z.id === ev.zone_id
              ? {
                ...z,
                risk_score: ev.risk_score,
                band: ev.band,
                status: ev.band,
                failure_probability: ev.failure_probability,
                confidence: ev.confidence,
                anomaly_detected: ev.anomaly_detected,
                trend: ev.trajectory || z.trend,
              }
              : z));
            return { ...prev, zones, kpi: { ...prev.kpi, ...recomputeKpi(zones) } };
          });
          break;
        case 'alert':
        case 'anomaly':
        case 'inspection':
        case 'verification':
          setRefreshKey((k) => k + 1);
          break;
        case 'heartbeat':
        default:
          break;
      }
    };

    const onFrame = (raw) => {
      if (disposed) return;
      lastFrameAt = Date.now();
      let msg;
      try { msg = JSON.parse(raw); } catch { return; }
      if (msg.type === 'events') {
        (msg.events || []).forEach(handleEvent);
      } else {
        handleEvent(msg);
      }
    };

    const scheduleRetry = () => {
      if (disposed) return;
      const delay = RECONNECT_STEPS[Math.min(attempt, RECONNECT_STEPS.length - 1)];
      attempt += 1;
      clearTimeout(retryTimer);
      retryTimer = setTimeout(connect, delay);
    };

    const connect = () => {
      if (disposed) return;
      try {
        ws = new WebSocket(wsUrl());
      } catch {
        setConnection('reconnecting');
        scheduleRetry();
        return;
      }
      ws.onopen = () => {
        if (disposed) return;
        attempt = 0;
        setConnection('online');
        setNotice(null);
        // synchronize anything missed while the socket was down
        refresh();
        loadHistory(true);
      };
      ws.onmessage = (ev) => onFrame(ev.data);
      ws.onclose = () => {
        if (disposed) return;
        setConnection((c) => (c === 'offline' ? c : 'reconnecting'));
        scheduleRetry();
      };
      ws.onerror = () => { try { ws.close(); } catch { /* already closed */ } };
    };

    refresh();
    connect();

    // safety net: while not connected, keep the dashboard fed from REST
    const poll = setInterval(() => {
      if (disposed) return;
      if (connRef.current !== 'online') refresh();
    }, 5000);

    // watchdog: a silent socket is a dead socket
    const watchdog = setInterval(() => {
      if (disposed) return;
      if (connRef.current === 'online' && lastFrameAt && Date.now() - lastFrameAt > STALE_AFTER_MS) {
        setConnection('reconnecting');
        setNotice('Realtime connection interrupted. Reconnecting…');
        try { ws?.close(); } catch { /* noop */ }
        scheduleRetry();
      }
    }, 5000);

    const onOnline = () => { attempt = 0; connect(); };
    const onOffline = () => {
      setConnection('offline');
      setNotice('Network connection lost. Displaying the last known state — retrying automatically.');
    };
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    if (navigator.onLine === false) onOffline();

    return () => {
      disposed = true;
      clearInterval(poll);
      clearInterval(watchdog);
      clearTimeout(retryTimer);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      try { ws?.close(); } catch { /* noop */ }
    };
  }, [applyStatus, refresh, loadHistory]);

  // ------------------------------------------------------------------ actions
  const action = useCallback(async (payload) => {
    const res = await post('/simulate', payload);
    await refresh();
    return res;
  }, [refresh]);

  const simulate = useCallback(async (path, body) => {
    const res = await post(path, body);
    await refresh();
    return res;
  }, [refresh]);

  const verify = useCallback(async (payload) => {
    const res = await post('/api/verification', payload);
    await refresh();
    setRefreshKey((k) => k + 1);
    return res;
  }, [refresh]);

  const inspect = useCallback(async (payload) => {
    const res = await post('/api/inspections', payload);
    setRefreshKey((k) => k + 1);
    return res;
  }, []);

  const ackAlert = useCallback(async (alertId) => {
    const res = await post(`/api/alerts/${alertId}/acknowledge`, {});
    await refresh();
    setRefreshKey((k) => k + 1);
    return res;
  }, [refresh]);

  const value = useMemo(() => ({
    status, alerts, events, series, connection, lastServerTime, error, notice,
    refreshKey, refresh, loadHistory, action, simulate, verify, inspect, ackAlert,
    theme, toggleTheme, applyTheme, palette: paletteFor(theme),
    clearNotice: () => setNotice(null),
  }), [status, alerts, events, series, connection, lastServerTime, error, notice,
    refreshKey, refresh, loadHistory, action, simulate, verify, inspect, ackAlert,
    theme, toggleTheme, applyTheme]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSenseX() {
  return useContext(Ctx);
}

/** Formats a server timestamp as HH:MM:SS without inventing local values. */
export function formatServerTime(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
}
