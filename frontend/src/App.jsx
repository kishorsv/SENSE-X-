import React from 'react';
import { NavLink, Route, Routes } from 'react-router-dom';
import { useSenseX } from './state';
import SimControls from './components/SimControls';
import DemoMode from './components/DemoMode';
import { ConnectionBanner, ConnectionStatus } from './components/HeaderStatus';
import CommandCenter from './pages/CommandCenter';
import Zones from './pages/Zones';
import ZoneDetail from './pages/ZoneDetail';
import Monitor from './pages/Monitor';
import Analysis from './pages/Analysis';
import Warnings from './pages/Warnings';
import Verification from './pages/Verification';

const NAV = [
  { to: '/', label: 'Command Center', ico: '▣', end: true },
  { to: '/zones', label: 'Infrastructure Zones', ico: '⌗' },
  { to: '/monitor', label: 'Live Sensor Monitoring', ico: '〜' },
  { to: '/analysis', label: 'AI Analysis / Evidence', ico: '◈' },
  { to: '/warnings', label: 'Early Warning Details', ico: '⚠' },
  { to: '/verify', label: 'Inspection & Verification', ico: '✓' },
];

function Layout({ children, title, crumb }) {
  const { status, connection } = useSenseX();
  const sim = status?.simulation || {};
  const kpi = status?.kpi || {};
  const warned = (kpi.active_early_warnings || 0) > 0;

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">SX</div>
          <div>
            <div className="brand-name">SENSE-X</div>
            <div className="brand-sub">EARLY FAILURE INTELLIGENCE</div>
          </div>
        </div>
        <div className="nav-label">Command</div>
        <nav aria-label="Main navigation">
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
            >
              <span className="ico" aria-hidden="true">{n.ico}</span>
              <span>{n.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          Detecting the hidden signature that appears <b>before</b> a failure becomes visible.
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div>
            <div className="crumb">SENSE-X · EARLY FAILURE INTELLIGENCE</div>
            <h1>{title}</h1>
          </div>
          <div className="top-right">
            {warned && (
              <span className="pill warn" role="status">
                <span className="dot" />
                EARLY WARNING ACTIVE
              </span>
            )}
            <span
              className={`pill ${sim.running ? 'live' : 'off'}`}
              title="Physics-based sensor simulator (1 tick = 1 simulated minute)"
            >
              <span className="dot" />
              {sim.running ? 'SIMULATION RUNNING' : 'SIMULATION IDLE'}
            </span>
            <span className="pill sim" title="Time-compressed simulation clock">
              TIME-COMPRESSED SIMULATION
            </span>
            <ConnectionStatus />
            <DemoMode />
            <SimControls compact />
          </div>
        </header>

        <ConnectionBanner />

        <div className="content">{children}</div>

        <footer className="content" style={{ paddingTop: 0, gap: 6 }}>
          <div className="hint">
            SENSE-X · {crumb || 'EARLY FAILURE COMMAND CENTER'} · API{' '}
            {connection === 'online' ? 'connected' : 'reconnecting'} · database{' '}
            {status?.database?.engine || '—'} · data from the physics-based sensor simulation and
            POST /api/sensors/readings.
          </div>
        </footer>
      </div>
    </div>
  );
}

function page(title, crumb, node) {
  return () => (
    <Layout title={title} crumb={crumb}>
      {node}
    </Layout>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={page('SENSE-X Early Failure Command Center', 'OVERVIEW · ALL ZONES', <CommandCenter />)()} />
      <Route path="/zones" element={page('Infrastructure Map', 'FUNCTIONAL ZONE VIEW', <Zones />)()} />
      <Route path="/zones/:id" element={page('Zone Detail', 'INFRASTRUCTURE ZONE VIEW', <ZoneDetail />)()} />
      <Route path="/monitor" element={page('Live Sensor Monitoring', 'REAL-TIME SIGNALS', <Monitor />)()} />
      <Route path="/analysis" element={page('AI Analysis & Evidence', 'EXPLAINABLE ANOMALY DETECTION', <Analysis />)()} />
      <Route path="/warnings" element={page('Early Warning Details', 'DETECTION · PREDICTION · ACTION', <Warnings />)()} />
      <Route path="/verify" element={page('Inspection & Verification', 'CLOSED LOOP: DETECT → ACT → VERIFY', <Verification />)()} />
    </Routes>
  );
}
