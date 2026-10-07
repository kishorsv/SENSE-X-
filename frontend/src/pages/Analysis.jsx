import React, { useEffect, useState } from 'react';
import { useSenseX } from '../state';
import { get } from '../api';
import { EvidencePanel, DriversPanel } from '../components/Evidence';
import { Kpi, bandColor, StatusBadge } from '../components/ui';

const FLOW = [
  'Sensor / simulated data', 'Data collection', 'Data cleaning', 'Feature extraction',
  'AI anomaly detection', 'Failure probability', 'Risk classification', 'Early warning',
  'Recommended action', 'Inspection / resolution', 'Verification',
];

function pct(x) {
  return x == null ? '—' : `${(x * 100).toFixed(2)}%`;
}

export default function Analysis() {
  const { status } = useSenseX();
  const [metrics, setMetrics] = useState(null);
  const [zone, setZone] = useState('zone-b');
  const [riskInfo, setRiskInfo] = useState(null);

  useEffect(() => {
    get('/metrics').then(setMetrics).catch(() => setMetrics(null));
  }, []);
  useEffect(() => {
    get('/risk-score').then(setRiskInfo).catch(() => setRiskInfo(null));
  }, []);

  if (!status) return <div className="empty">Connecting…</div>;
  const z = status.zones.find((x) => x.id === zone) || status.zones[0];
  const s = metrics?.sample_level;
  const e = metrics?.event_level;
  const v = metrics?.verification;

  return (
    <>
      <div className="row spread wrap">
        <div>
          <div className="title-lg">AI Analysis & Evidence</div>
          <div className="subtitle">
            Not a black box: every alert shows what changed, why, how likely, and what to inspect.
          </div>
        </div>
        <div className="row wrap">
          {status.zones.map((zz) => (
            <button key={zz.id} className={`btn small ${zone === zz.id ? 'primary' : ''}`} onClick={() => setZone(zz.id)}>
              {zz.name}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        <h3><span className="accent">→</span> Detection pipeline</h3>
        <div className="pill-row">
          {FLOW.map((f, i) => (
            <React.Fragment key={f}>
              <span className="chip">{i + 1}. {f}</span>
              {i < FLOW.length - 1 && <span className="dim">→</span>}
            </React.Fragment>
          ))}
        </div>
        <div className="hint" style={{ marginTop: 10 }}>
          Phase 1 learns the healthy baseline from normal-condition data · Phase 2 compares each new window against that
          baseline (IsolationForest + calibrated RandomForest) · Phase 3 blends model output with physical
          multi-signal deviation, persistence and history into the Early Failure Risk Score.
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3><span className="accent">◈</span> Evidence for {z.name} — why was it flagged?</h3>
          <EvidencePanel evidence={z.evidence} subScores={z.sub_scores} />
          <div className="divider" />
          <DriversPanel evidence={z.evidence} />
        </div>

        <div className="stack">
          <div className="card">
            <h3><span className="accent">Σ</span> Early Failure Risk Score — live breakdown</h3>
            {riskInfo ? (
              <>
                <table className="t">
                  <thead><tr><th>Evidence group</th><th>Weight</th><th>Points</th></tr></thead>
                  <tbody>
                    {Object.entries(riskInfo.weights || {}).map(([k, w]) => (
                      <tr key={k}>
                        <td>{{
                          model: 'Supervised failure probability (calibrated RF)',
                          isolation: 'IsolationForest deviation from healthy history',
                          signals: 'Multi-signal physical deviation composite',
                          persistence: 'Persistence / progression of deviation',
                        }[k] || k}</td>
                        <td className="mono">{(w * 100).toFixed(0)}%</td>
                        <td className="mono">{Number(riskInfo.scores?.[z.id]?.components?.[k] || 0).toFixed(1)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td><b>EARLY FAILURE RISK SCORE</b></td>
                      <td className="mono">100%</td>
                      <td className="mono" style={{ color: bandColor(z.status), fontWeight: 800 }}>
                        {Number(riskInfo.scores?.[z.id]?.risk_score || 0).toFixed(1)} / 100
                      </td>
                    </tr>
                  </tbody>
                </table>
                <div className="hint" style={{ marginTop: 8 }}>
                  Weights are fixed configuration (backend/app/config.py), never per-scenario. The score moves only
                  because the incoming signals, the model output and the persistence term move.
                </div>
              </>
            ) : (
              <div className="empty">Loading risk breakdown…</div>
            )}
          </div>

          <div className="card">
            <h3><span className="accent">◷</span> Historical pattern matching</h3>
            {z.evidence?.historical_pattern ? (
              <div className="callout ok">
                <p style={{ margin: 0 }}>
                  Current signal vector is <b>{Math.round(z.evidence.historical_pattern.similarity)}% similar</b> to a{' '}
                  {z.evidence.historical_pattern.source} (distance {z.evidence.historical_pattern.distance}).
                </p>
              </div>
            ) : (
              <div className="hint">
                No stored failure signature matches the current pattern yet — the system compares every window against
                failure signatures learned from the training set and from previously verified incidents.
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="card">
        <h3><span className="accent">✓</span> Measured model performance — {metrics?.dataset?.label || 'model not trained yet'}</h3>
        {!metrics && <div className="empty">Run <span className="mono">python train.py</span> in /backend to produce metrics.</div>}
        {metrics && (
          <>
            <div className="grid kpi-grid">
              <Kpi label="Detection accuracy" value={pct(s.accuracy)} tone="c" sub={`on held-out test split · n=${s.support_normal + s.support_failure} windows`} />
              <Kpi label="Precision" value={pct(s.precision)} tone="c" sub="of flagged windows, share that were real failures" />
              <Kpi label="Recall" value={pct(s.recall)} tone="c" sub="of failure windows, share that were caught" />
              <Kpi label="False-positive rate" value={pct(s.false_positive_rate)} tone={s.false_positive_rate < 0.02 ? 'g' : 'y'} sub={`${s.support_normal} healthy windows evaluated`} />
              <Kpi label="ROC-AUC" value={(s.roc_auc || 0).toFixed(4)} tone="c" sub={`PR-AUC ${(s.pr_auc || 0).toFixed(4)}`} />
              <Kpi label="Anomaly detection rate" value={pct(e.detection_rate)} tone="c" sub={`${e.detected_failure_sequences}/${e.failure_sequences} failure sequences detected`} />
              <Kpi label="Avg. detection time" value={`${(e.mean_latency_from_leak_introduction_sim_min ?? 0).toFixed(1)} min`} tone="y" sub={`sim-min after leak introduction (median ${e.median_latency_from_leak_introduction_sim_min})`} />
              <Kpi label="Verification time" value={`${(v.mean_ticks_to_normal_band ?? 0).toFixed(1)} min`} tone="g" sub={`${v.verified_sequences}/${v.verification_sequences} repairs verified (post-repair)`} />
            </div>

            <div className="divider" />
            <table className="t">
              <thead><tr><th>Recall by leak development stage</th><th>Support</th><th>Recall</th><th>Mean failure probability</th></tr></thead>
              <tbody>
                {Object.entries(s.by_leak_severity || {}).map(([k, row]) => (
                  <tr key={k}>
                    <td>{k.replace('severity_', 'severity ').replace(/_/g, ' ')}</td>
                    <td className="mono">{row.support}</td>
                    <td className="mono" style={{ color: bandColor(row.recall_at_threshold > 0.9 ? 'NORMAL' : 'WATCH') }}>
                      {pct(row.recall_at_threshold)}
                    </td>
                    <td className="mono">{pct(row.mean_failure_probability)}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="divider" />
            <div className="grid cols-3">
              <div>
                <div className="small dim" style={{ fontWeight: 700, letterSpacing: 1 }}>MODEL</div>
                <div className="small">{metrics.model.baseline}</div>
                <div className="small">{metrics.model.anomaly_detector}</div>
                <div className="small">{metrics.model.classifier}</div>
                <div className="small muted">window={metrics.model.window} · alarm threshold={metrics.model.alarm_threshold} · sustained={metrics.model.sustained_ticks} ticks</div>
              </div>
              <div>
                <div className="small dim" style={{ fontWeight: 700, letterSpacing: 1 }}>DATA</div>
                <div className="small">{metrics.dataset.label}</div>
                <div className="small muted">train {metrics.dataset.train_rows} rows / {metrics.dataset.train_pos} positive</div>
                <div className="small muted">val {metrics.dataset.val_rows} rows (calibration)</div>
                <div className="small muted">test {metrics.dataset.test_rows} rows (reported metrics)</div>
              </div>
              <div>
                <div className="small dim" style={{ fontWeight: 700, letterSpacing: 1 }}>FALSE ALARMS</div>
                <div className="small">{e.false_alarm_sequences} of {e.normal_sequences} healthy sequences raised a sustained alarm</div>
                <div className="small muted">{e.premature_alarm_sequences} premature alarms before measurable deviation</div>
                <div className="small muted">trained in {metrics.train_seconds}s</div>
              </div>
            </div>
            <div className="hint" style={{ marginTop: 10 }}>
              Honest caveat: these figures come from the <b>prototype simulation dataset</b> (physics-based sensor
              simulation), not from field instrumentation. They demonstrate the pipeline behaves as claimed on data it
              has never seen; they are not a claim about production accuracy.
            </div>
          </>
        )}
      </div>
    </>
  );
}
