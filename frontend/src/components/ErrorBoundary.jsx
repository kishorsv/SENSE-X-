import React from 'react';

/**
 * Keeps one broken widget from blanking the whole dashboard (spec section 21):
 * shows what failed, states that backend data is unaffected, and offers recovery.
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    // eslint-disable-next-line no-console
    console.error('SENSE-X UI render error:', error, info);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="content">
        <div className="callout crit" role="alert">
          <h4>DASHBOARD WIDGET ERROR</h4>
          <p>
            A panel failed to render: <b>{String(error.message || error)}</b>
          </p>
          <p className="small dim">
            Backend data is unaffected — sensor readings, risk assessments, alerts and audit events
            keep being recorded. Reconnect or reload to restore the view.
          </p>
          <div className="row wrap" style={{ marginTop: 10 }}>
            <button className="btn primary" onClick={() => this.setState({ error: null })}>
              Retry render
            </button>
            <button className="btn" onClick={() => window.location.reload()}>
              Reload dashboard
            </button>
          </div>
        </div>
      </div>
    );
  }
}
