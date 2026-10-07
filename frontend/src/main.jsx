import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import ErrorBoundary from './components/ErrorBoundary';
import { SenseXProvider } from './state';
import './styles.css';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <ErrorBoundary>
      <BrowserRouter>
        <SenseXProvider>
          <App />
        </SenseXProvider>
      </BrowserRouter>
    </ErrorBoundary>
  </React.StrictMode>,
);
